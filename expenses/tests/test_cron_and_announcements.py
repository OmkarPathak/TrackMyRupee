import time
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.messages.storage.cookie import CookieStorage
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from expenses.context_processors import global_badge_data
from expenses.models import Announcement
from expenses.views.notifications import (
    _dispatch_cron_command,
    trigger_announcements,
    trigger_daily_reminders_view,
    trigger_lifecycle_emails,
    trigger_monthly_reports_view,
    trigger_net_worth_snapshots_view,
    trigger_notifications,
)


class CronConcurrencyTests(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()

    def test_dispatch_cron_command_locked(self):
        lock_key = 'cron_lock_send_notifications'
        cache.set(lock_key, 1, timeout=60)

        with patch('expenses.views.notifications.call_command') as mock_call:
            response = _dispatch_cron_command('send_notifications')
            self.assertEqual(response.status_code, 409)
            mock_call.assert_not_called()

    def test_dispatch_cron_command_success_and_unlock(self):
        with patch('expenses.views.notifications.call_command') as mock_call:
            response = _dispatch_cron_command('send_notifications', lock_timeout=60)
            self.assertEqual(response.status_code, 200)

            # Wait briefly for thread to finish
            for _ in range(20):
                if cache.get('cron_lock_send_notifications') is None:
                    break
                time.sleep(0.05)

            self.assertIsNone(cache.get('cron_lock_send_notifications'))

    def test_trigger_views_unauthorized(self):
        cron_views = [
            trigger_notifications,
            trigger_lifecycle_emails,
            trigger_monthly_reports_view,
            trigger_daily_reminders_view,
            trigger_net_worth_snapshots_view,
            trigger_announcements,
        ]
        for view in cron_views:
            req = self.factory.post('/api/cron/')
            resp = view(req)
            self.assertEqual(resp.status_code, 403)


class DailyRemindersOptimizationTest(TestCase):
    def setUp(self):
        # Create multiple user profiles
        for i in range(5):
            u = User.objects.create_user(username=f'user{i}', email=f'user{i}@example.com', password='password')
            u.profile.daily_reminder = True
            u.profile.save()

    def test_push_check_query_count(self):
        from expenses.management.commands.send_daily_reminders import Command
        cmd = Command()
        
        # Run command under query check
        # With pre-fetching subscribed_user_ids, query count for PushInformation is exactly 1 regardless of profile count
        with patch('expenses.management.commands.send_daily_reminders.send_user_notification'):
            # 1 for UserProfile+User, 1 for PushInformation, 1 for who has already logged an expense today:
            # each is one batch query whatever the number of profiles
            with self.assertNumQueries(3):
                cmd.handle()


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class MonthlyReportDeduplicationTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='testreport', email='report@example.com', password='password')
        try:
            from allauth.account.models import EmailAddress
            EmailAddress.objects.update_or_create(user=self.user, defaults={'email': self.user.email, 'verified': True})
        except Exception:
            pass

        # Create an account with balance and income/expense in previous month
        today = timezone.localdate()
        first_day_curr_month = today.replace(day=1)
        prev_month_date = first_day_curr_month - timedelta(days=5)

        from expenses.models import Account, Expense, Income
        acc = Account.objects.create(user=self.user, name='Bank', balance=1000, currency='₹')
        Income.objects.create(user=self.user, account=acc, amount=500, base_amount=500, date=prev_month_date, source_type='Salary', currency='₹', exchange_rate=1.0)
        Expense.objects.create(user=self.user, account=acc, amount=100, base_amount=100, date=prev_month_date, category='Food', currency='₹', exchange_rate=1.0)

    def test_monthly_report_does_not_double_send(self):
        from expenses.management.commands.send_monthly_report import Command
        from expenses.models import EmailLog
        cmd = Command()

        EmailLog.objects.filter(user=self.user).delete()
        mail.outbox.clear()
        cmd.handle(user_id=self.user.id)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(EmailLog.objects.filter(user=self.user, status='SENT').count(), 1)

        # Run command second time for same user and month
        mail.outbox.clear()
        cmd.handle(user_id=self.user.id)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(EmailLog.objects.filter(user=self.user, status='SENT').count(), 1)

    def test_monthly_report_creates_single_emaillog_with_logged_backend(self):
        """
        Verify that when LoggedEmailBackend is active, exactly ONE EmailLog entry
        is created (preventing the bug where LoggedEmailBackend + command both logged it).
        """
        from unittest.mock import patch
        from expenses.management.commands.send_monthly_report import Command
        from expenses.models import EmailLog

        cmd = Command()
        EmailLog.objects.filter(user=self.user).delete()

        with patch('expenses.email_backends.LoggedEmailBackend._get_real_backend') as mock_get_backend, \
             self.settings(EMAIL_BACKEND='expenses.email_backends.LoggedEmailBackend'):
            mock_real = mock_get_backend.return_value
            mock_real.send_messages.return_value = 1

            cmd.handle(user_id=self.user.id)

        # Assert exactly one EmailLog entry was created
        logs = EmailLog.objects.filter(user=self.user, status='SENT')
        self.assertEqual(logs.count(), 1)
        self.assertTrue(logs.first().subject.startswith('Your Monthly Financial Report'))



@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class FeatureAnnouncementTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(username='admin', email='admin@example.com', password='password')
        self.free_user = User.objects.create_user(username='freeuser', email='free@example.com', password='password')
        self.free_user.profile.tier = 'FREE'
        self.free_user.profile.save()

        self.plus_user = User.objects.create_user(username='plususer', email='plus@example.com', password='password')
        self.plus_user.profile.tier = 'PLUS'
        self.plus_user.profile.is_lifetime = True
        self.plus_user.profile.save()

    def test_file_extension_validation(self):
        invalid_exe = SimpleUploadedFile("malicious.exe", b"binary content")
        ann = Announcement(title="Test", body="Body", image=invalid_exe)
        with self.assertRaises(ValidationError):
            ann.clean()

        invalid_pdf = SimpleUploadedFile("document.pdf", b"pdf content")
        ann_pdf = Announcement(title="Test PDF", body="Body", image=invalid_pdf)
        with self.assertRaises(ValidationError):
            ann_pdf.clean()

        valid_gif = SimpleUploadedFile("animated.gif", b"GIF89a...", content_type="image/gif")
        ann_gif = Announcement(title="Test GIF", body="Body", image=valid_gif)
        # Clean should not raise
        ann_gif.clean()

    def test_send_announcements_audience_resolution_and_status(self):
        ann = Announcement.objects.create(
            title="Paid Upgrade!",
            body="New features for paid members.",
            audience='PAID',
            send_email=True,
            status='QUEUED'
        )

        from expenses.management.commands.send_announcements import Command
        cmd = Command()
        mail.outbox.clear()
        cmd.handle()

        ann.refresh_from_db()
        self.assertEqual(ann.status, 'SENT')
        self.assertIsNotNone(ann.sent_at)

        # Email should only be sent to plus_user (PAID tier), not free_user
        recipients = [m.to[0] for m in mail.outbox]
        self.assertIn(self.plus_user.email, recipients)
        self.assertNotIn(self.free_user.email, recipients)

    def sent(self, **extra):
        from django.core.management import call_command

        from expenses.models import Notification
        ann = Announcement.objects.create(**{'title': 'Happy New Year!', 'body': 'Your **biggest** update yet.\n\n- One\n- Two', 'status': 'QUEUED',
                                             'cta_text': 'See my new home page', 'cta_link': 'https://trackmyrupee.com/calendar/', **extra})
        with self.settings(SITE_URL='https://trackmyrupee.com'):
            call_command('send_announcements', stdout=StringIO())
        return ann, Notification.objects.filter(slug=f'announcement-{ann.pk}')

    def test_a_sent_announcement_is_kept_in_notifications(self):
        from expenses.context_processors import global_badge_data_cache_key
        cache.set(global_badge_data_cache_key(self.free_user.pk), {'old': True})
        _, notes = self.sent()
        self.assertEqual(notes.count(), 3)
        note = notes.get(user=self.free_user)
        self.assertEqual((note.title, note.message, note.link, note.needs_you, note.kind),
                         ('Happy New Year!', 'Your biggest update yet.', '/calendar/', False, ''))
        self.assertEqual(note.expires_on, timezone.localdate() + timedelta(days=30))
        self.assertIsNone(cache.get(global_badge_data_cache_key(self.free_user.pk)))         # the bell counts it at once
        self.free_user.profile.__class__.objects.filter(user=self.free_user).update(has_seen_tutorial=True, consent_granted=True)
        self.client.force_login(self.free_user)
        sheet = self.client.get(reverse('notification-sheet')).content.decode()
        self.assertIn('Your biggest update yet.', sheet)
        self.assertIn('See my new home page', sheet)
        self.assertRedirects(self.client.get(reverse('notification-redirect', args=[note.uuid])), '/calendar/', fetch_redirect_response=False)

    def test_only_its_audience_gets_the_entry_and_only_once(self):
        ann, notes = self.sent(audience='PAID')
        self.assertEqual([n.user for n in notes], [self.plus_user])
        Announcement.objects.filter(pk=ann.pk).update(status='QUEUED')
        from django.core.management import call_command
        call_command('send_announcements', stdout=StringIO())
        self.assertEqual(notes.count(), 1)

    def test_the_entry_can_be_left_out_and_ends_with_the_announcement(self):
        self.assertEqual(self.sent(show_in_notifications=False)[1].count(), 0)
        ends = timezone.now() + timedelta(days=5)
        self.assertEqual(self.sent(expires_at=ends)[1].first().expires_on, timezone.localdate(ends))

    def test_send_test_to_self_admin_action(self):
        ann = Announcement.objects.create(
            title="Test Announcement",
            body="Admin test body",
            audience='FREE',  # Configured for FREE audience
            send_email=True,
            status='DRAFT'
        )

        from expenses.admin import AnnouncementAdmin
        admin_obj = AnnouncementAdmin(Announcement, None)

        rf = RequestFactory()
        request = rf.post('/admin/expenses/announcement/')
        request.user = self.admin  # Admin running the action
        request._messages = CookieStorage(request)

        mail.outbox.clear()
        admin_obj.send_test_to_self(request, Announcement.objects.filter(id=ann.id))

        # Must send strictly to request.user (the admin), ignoring the announcement's audience setting ('FREE')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to[0], self.admin.email)

    def test_active_announcement_context_processor(self):
        # News is for people who were around for it: an account that joined a month ago
        type(self.free_user).objects.filter(pk=self.free_user.pk).update(date_joined=timezone.now() - timedelta(days=30))
        self.free_user.refresh_from_db()
        ann = Announcement.objects.create(
            title="Modal Announcement",
            body="Welcome modal!",
            show_modal=True,
            status='SENT'
        )

        rf = RequestFactory()
        req = rf.get('/')
        req.user = self.free_user

        ctx = global_badge_data(req)
        self.assertEqual(ctx['active_announcement'], ann)

        # Expired announcement should not return
        ann.expires_at = timezone.now() - timedelta(days=1)
        ann.save()

        ctx_expired = global_badge_data(req)
        self.assertIsNone(ctx_expired['active_announcement'])

    def test_markdown_to_plain_text_stripping(self):
        from expenses.utils import markdown_to_plain_text
        md_content = "**Big Announcement!** Check out our *new features* at [TrackMyRupee](https://trackmyrupee.com).\n\n- Feature 1\n- Feature 2"
        plain = markdown_to_plain_text(md_content)
        
        self.assertNotIn("**", plain)
        self.assertNotIn("*", plain)
        self.assertNotIn("[TrackMyRupee]", plain)
        self.assertIn("Big Announcement!", plain)
        self.assertIn("Check out our new features at TrackMyRupee.", plain)

    def test_announcement_admin_is_active_display(self):
        from expenses.admin import AnnouncementAdmin
        admin_obj = AnnouncementAdmin(Announcement, None)

        # 1. No expiry date -> Active
        ann_no_expiry = Announcement.objects.create(title="No Expiry", body="Body")
        self.assertIn("Active", admin_obj.is_active_display(ann_no_expiry))

        # 2. Future expiry date -> Active
        ann_future = Announcement.objects.create(
            title="Future Expiry",
            body="Body",
            expires_at=timezone.now() + timedelta(days=7),
        )
        self.assertIn("Active", admin_obj.is_active_display(ann_future))

        # 3. Past expiry date -> Expired
        ann_past = Announcement.objects.create(
            title="Past Expiry",
            body="Body",
            expires_at=timezone.now() - timedelta(days=1),
        )
        self.assertIn("Expired", admin_obj.is_active_display(ann_past))

        # 4. Admin changelist request renders cleanly without NameError
        self.client.force_login(self.admin)
        response = self.client.get('/tmr_admin/expenses/announcement/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Expired")
        self.assertContains(response, "Active")




class AnnouncementShownOncePerSessionTests(TestCase):
    def test_modal_script_is_guarded_by_session_storage_and_cta_dismisses(self):
        from django.contrib.auth import get_user_model
        from django.core.cache import cache

        from expenses.models import Announcement
        cache.clear()
        user = get_user_model().objects.create_user('ann_once', 'ann_once@example.com', 'pw12345!x')
        user.date_joined = timezone.now() - timedelta(days=30)       # not a first-day account: those are not shown news
        user.save()
        profile = user.profile
        profile.has_seen_tutorial = profile.consent_granted = True
        profile.save()
        ann = Announcement.objects.create(title='New', body='Hi', show_modal=True, cta_link='/flows/')
        self.client.force_login(user)
        html = self.client.get('/dashboard/').content.decode()
        self.assertIn(f"announcement_seen_' + announcementId", html)
        self.assertIn(f"onclick=\"followAnnouncement('{ann.id}')\" class=\"announce-cta", html)

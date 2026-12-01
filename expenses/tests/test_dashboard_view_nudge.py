"""Telling people about the Simple dashboard: a closable line on the Detailed one that never appears beside another prompt and
never comes back once closed or once they pick Detailed themselves, and an announcement made hidden until it is switched on."""
import json
import tempfile
from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from expenses import prompts
from expenses.models import Announcement, UserProfile

ACCEPTED = {'cookie': {'choice': 'accepted', 'at': '2026-01-01T00:00:00+00:00', 'version': 'v1.0'}}


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('detailed', 'detailed@example.com', 'pw')
        self.profile_update(has_seen_tutorial=True, consent_granted=True, app_tour_pending=False, dashboard_view='DETAILED',
                            prompt_state=dict(ACCEPTED), tier='PRO')
        User.objects.filter(pk=self.user.pk).update(date_joined=timezone.now() - timedelta(days=30))
        self.client.force_login(User.objects.get(pk=self.user.pk))

    def profile_update(self, **fields):
        UserProfile.objects.filter(user=self.user).update(**fields)

    def state(self):
        return UserProfile.objects.get(user=self.user).prompt_state

    def home(self):
        return self.client.get(reverse('home')).content.decode()

    def has_nudge(self):
        return 'id="simple-nudge"' in self.home()


class WhoSeesTheNudgeTests(Base):
    def test_someone_on_the_detailed_dashboard_sees_it(self):
        self.assertTrue(self.has_nudge())

    def test_it_offers_a_one_tap_switch_and_a_way_to_close_it(self):
        html = self.home()
        self.assertIn('Too much to look at?', html)
        self.assertIn(f'action="{reverse("dashboard-view")}"', html)
        self.assertIn('name="source" value="nudge"', html)
        self.assertIn('id="dismiss-simple-nudge"', html)
        self.assertIn("tmrPrompt('simple_nudge', 'dismiss')", html)

    def test_someone_on_simple_does_not(self):
        self.profile_update(dashboard_view='SIMPLE')
        self.assertFalse(self.has_nudge())

    def test_nobody_sees_it_who_closed_it(self):
        self.profile_update(prompt_state={**ACCEPTED, 'simple_nudge': {'dismissed': '2026-01-02T00:00:00+00:00'}})
        self.assertFalse(self.has_nudge())

    def test_not_before_the_cookie_question_is_answered(self):
        self.profile_update(prompt_state={})
        self.assertFalse(self.has_nudge())

    def test_not_during_the_app_tour(self):
        self.profile_update(app_tour_pending=True)
        self.assertFalse(self.has_nudge())

    def test_not_beside_an_announcement(self):
        Announcement.objects.create(title='News', body='x', show_modal=True, audience='ALL')
        self.assertFalse(self.has_nudge())

    def flags(self, **kwargs):
        request = RequestFactory().get('/')
        request.user = User.objects.get(pk=self.user.pk)
        return prompts.inline_flags(request, has_any_data=True, yir_candidate_year=kwargs.get('yir'), tour_pending=False)

    def test_not_beside_the_daily_reminder_card(self):
        flags = self.flags()                                  # nothing answered about the reminder yet: its card is due
        self.assertTrue(flags['show_reminder_card'])
        self.assertFalse(flags['show_simple_nudge'])

    def test_it_shows_once_the_reminder_is_answered(self):
        self.profile_update(prompt_state={**ACCEPTED, 'reminder': {'accepted': True}})
        flags = self.flags()
        self.assertFalse(flags['show_reminder_card'])
        self.assertTrue(flags['show_simple_nudge'])

    def test_not_beside_the_year_in_review(self):
        self.profile_update(prompt_state={**ACCEPTED, 'reminder': {'accepted': True}})
        flags = self.flags(yir=2026)
        self.assertTrue(flags['show_year_in_review'])
        self.assertFalse(flags['show_simple_nudge'])

    def test_the_demo_account_never_sees_it(self):
        demo = User.objects.create_user('demo', 'demo@example.com', 'pw')
        UserProfile.objects.filter(user=demo).update(has_seen_tutorial=True, consent_granted=True, prompt_state=dict(ACCEPTED))
        self.client.force_login(demo)
        self.assertFalse(self.has_nudge())

    @override_settings(SIMPLE_DASHBOARD_NUDGE_ENABLED=False)
    def test_it_can_be_switched_off_in_settings(self):
        self.assertFalse(self.has_nudge())


class ClosingTests(Base):
    def test_closing_it_is_kept_with_the_account_and_it_does_not_come_back(self):
        response = self.client.post(reverse('prompt-state'), json.dumps({'key': 'simple_nudge', 'action': 'dismiss'}),
                                    content_type='application/json')
        self.assertEqual(response.json(), {'status': 'success'})
        self.assertIn('simple_nudge', self.state())
        self.assertFalse(self.has_nudge())

    def test_only_closing_is_allowed_for_it(self):
        response = self.client.post(reverse('prompt-state'), json.dumps({'key': 'simple_nudge', 'action': 'accept'}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_the_prompt_rules_know_the_key(self):
        self.assertTrue(prompts.KEY_PATTERN.match('simple_nudge'))
        self.assertIsNone(prompts.apply({}, 'simple_nudge_extra', 'dismiss'))
        self.assertIn('simple_nudge', prompts.apply({}, 'simple_nudge', 'dismiss'))


class SwitchingTests(Base):
    def test_trying_simple_switches_and_lands_on_the_simple_page(self):
        response = self.client.post(reverse('dashboard-view'), {'dashboard_view': 'SIMPLE', 'source': 'nudge', 'next': reverse('home')})
        self.assertRedirects(response, reverse('home'), fetch_redirect_response=False)
        self.assertTemplateUsed(self.client.get(reverse('home')), 'expenses/dashboard_simple.html')

    def test_picking_detailed_closes_the_nudge_for_good(self):
        self.profile_update(dashboard_view='SIMPLE')
        self.client.post(reverse('dashboard-view'), {'dashboard_view': 'DETAILED'})
        self.assertIn('simple_nudge', self.state())
        self.assertFalse(self.has_nudge())

    def test_picking_detailed_on_the_last_onboarding_screen_closes_it_even_when_nothing_changed(self):
        self.client.post(reverse('dashboard-view'), {'dashboard_view': 'DETAILED', 'source': 'onboarding'})
        self.assertIn('simple_nudge', self.state())

    def test_switching_to_detailed_in_settings_closes_it(self):
        self.profile_update(dashboard_view='SIMPLE')
        self.client.post(reverse('profile-settings'), {'auth_email': 'detailed@example.com', 'salary_date': '1', 'dashboard_view': 'DETAILED'})
        self.assertEqual(UserProfile.objects.get(user=self.user).dashboard_view, 'DETAILED')
        self.assertIn('simple_nudge', self.state())

    def test_saving_other_settings_while_on_detailed_does_not_close_it(self):
        self.client.post(reverse('profile-settings'), {'auth_email': 'detailed@example.com', 'salary_date': '9', 'dashboard_view': 'DETAILED'})
        self.assertEqual(UserProfile.objects.get(user=self.user).salary_date, 9)
        self.assertNotIn('simple_nudge', self.state())
        self.assertTrue(self.has_nudge())

    def test_switching_back_and_forth_keeps_the_other_answers(self):
        self.profile_update(dashboard_view='SIMPLE')
        self.client.post(reverse('dashboard-view'), {'dashboard_view': 'DETAILED'})
        self.assertEqual(self.state()['cookie']['choice'], 'accepted')


class AnnouncementTests(TestCase):
    def setUp(self):
        cache.clear()

    def run_command(self, *args):
        out = StringIO()
        call_command('create_dashboard_announcement', *args, stdout=out)
        return out.getvalue()

    def test_it_is_made_hidden_so_nothing_goes_live_by_surprise(self):
        out = self.run_command()
        self.assertIn('Created, hidden', out)
        announcement = Announcement.objects.get()
        self.assertEqual((announcement.title, announcement.audience, announcement.status), ('Meet the Simple dashboard', 'ALL', 'DRAFT'))
        self.assertFalse(announcement.show_modal)
        self.assertFalse(announcement.send_push)
        self.assertFalse(announcement.send_email)

    def test_it_leads_to_the_dashboard_setting(self):
        self.run_command()
        announcement = Announcement.objects.get()
        self.assertEqual(announcement.cta_link, '/settings/profile/#dashboard-view-setting')
        self.assertEqual(announcement.cta_text, 'Choose my dashboard')
        for text in ('Simple', 'Detailed', 'Settings'):
            self.assertIn(text, announcement.body)

    def test_publishing_shows_it(self):
        self.assertIn('Created and shown', self.run_command('--publish'))
        self.assertTrue(Announcement.objects.get().show_modal)

    def test_running_it_again_changes_nothing(self):
        self.run_command()
        out = self.run_command('--publish')
        self.assertIn('Already there', out)
        self.assertEqual(Announcement.objects.count(), 1)
        self.assertFalse(Announcement.objects.get().show_modal)          # the second run did not switch it on

    def test_a_picture_can_be_attached(self):
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            path = f'{media}/both.png'
            with open(path, 'wb') as handle:
                handle.write(b'\x89PNG\r\n\x1a\n')
            self.run_command('--image', path)
            self.assertTrue(Announcement.objects.get().image.name.endswith('.png'))

    def test_a_missing_picture_is_a_clear_error(self):
        from django.core.management import CommandError

        with self.assertRaises(CommandError):
            self.run_command('--image', '/nonexistent/picture.png')
        self.assertEqual(Announcement.objects.count(), 0)

    def test_a_hidden_one_is_not_shown_and_a_published_one_is_shown_to_people_who_were_here(self):
        user = User.objects.create_user('veteran', 'veteran@example.com', 'pw')
        UserProfile.objects.filter(user=user).update(has_seen_tutorial=True, consent_granted=True, prompt_state=dict(ACCEPTED))
        User.objects.filter(pk=user.pk).update(date_joined=timezone.now() - timedelta(days=30))
        self.client.force_login(User.objects.get(pk=user.pk))
        self.run_command()
        self.assertNotIn('Meet the Simple dashboard', self.client.get(reverse('home')).content.decode())
        Announcement.objects.update(show_modal=True)
        cache.clear()
        self.assertIn('Meet the Simple dashboard', self.client.get(reverse('home')).content.decode())

    def test_someone_in_their_first_day_is_not_shown_it(self):
        user = User.objects.create_user('fresh', 'fresh@example.com', 'pw')
        UserProfile.objects.filter(user=user).update(has_seen_tutorial=True, consent_granted=True, prompt_state=dict(ACCEPTED))
        self.client.force_login(user)
        self.run_command('--publish')
        self.assertNotIn('Meet the Simple dashboard', self.client.get(reverse('home')).content.decode())

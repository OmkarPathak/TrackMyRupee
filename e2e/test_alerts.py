"""Alerts in a browser: the bell's drawer on Home, the Notifications page on a phone, and the switches in Settings."""
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from expenses.models import Announcement, Notification, UserProfile

from .base import E2ETestCase, make_account, make_user


class AlertTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user()
        self.bank = make_account(self.user, 'HDFC Bank')
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        self.short = self.alert('HDFC Bank is ₹4,727 short for Friday', 'short', do='move', link=f"{reverse('transfer-create')}?to_account={self.bank.pk}&amount=4727")
        self.card = self.alert('Your Regalia bill is due on Friday', 'card', do='pay')
        self.food = self.alert('Dining Out is close to its limit', 'budget', needs=False)

    def alert(self, title, kind, do='', needs=True, link='/accounts/list/'):
        return Notification.objects.create(user=self.user, title=title, message='You owe ₹18,250.', kind=kind, needs_you=needs, link=link,
                                           metadata={'do': do, 'later': 'tomorrow' if needs else ''})

    def drawer(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('home'))
        self.assertEqual(page.locator('.tmr-alert__title').count(), 0)            # the list comes only when the bell is tapped
        page.click('#simple-bell')
        page.wait_for_selector('#notificationsSheet.show .tmr-alert__title')
        return page

    def test_put_off_from_the_drawer_and_taken_back(self):
        page = self.drawer()
        self.assertEqual(page.locator('#simple-bell .badge').inner_text(), '3')
        row = page.locator('[data-alert]', has_text='HDFC Bank')
        row.get_by_role('button', name='Remind me tomorrow').click()
        page.wait_for_selector('.tmr-alert--done')
        self.assertEqual(page.locator('.tmr-alert--done span').inner_text(), 'We’ll remind you tomorrow')
        self.assertEqual(page.locator('#simple-bell .badge').inner_text(), '2')
        self.short.refresh_from_db()
        self.assertEqual((self.short.snoozed_until - timezone.localdate()).days, 1)
        page.get_by_role('button', name='Undo').click()
        page.wait_for_selector('.tmr-alert--done', state='detached')
        self.wait_until(lambda: page.locator('#simple-bell .badge').inner_text() == '3')
        self.short.refresh_from_db()
        self.assertIsNone(self.short.snoozed_until)

    def test_the_button_opens_the_next_step_filled_in(self):
        page = self.drawer()
        page.get_by_role('link', name='Move money').click()
        page.wait_for_url('**/transfers/add/**')
        self.assertEqual(page.locator('[name=amount]').input_value().replace(',', '').split('.')[0], '4727')
        self.short.refresh_from_db()
        self.assertTrue(self.short.is_read)

    def test_a_sent_announcement_is_below_what_needs_you_with_its_own_button(self):
        Announcement.objects.create(title='Happy New Year! Meet the new TrackMyRupee 🎉', status='QUEUED', cta_text='Open my calendar',
                                    body='Your TrackMyRupee just got its biggest update yet.\n\n- One\n- Two', cta_link=reverse('calendar'))
        call_command('send_announcements', stdout=StringIO())
        page = self.drawer()
        self.assertEqual(page.locator('#simple-bell .badge').inner_text(), '4')
        row = page.locator('#notificationsSheet [data-alert]', has_text='Happy New Year!')
        self.assertIn('biggest update yet.', row.inner_text())
        self.assertGreater(row.bounding_box()['y'], page.locator('[data-alert]', has_text='Regalia').bounding_box()['y'])
        row.get_by_role('link', name='Open my calendar').click()
        page.wait_for_url('**' + reverse('calendar') + '**')
        note = Notification.objects.get(slug__startswith='announcement-')
        self.assertTrue(note.is_read)
        Notification.objects.filter(pk=note.pk).update(is_read=False)
        cache.clear()
        desk = self.new_page(self.user)                                          # on a computer: the bell's list, in the same order
        self.open(desk, reverse('home'))
        titles = [t for t in desk.locator('.dropdown-menu a[href*="/notifications/"]').all_text_contents() if t.strip()]
        found = [next(i for i, t in enumerate(titles) if words in t) for words in ('HDFC Bank is', 'Regalia', 'Happy New Year!')]
        self.assertEqual(max(found), found[2])

    def test_mark_all_as_read_empties_the_drawer(self):
        page = self.drawer()
        page.get_by_role('button', name='Mark all as read').click()
        page.wait_for_selector('[data-notification-empty]:not(.d-none)')
        self.assertEqual(page.locator('#simple-bell .badge').count(), 0)
        self.assertEqual(page.locator('.tmr-alert').count(), 0)

    def test_the_page_on_a_phone(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('notification-list'))
        self.assertEqual(page.locator('.tmr-alerts__head').all_inner_texts(), ['Needs you', 'Good to know'])
        page.locator('[data-alert]', has_text='Regalia').get_by_role('button', name='Remind me tomorrow').click()
        page.wait_for_selector('.tmr-alert--done')
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), page.evaluate('innerWidth'))

    def test_the_switches_are_saved(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('profile-settings'))
        page.locator('#id_alert_budgets').click()
        page.get_by_role('button', name='Save changes').click()
        self.wait_until(lambda: UserProfile.objects.get(user=self.user).alert_prefs.get('budgets') is False)
        self.assertTrue(UserProfile.objects.get(user=self.user).alert_prefs['bills'])

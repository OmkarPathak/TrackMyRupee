"""Every kind of notification, made by the real morning job from real entries, followed to the page it opens; and the same alerts
arriving on a phone: delivered to the service worker in a real browser, shown, tapped and answered there."""
import json
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from io import StringIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from expenses import alerts
from expenses.models import (
    Category,
    Expense,
    Loan,
    LoanInterestRate,
    LoanRepayment,
    Notification,
    RecurringTransaction,
    SavingsGoal,
    User,
    UserProfile,
)
from expenses.utils import get_safe_date

from .base import E2ETestCase, make_account, make_user

COMMAND = 'expenses.management.commands.send_notifications'


class Journeys(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.user = make_user()
        User.objects.filter(pk=self.user.pk).update(first_name='Asha')
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE', tier='PRO', is_lifetime=True)

    def scheduled(self, name, amount, day, kind='EXPENSE', **extra):
        return RecurringTransaction.objects.create(**{**dict(
            user=self.user, transaction_type=kind, amount=D(amount), description=name, frequency='MONTHLY', start_date=day, next_due_date=day,
            currency='₹', is_active=True), **extra})

    def spend(self, name, amount, category, day, account):
        return Expense.objects.create(user=self.user, account=account, amount=D(amount), category=category, date=day, currency='₹', description=name)

    def morning(self, day=None, hour=9):
        """The daily job, as it would run at half past nine on that day."""
        day = day or self.today
        now = timezone.make_aware(datetime(day.year, day.month, day.day, hour, 30))
        with patch('django.utils.timezone.now', return_value=now), patch(f'{COMMAND}.send_user_notification') as push:
            call_command('send_notifications', stdout=StringIO())
        return [call.kwargs['payload'] for call in push.call_args_list]

    def seed(self):
        t, tomorrow = self.today, self.today + timedelta(days=1)
        self.bank = make_account(self.user, 'HDFC Bank', balance=10000)
        self.axis = make_account(self.user, 'Axis Bank', balance=90000)
        self.card = make_account(self.user, 'Regalia', 'CREDIT_CARD', -18250, credit_card_due_day=(t + timedelta(days=2)).day)
        self.deposit = make_account(self.user, 'SBI deposit', 'FD', 100000, deposit_rate=D('7'), deposit_start_date=t - timedelta(days=360),
                                    deposit_maturity_date=t + timedelta(days=6))
        self.scheduled('House rent', '16000', t + timedelta(days=3), account=self.bank)
        self.scheduled('Broadband', '1179', tomorrow, account=self.axis)
        self.scheduled('Gym', '900', tomorrow, account=self.axis)
        self.scheduled('Salary', '50000', tomorrow, 'INCOME', account=self.axis)
        self.netflix = self.scheduled('Netflix', '499', t + timedelta(days=25), account=self.axis)
        self.spend('Netflix (Recurring)', '649', 'Entertainment', t - timedelta(days=1), self.axis)
        for _ in range(2):
            self.spend('Zepto', '850', 'Groceries', t - timedelta(days=1), self.axis)
        Category.objects.update_or_create(user=self.user, name='Dining Out', defaults={'limit': D('6000')})
        self.spend('Dinner with friends', '5460', 'Dining Out', t, self.axis)
        self.loan = Loan.objects.create(user=self.user, name='Car loan', loan_type='CAR', initial_principal=D('500000'), duration_months=60,
                                        start_date=t - timedelta(days=62), currency='₹')
        LoanInterestRate.objects.create(loan=self.loan, interest_rate=D('9'), effective_date=self.loan.start_date)
        last = get_safe_date(t.year - (t.month == 1), 12 if t.month == 1 else t.month - 1, t.day)
        LoanRepayment.objects.create(loan=self.loan, from_account=self.axis, amount=D('10380'), principal_portion=D('6630'), interest_portion=D('3750'), date=last)
        self.goal = SavingsGoal.objects.create(user=self.user, name='Goa trip', target_amount=D('10000'), current_amount=D('6000'), currency='₹')


class EveryAlertTests(Journeys):
    KINDS = {'short', 'bills', 'card', 'budget', 'price', 'duplicate', 'deposit', 'goal', 'emi'}

    def drawer(self, page):
        self.open(page, reverse('home'))
        page.click('#simple-bell')
        page.wait_for_selector('#notificationsSheet.show .tmr-alert__title')

    def follow(self, page, note):
        """Tap the alert's button in the drawer (its title when it has none); say where that led."""
        self.drawer(page)
        row = page.locator('#notificationsSheet .tmr-alert', has=page.get_by_text(note.title, exact=True))
        self.assertEqual(row.count(), 1, note.title)
        button = row.locator('.tmr-alert__do')
        with page.expect_navigation(wait_until='domcontentloaded') as going:
            (button if button.count() else row.locator('.tmr-alert__title a')).click()
        self.assertEqual(going.value.status, 200, note.title)
        note.refresh_from_db()
        self.assertTrue(note.is_read, note.title)
        where = urlparse(page.url)
        self.assertEqual(where.path, urlparse(note.link).path, note.title)
        return where.path, {key: value[0] for key, value in parse_qs(where.query).items()}

    def field(self, page, name):
        return page.locator(f'main [name={name}]').first.input_value()

    def test_each_alert_opens_the_page_it_is_about_with_the_details_filled_in(self):
        self.seed()
        self.morning()
        notes = {}
        for note in alerts.current(self.user):
            notes.setdefault(note.kind, []).append(note)
        self.assertLessEqual(self.KINDS, set(notes), {kind: [n.title for n in rows] for kind, rows in notes.items()})
        page = self.new_page(self.user, phone=True)

        _path, asked = self.follow(page, notes['short'][0])
        self.assertEqual((self.field(page, 'to_account'), D(self.field(page, 'amount').replace(',', ''))), (str(self.bank.pk), D('6000')), asked)
        self.follow(page, notes['card'][0])
        self.assertEqual((self.field(page, 'to_account'), D(self.field(page, 'amount').replace(',', ''))), (str(self.card.pk), D('18250')))
        self.follow(page, notes['price'][0])
        self.assertEqual((self.field(page, 'description'), D(self.field(page, 'amount').replace(',', ''))), ('Netflix', D('649')))
        self.follow(page, notes['emi'][0])
        self.assertIn('Car loan', page.locator('main').inner_text())
        self.follow(page, notes['duplicate'][0])
        self.wait_until(lambda: page.locator('main').inner_text().count('Zepto') >= 2, 'both entries are on the page')
        self.assertNotIn('Dinner with friends', page.locator('main').inner_text())
        for kind, text in (('budget', 'Dining Out'), ('deposit', 'SBI deposit'), ('goal', 'Goa trip')):
            self.follow(page, notes[kind][0])
            self.assert_shows(page, text)
        for note in notes['bills']:
            self.follow(page, note)

    def test_every_greeting_and_look_opens_its_page(self):
        bank = make_account(self.user, 'HDFC Bank')
        make_account(self.user, 'Cash', 'CASH', 500)
        self.spend('Lunch', '300', 'Food', date(2027, 1, 20), bank)
        self.scheduled('Rent', '100', date(2027, 2, 25), account=bank)
        UserProfile.objects.filter(user=self.user).update(tier='FREE', is_lifetime=False)
        found = (
            (date(2027, 1, 1), 'Happy New Year, Asha', reverse('expense-create')),
            (date(2027, 2, 3), 'Your January is ready to look at', reverse('analytics')),
            (date(2027, 2, 11), '1 scheduled entry is still to come this month', reverse('calendar')),
            (date(2027, 2, 21), 'Are your balances up to date?', reverse('analytics-networth')),
            (date(2027, 3, 7), 'Eid is almost here', reverse('budget')),
            (date(2027, 3, 15), 'The financial year ends on 31 March', reverse('analytics-cashflow')),
            (date(2027, 4, 1), 'The new financial year is here', reverse('budget')),
            (date(2027, 10, 26), 'Diwali is on Friday', reverse('budget')))
        for day, title, _path in found:         # (all the mornings first: a jump of months would end the session of an open page)
            self.morning(day)
            Notification.objects.filter(user=self.user).update(created_at=timezone.now() + timedelta(days=400))   # (or the job tidies it away)
        Notification.objects.filter(user=self.user).exclude(title__in=[row[1] for row in found]).delete()
        Notification.objects.filter(user=self.user).update(expires_on=None)       # (made for days that are not today)
        page = self.new_page(self.user, phone=True)
        for _day, title, path in found:
            with self.subTest(title):
                self.assertEqual(self.follow(page, Notification.objects.get(user=self.user, title=title))[0], path)
                if path == reverse('analytics'):
                    self.assert_shows(page, 'Jan')

    def test_an_answer_stays_after_the_page_is_opened_again(self):
        self.seed()
        self.morning()
        page = self.new_page(self.user, phone=True)
        for title, choice in (('Regalia', 'Remind me tomorrow'), ('Did you add Zepto twice?', 'They’re both right'), ('Netflix went up', 'It’s a one-off')):
            self.drawer(page)
            row = page.locator('#notificationsSheet .tmr-alert', has_text=title)
            row.get_by_role('button', name=choice).click()
            page.wait_for_selector('.tmr-alert--done')
            self.drawer(page)
            self.assertEqual(page.locator('#notificationsSheet .tmr-alert', has_text=title).count(), 0)
        self.morning()                  # a second run on the same day brings none of them back
        self.drawer(page)
        text = page.locator('#notificationsSheet').inner_text()
        for title in ('Regalia', 'Zepto', 'Netflix went up'):
            self.assertNotIn(title, text)
        self.morning(self.today + timedelta(days=1))
        self.assertTrue(Notification.objects.get(kind='card').snoozed_until == self.today + timedelta(days=1))

    def test_a_choice_that_cannot_be_saved_leaves_the_alert_there(self):
        self.seed()
        self.morning()
        page = self.new_page(self.user, phone=True)
        self.drawer(page)
        page.route('**/notifications/*/answer/', lambda route: route.abort())
        row = page.locator('#notificationsSheet .tmr-alert', has_text='Regalia')
        row.get_by_role('button', name='Remind me tomorrow').click()
        self.wait_until(lambda: row.get_by_role('button', name='Remind me tomorrow').is_enabled(), 'it can be tapped again')
        self.assertEqual(page.locator('.tmr-alert--done').count(), 0)
        toast = page.locator('.tmr-toast', has_text='Could not save that change.')
        toast.wait_for()
        self.assertTrue(toast.evaluate("""e => { const r = e.getBoundingClientRect();
            return e.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)); }"""), 'the message is not behind the drawer')
        self.assertIsNone(Notification.objects.get(kind='card').snoozed_until)

    def test_nothing_is_cut_off_in_any_language_or_width(self):
        self.seed()
        for language in ('en', 'hi', 'mr'):
            UserProfile.objects.filter(user=self.user).update(language=language)
            Notification.objects.filter(user=self.user).delete()
            self.morning()
            for width in (320, 412):
                with self.subTest(language=language, width=width):
                    page = self.new_page(self.user, phone=True)
                    page.set_viewport_size({'width': width, 'height': 700})
                    self.open(page, reverse('notification-list'))
                    self.assertGreater(page.locator('.tmr-alert').count(), 8)
                    wide = page.evaluate("""[...document.querySelectorAll('.tmr-alert, .tmr-alert *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1
                                          || e.getBoundingClientRect().left < 0).map(e => e.className + ' ' + e.textContent.trim().slice(0, 40))""")
                    self.assertEqual(wide, [])
                    small = page.evaluate("[...document.querySelectorAll('.tmr-alert__do')].filter(e => e.getBoundingClientRect().height < 24).length")
                    self.assertEqual(small, 0)

    def test_the_page_on_a_computer(self):
        self.seed()
        self.morning()
        total = alerts.current(self.user).count()
        page = self.new_page(self.user)
        self.open(page, reverse('notification-list'))
        text = page.locator('main').inner_text()
        for note in alerts.current(self.user):
            self.assertIn(note.title, text)
        page.get_by_role('button', name='Mark all as read').first.click()
        self.wait_until(lambda: alerts.current(self.user).count() == 0, f'{total} alerts are read')

    def test_the_switches_decide_what_is_made(self):
        self.seed()
        page = self.new_page(self.user, phone=True)
        keys = ('bills', 'cards', 'budgets', 'checks', 'savings', 'tips', 'push')
        for wanted in (False, True):
            self.open(page, reverse('profile-settings'))
            for key in keys:
                self.assertEqual(page.locator(f'#id_alert_{key}').is_checked(), not wanted, key)
                page.locator(f'#id_alert_{key}').click()
            page.get_by_role('button', name='Save changes').click()
            self.wait_until(lambda: UserProfile.objects.get(user=self.user).alert_prefs.get('push') is wanted)
            Notification.objects.filter(user=self.user).delete()
            self.morning()
            self.assertEqual(self.KINDS <= set(Notification.objects.filter(user=self.user).values_list('kind', flat=True)), wanted)
            self.assertEqual(Notification.objects.filter(user=self.user).exists(), wanted)


class TitleInTheMiddleTests(Journeys):
    def test_the_name_in_the_bar_is_in_the_middle_of_the_screen(self):
        self.seed()
        for n in range(25):
            self.spend(f'Lunch {n}', '100', 'Food', self.today - timedelta(days=n), self.axis)
        page = self.new_page(self.user, phone=True)
        for path in (reverse('profile-settings'), reverse('account-detail', args=[self.axis.uuid])):     # with and without buttons on the right
            with self.subTest(path):
                self.open(page, path)
                page.evaluate('window.scrollTo(0, 600)')
                page.wait_for_selector('.phone-bar--sub.is-on .phone-bar__title')
                off = page.evaluate("""() => { const r = document.querySelector('.phone-bar__title').getBoundingClientRect();
                    return Math.abs(r.left + r.width / 2 - document.documentElement.clientWidth / 2); }""")
                self.assertLess(off, 1.5)


class OnThePhoneTests(Journeys):
    """The push goes to the real service worker, as the browser's push service would hand it over."""

    def subscribe(self):
        from webpush.models import PushInformation, SubscriptionInfo
        info = SubscriptionInfo.objects.create(browser='chrome', endpoint='https://push.example/abc', auth='a', p256dh='p')
        PushInformation.objects.create(user=self.user, subscription=info)

    def phone(self):
        page = self.new_page(self.user, phone=True)
        page.context.grant_permissions(['notifications'], origin=self.live_server_url)
        self.open(page, reverse('home'))
        page.evaluate('navigator.serviceWorker.ready.then(() => true)')
        self.wait_until(lambda: page.context.service_workers, 'the service worker is running')
        self.worker = page.context.service_workers[0]
        self.cdp = page.context.new_cdp_session(page)
        self.registrations = []
        self.cdp.on('ServiceWorker.workerRegistrationUpdated', lambda event: self.registrations.extend(event['registrations']))
        self.cdp.send('ServiceWorker.enable')
        self.wait_until(lambda: self.registrations or page.wait_for_timeout(50), 'the registration is known')
        return page

    def deliver(self, payload):
        self.cdp.send('ServiceWorker.deliverPushMessage', {
            'origin': self.live_server_url, 'registrationId': self.registrations[0]['registrationId'], 'data': json.dumps(payload)})

    def shown(self):
        return self.worker.evaluate("""() => self.registration.getNotifications().then(all => all.map(n => (
            { title: n.title, body: n.body, tag: n.tag, actions: (n.actions || []).map(a => a.title), url: n.data.url })))""")

    def tap(self, action=''):
        """The notification, or one of its buttons, is tapped. (A browser only lets a finger's tap open the app, so here the worker's
        wish to open a page is written down instead.)"""
        self.worker.evaluate("""action => { self.wanted = null;
            clients.matchAll = () => Promise.resolve([]);
            clients.openWindow = url => { self.wanted = url; return Promise.resolve(); };
            return self.registration.getNotifications().then(all => {
                self.dispatchEvent(new NotificationEvent('notificationclick', { notification: all[0], action: action })); }); }""", action)

    def opens(self):
        """Go where the tap asked to."""
        self.wait_until(lambda: self.worker.evaluate('self.wanted') or self.phone_page.wait_for_timeout(50), 'the tap opens the app')
        self.phone_page.goto(self.worker.evaluate('self.wanted'), wait_until='domcontentloaded')
        return urlparse(self.phone_page.url).path

    def only(self, kind, **profile):
        """The morning's one push, for a person who has just this to hear about."""
        self.seed()
        chosen = {key: False for key in alerts.GROUPS} | {alerts.KINDS[kind][0]: True}
        UserProfile.objects.filter(user=self.user).update(alert_prefs={**chosen, **profile})
        RecurringTransaction.objects.filter(user=self.user).delete()
        self.subscribe()
        pushes = self.morning()
        self.assertEqual(len(pushes), 1)
        payload = pushes[0]
        payload['url'] = urlparse(payload['url']).path
        return payload

    def arrives(self, payload):
        self.phone_page = self.phone()
        self.deliver(payload)
        self.wait_until(lambda: self.shown() or self.phone_page.wait_for_timeout(50), 'the notification is on the screen')
        return self.shown()[0]

    def test_an_emi_is_recorded_from_the_lock_screen(self):
        there = self.arrives(self.only('emi'))
        last = self.loan.repayments.get().date
        due = get_safe_date(last.year + last.month // 12, last.month % 12 + 1, last.day)      # (paid on 30 November, asked for on 30 December, also on the 31st)
        title = 'An EMI is due today' if due == self.today else f'An EMI was due on {due:%A}'
        self.assertEqual((there['title'], there['body'], there['actions']), (title, 'Did it go out?', ['Yes, record it', 'Tomorrow']))
        self.tap('record')
        self.wait_until(lambda: [n['title'] for n in self.shown()] == ['EMI recorded'] or self.phone_page.wait_for_timeout(50))
        self.assertEqual(LoanRepayment.objects.filter(loan=self.loan, date=due).count(), 1)            # on the day it was due
        self.assertIsNone(self.worker.evaluate('self.wanted'))        # the app was not opened
        self.assertTrue(Notification.objects.get(kind='emi').is_read)
        self.tap()                                              # and "Tap to see the loan" opens it
        self.assertTrue(self.opens().startswith('/loans/'))
        self.assert_shows(self.phone_page, 'Car loan')

    def test_tomorrow_from_the_lock_screen(self):
        self.arrives(self.only('card'))
        self.tap('tomorrow')
        self.wait_until(lambda: [n['title'] for n in self.shown()] == ['We’ll remind you tomorrow'] or self.phone_page.wait_for_timeout(50))
        self.assertEqual(Notification.objects.get(kind='card').snoozed_until, self.today + timedelta(days=1))

    def test_a_tap_opens_the_next_step(self):
        there = self.arrives(self.only('card'))
        self.assertNotRegex(there['title'] + there['body'], r'\d|₹|Regalia')
        self.tap('open')
        self.assertEqual(self.opens(), reverse('transfer-create'))
        self.assertTrue(Notification.objects.get(kind='card').is_read)

    def test_names_and_amounts_only_when_asked_for(self):
        there = self.arrives(self.only('card', amounts=True))
        self.assertIn('Regalia', there['title'])
        self.assertEqual(there['body'], 'You owe ₹18,250.')

    def test_a_tap_when_signed_out_leads_through_sign_in(self):
        self.arrives(self.only('card'))
        self.phone_page.context.clear_cookies()
        self.tap()
        self.opens()
        self.assertIn('next=', self.phone_page.url)
        self.assertFalse(Notification.objects.get(kind='card').is_read)

    def test_the_new_year_greeting(self):
        make_account(self.user, 'HDFC Bank')
        self.subscribe()
        payload = self.morning(date(2027, 1, 1))[0]
        payload['url'] = urlparse(payload['url']).path
        there = self.arrives(payload)
        self.assertEqual((there['title'], there['actions']), ('Happy New Year, Asha', []))
        self.tap()
        self.assertEqual(self.opens(), reverse('expense-create'))

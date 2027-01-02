"""What each alert says and when (expenses/alerts.py), and what can be done from it."""

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone, translation

from expenses import alerts
from expenses.models import (
    Account,
    Category,
    Expense,
    Loan,
    LoanInterestRate,
    LoanRepayment,
    Notification,
    RecurringTransaction,
    UserProfile,
)

D = Decimal
TUESDAY = date(2026, 12, 29)
COMMAND = 'expenses.management.commands.send_notifications'


class AlertBase(TestCase):
    """The alerts run on Tuesday 29 December 2026, at half past nine in the morning."""
    day = TUESDAY

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('alerts', 'alerts@example.com', 'pw')
        UserProfile.objects.update_or_create(user=self.user, defaults={'tier': 'PRO', 'is_lifetime': True, 'currency': '₹', 'has_seen_tutorial': True})
        self.user = User.objects.get(pk=self.user.pk)
        Account.objects.filter(user=self.user).delete()
        self.bank = self.account('HDFC Bank', 'SAVINGS_ACCOUNT', '12400')
        self.at(self.day)
        self.client.force_login(self.user)

    def at(self, day, hour=9, minute=30):
        if hasattr(self, 'clock'):
            self.clock.stop()
        else:
            self.addCleanup(lambda: self.clock.stop())      # (not patch.stopall: it would also end the runner's offline stand-ins)
        when = timezone.make_aware(datetime(day.year, day.month, day.day, hour, minute))
        self.clock = patch('django.utils.timezone.now', return_value=when)
        self.clock.start()

    def account(self, name, kind, balance='0', **extra):
        return Account.objects.create(user=self.user, name=name, account_type=kind, balance=D(balance), currency='₹', **extra)

    def scheduled(self, name, amount, day, kind='EXPENSE', **extra):
        accounts = {} if kind == 'TRANSFER' else {'account': self.bank}
        return RecurringTransaction.objects.create(**{**dict(
            user=self.user, transaction_type=kind, amount=D(amount), description=name, frequency='MONTHLY', start_date=day,
            next_due_date=day, currency='₹', is_active=True), **accounts, **extra})

    def subscribe(self):
        from webpush.models import PushInformation, SubscriptionInfo
        info = SubscriptionInfo.objects.create(browser='chrome', endpoint='https://push.example/abc', auth='a', p256dh='p')
        PushInformation.objects.create(user=self.user, subscription=info)

    def run_alerts(self):
        with patch(f'{COMMAND}.send_user_notification') as push:
            call_command('send_notifications', stdout=StringIO())
        self.pushes = [call.kwargs['payload'] for call in push.call_args_list]
        return list(Notification.objects.filter(user=self.user).order_by('id'))

    def prefer(self, **prefs):
        UserProfile.objects.filter(user=self.user).update(alert_prefs=prefs)


class ShortAccountTests(AlertBase):
    friday = date(2027, 1, 1)

    def four_payments(self):
        for name, amount in (('Airtel Broadband', '1179'), ('Netflix Premium', '649'), ('Spotify Family', '299')):
            self.scheduled(name, amount, self.friday)
        fund = self.account('Zerodha', 'INVESTMENT')
        self.scheduled('Monthly SIP', '15000', self.friday, 'TRANSFER', from_account=self.bank, to_account=fund)

    def test_four_payments_and_too_little_money_are_one_alert(self):
        self.four_payments()
        found = self.run_alerts()
        self.assertEqual([(n.kind, n.title, n.message) for n in found],
                         [('short', 'HDFC Bank is ₹4,727 short for Friday', '4 payments need ₹17,127. It has ₹12,400.')])
        self.assertTrue(found[0].needs_you)
        self.assertEqual(found[0].link, f'/transfers/add/?to_account={self.bank.pk}&amount=4727.00')
        form = self.client.get(found[0].link).context['form']
        self.assertEqual((form['to_account'].value(), form['amount'].value()), (self.bank.pk, D('4727.00')))

    def test_it_is_said_once_and_kept_up_to_date(self):
        self.four_payments()
        self.run_alerts()
        Account.objects.filter(pk=self.bank.pk).update(balance=D('17000'))
        self.at(TUESDAY + timedelta(days=1))
        with patch(f'{COMMAND}.LedgerReadService.get_account_balances', return_value={self.bank.pk: D('17000')}):
            found = self.run_alerts()
        self.assertEqual([n.title for n in found], ['HDFC Bank is ₹127 short for Friday'])

    def test_it_goes_away_once_the_money_is_there(self):
        self.four_payments()
        self.run_alerts()
        with patch(f'{COMMAND}.LedgerReadService.get_account_balances', return_value={self.bank.pk: D('90000')}):
            found = self.run_alerts()
        self.assertEqual([n.kind for n in found], ['short'])          # (and the payments it spoke for are not announced again)
        self.assertTrue(found[0].is_read)

    def test_money_arriving_first_counts(self):
        self.four_payments()
        self.scheduled('Salary', '50000', self.friday, 'INCOME')
        self.assertNotIn('short', [n.kind for n in self.run_alerts()])

    def test_money_arriving_too_late_does_not(self):
        self.four_payments()
        self.scheduled('Salary', '50000', self.friday + timedelta(days=1), 'INCOME')
        self.assertIn('short', [n.kind for n in self.run_alerts()])

    def test_an_account_nobody_keeps_up_to_date_is_left_alone(self):
        self.four_payments()
        with patch(f'{COMMAND}.LedgerReadService.get_account_balances', return_value={self.bank.pk: D('0')}):
            self.assertNotIn('short', [n.kind for n in self.run_alerts()])


class PaymentTests(AlertBase):
    day = date(2026, 12, 31)          # a Thursday
    friday = date(2027, 1, 1)

    def test_it_is_the_day_before_not_sooner(self):
        self.scheduled('Netflix', '649', self.friday)
        self.at(self.friday - timedelta(days=2))
        self.assertEqual(self.run_alerts(), [])
        self.at(self.friday - timedelta(days=1))
        self.assertEqual(len(self.run_alerts()), 1)

    def test_one_payment_says_what_and_when(self):
        self.scheduled('Netflix', '649', self.friday)
        self.assertEqual([(n.title, n.message, n.needs_you) for n in self.run_alerts()],
                         [('Netflix is due on Friday', '₹649, from HDFC Bank. We’ll add it for you.', False)])

    def test_several_are_one(self):
        for name in ('Netflix', 'Gym', 'Rent'):
            self.scheduled(name, '100', self.friday)
        self.assertEqual([(n.title, n.message) for n in self.run_alerts()],
                         [('3 payments are due on Friday', 'Netflix, Gym and 1 more: ₹300 in all. We’ll add them for you.')])
        self.assertEqual(len(self.run_alerts()), 1)

    def test_it_is_in_the_persons_own_language(self):
        UserProfile.objects.filter(user=self.user).update(language='hi')
        self.scheduled('Netflix', '649', self.friday)
        self.assertRegex(self.run_alerts()[0].title, r'^Netflix [^A-Za-z]+$')
        self.assertTrue(translation.get_language().startswith('en'))


class CardTests(AlertBase):
    def test_a_bill_to_pay_says_what_is_owed(self):
        card = self.account('Regalia', 'CREDIT_CARD', '-18250', credit_card_billing_day=12, credit_card_due_day=1)
        found = self.run_alerts()
        self.assertEqual([(n.title, n.message, n.needs_you) for n in found], [('Your Regalia bill is due on Friday', 'You owe ₹18,250.', True)])
        self.assertEqual(found[0].link, f'/transfers/add/?to_account={card.pk}&amount=18250.00')

    def test_nothing_owed_says_nothing(self):
        self.account('Regalia', 'CREDIT_CARD', '0', credit_card_due_day=1)
        self.assertEqual(self.run_alerts(), [])


class CheckTests(AlertBase):
    def spend(self, amount, text='Zepto', day=TUESDAY - timedelta(days=1), **extra):
        return Expense.objects.create(user=self.user, account=self.bank, amount=D(amount), category='Food', date=day, currency='₹', description=text, **extra)

    def test_the_same_entry_twice(self):
        self.spend(850)
        self.spend(850)
        found = self.run_alerts()
        self.assertEqual([(n.kind, n.title, n.message) for n in found],
                         [('duplicate', 'Did you add Zepto twice?', 'Monday: ₹850 from HDFC Bank, entered 2 times.')])
        page = self.client.get(found[0].link)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Zepto')

    def test_they_are_both_right_is_the_end_of_it(self):
        self.spend(850)
        self.spend(850)
        note = self.run_alerts()[0]
        reply = self.client.post(reverse('notification-answer', args=[note.uuid]), {'do': 'fine'}, headers={'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual(reply.json(), {'success': True, 'count': 0})
        self.assertEqual([n.is_read for n in self.run_alerts()], [True])

    def test_a_price_that_went_up_offers_the_new_amount(self):
        rent = self.scheduled('Netflix', '499', TUESDAY + timedelta(days=20))
        self.spend(649, 'Netflix (Recurring)')
        note = self.run_alerts()[0]
        self.assertEqual((note.kind, note.title, note.message), ('price', 'Netflix went up by ₹150', '₹649 this time, ₹499 before.'))
        self.assertEqual(self.client.get(note.link).context['form']['amount'].value(), D('649.00'))
        rent.refresh_from_db()
        self.assertEqual(rent.amount, D('499'))                       # nothing changes until it is saved

    def test_the_same_price_says_nothing(self):
        self.scheduled('Netflix', '499', TUESDAY + timedelta(days=20))
        self.spend(499, 'Netflix (Recurring)')
        self.assertEqual(self.run_alerts(), [])

    def test_a_deposit_about_to_mature(self):
        self.account('SBI deposit', 'FD', '100000', deposit_rate=D('7'), deposit_start_date=date(2026, 1, 5), deposit_maturity_date=date(2027, 1, 5))
        note = self.run_alerts()[0]
        self.assertEqual((note.kind, note.title), ('deposit', 'SBI deposit matures on 5 Jan'))
        self.assertRegex(note.message, r'^You’ll get about ₹1,0\d,\d{3}\.$')


class BudgetTests(AlertBase):
    def rows(self, spent, today, limit=6000, said=lambda slug: False):
        return alerts.budgets([(1, 'Dining Out', D(spent), D(limit))], date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 1), '₹', today, said)

    def test_close_to_the_limit_says_what_keeps_you_within_it(self):
        found = self.rows(5460, TUESDAY)[0]
        self.assertEqual((found.title, found.message), ('Dining Out is close to its limit', '₹540 left for 3 days. ₹180 a day keeps you within it.'))

    def test_a_fast_start_is_mentioned_early(self):
        self.assertEqual([a.title for a in self.rows(4300, date(2026, 12, 12))], ['Dining Out is close to its limit'])
        self.assertEqual(self.rows(4300, date(2026, 12, 28)), [])      # the same amount late in the month is fine
        self.assertEqual(self.rows(4300, date(2026, 12, 3)), [])       # one big bill in the first days is not a pace

    def test_several_budgets_are_one_alert(self):
        for name in ('Food', 'Fuel', 'Fun'):
            Category.objects.update_or_create(user=self.user, name=name, defaults={'limit': D('1000')})
            Expense.objects.create(user=self.user, account=self.bank, amount=D('900'), category=name, date=TUESDAY, currency='₹', description=name)
        found = [n for n in self.run_alerts() if n.kind == 'budget']
        self.assertEqual([(n.title, n.message) for n in found], [('3 budgets are close to their limits', 'Food, Fuel and 1 more.')])
        self.assertEqual(len([n for n in self.run_alerts() if n.kind == 'budget']), 1)


class EmiTests(AlertBase):
    def setUp(self):
        super().setUp()
        self.loan = Loan.objects.create(user=self.user, name='Car loan', loan_type='CAR', initial_principal=D('500000'), duration_months=60,
                                        start_date=date(2026, 10, 29), currency='₹')
        LoanInterestRate.objects.create(loan=self.loan, interest_rate=D('9'), effective_date=date(2026, 10, 29))
        self.last = LoanRepayment.objects.create(loan=self.loan, from_account=self.bank, amount=D('10380'), principal_portion=D('6630'),
                                                 interest_portion=D('3750'), date=date(2026, 11, 29))

    def answer(self, note, do):
        return self.client.post(reverse('alert-answer'), json.dumps({'token': alerts.answer_token(note), 'do': do}), content_type='application/json')

    def test_it_asks_on_the_day(self):
        note = self.run_alerts()[0]
        self.assertEqual((note.kind, note.title, note.message), ('emi', 'Your Car loan EMI is due today', '₹10,380, like last time. Did it go out?'))
        self.assertEqual(self.client.get(note.link).status_code, 200)

    def test_an_emi_on_a_schedule_is_not_asked_about(self):
        self.scheduled('EMI', '10380', date(2027, 1, 20), 'LOAN', loan=self.loan)
        self.assertEqual(self.run_alerts(), [])

    def test_yes_on_the_lock_screen_records_it_once(self):
        note = self.run_alerts()[0]
        self.client.logout()
        for _ in range(2):
            reply = self.answer(note, 'record')
            self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json()['notification']['head'], 'EMI recorded')
        made = LoanRepayment.objects.filter(loan=self.loan).exclude(pk=self.last.pk).get()
        self.assertEqual((made.date, made.amount, made.from_account_id), (TUESDAY, D('10380'), self.bank.pk))
        self.assertEqual(made.principal_portion + made.interest_portion, D('10380'))
        self.assertGreater(made.principal_portion, self.last.principal_portion - 1)
        note.refresh_from_db()
        self.assertTrue(note.is_read)

    def test_a_changed_or_someone_elses_token_does_nothing(self):
        note = self.run_alerts()[0]
        for token in ('', 'x', alerts.answer_token(note)[:-2] + 'zz'):
            reply = self.client.post(reverse('alert-answer'), json.dumps({'token': token, 'do': 'record'}), content_type='application/json')
            self.assertEqual(reply.status_code, 403)
        self.assertEqual(LoanRepayment.objects.filter(loan=self.loan).count(), 1)

    def test_only_an_emi_alert_can_record(self):
        note = Notification.objects.create(user=self.user, title='x', message='y', kind='card', metadata={'do': 'pay'})
        self.assertEqual(self.answer(note, 'record').status_code, 400)

    def test_tomorrow_brings_it_back_tomorrow(self):
        self.subscribe()
        note = self.run_alerts()[0]
        self.assertEqual(len(self.pushes), 1)
        self.assertEqual(self.answer(note, 'tomorrow').status_code, 200)
        self.assertEqual(alerts.current(self.user).count(), 0)
        self.run_alerts()
        self.assertEqual(self.pushes, [])
        self.at(TUESDAY + timedelta(days=1))
        found = self.run_alerts()
        self.assertEqual([n.title for n in alerts.current(self.user)], ['Your Car loan EMI was due on Tuesday'])
        self.assertEqual((len(found), len(self.pushes)), (1, 1))


class PushTests(AlertBase):
    def setUp(self):
        super().setUp()
        self.subscribe()
        self.card = self.account('Regalia', 'CREDIT_CARD', '-18250', credit_card_due_day=1)
        self.scheduled('Netflix', '649', TUESDAY + timedelta(days=1))

    def test_one_a_day_and_the_one_that_needs_you(self):
        self.run_alerts()
        self.assertEqual([p['head'] for p in self.pushes], ['A card bill is due on Friday'])
        self.assertEqual([a['title'] for a in self.pushes[0]['actions']], ['Pay now', 'Tomorrow'])
        self.run_alerts()
        self.assertEqual(self.pushes, [])

    def test_nothing_private_unless_asked_for(self):
        self.run_alerts()
        self.assertNotRegex(json.dumps([self.pushes[0]['head'], self.pushes[0]['body']], ensure_ascii=False), r'\d|₹|Regalia')
        Notification.objects.all().delete()
        self.prefer(amounts=True)
        self.run_alerts()
        self.assertEqual((self.pushes[0]['head'], self.pushes[0]['body']), ('Your Regalia bill is due on Friday', 'You owe ₹18,250.'))

    def test_never_at_night_but_the_morning_run_sends_it(self):
        self.at(TUESDAY, hour=2)
        self.run_alerts()
        self.assertEqual(self.pushes, [])
        self.at(TUESDAY)
        self.run_alerts()
        self.assertEqual(len(self.pushes), 1)

    def test_the_switches(self):
        self.prefer(push=False)
        self.assertEqual(len(self.run_alerts()), 2)
        self.assertEqual(self.pushes, [])
        Notification.objects.all().delete()
        self.prefer(cards=False)
        self.assertEqual([n.kind for n in self.run_alerts()], ['bills'])

    def test_one_persons_trouble_does_not_stop_the_others(self):
        with patch(f'{COMMAND}.Command._process_short_accounts', side_effect=[RuntimeError('x')] + [None] * 9):
            User.objects.create_user('zz-second', 'z@example.com', 'pw')
            call_command('send_notifications', stdout=StringIO())


class ScreenTests(AlertBase):
    def note(self, **extra):
        return Notification.objects.create(**{**dict(user=self.user, title='Your Regalia bill is due on Friday', message='You owe ₹18,250.', kind='card',
                                                     needs_you=True, link='/accounts/list/', metadata={'do': 'pay', 'later': 'tomorrow'}), **extra})

    def test_the_drawer_has_two_parts(self):
        self.note()
        self.note(title='Dining Out', kind='budget', needs_you=False, metadata={})
        html = self.client.get(reverse('notification-sheet')).content.decode()
        self.assertLess(html.index('Needs you'), html.index('Regalia'))
        self.assertLess(html.index('Regalia'), html.index('Good to know'))
        self.assertIn('Pay now', html)
        self.assertIn('Remind me tomorrow', html)

    def test_the_soonest_comes_first(self):
        self.note(title='No day')
        self.note(title='Friday', expires_on=date(2027, 1, 1))
        self.note(title='Tomorrow', expires_on=date(2026, 12, 30))
        self.assertEqual([n.title for n in self.client.get(reverse('notification-list')).context['alerts_need']], ['Tomorrow', 'Friday', 'No day'])

    def test_home_does_not_carry_the_list(self):
        self.note()
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        html = self.client.get(reverse('home')).content.decode()
        self.assertIn(reverse('notification-sheet'), html)
        self.assertNotIn('Remind me tomorrow', html)

    def test_put_off_and_taken_back(self):
        note = self.note()
        url = reverse('notification-answer', args=[note.uuid])
        ajax = {'X-Requested-With': 'XMLHttpRequest'}
        self.assertEqual(self.client.post(url, {'do': 'tomorrow'}, headers=ajax).json()['count'], 0)
        self.assertEqual(self.client.post(url, {'do': 'undo'}, headers=ajax).json()['count'], 1)
        self.assertEqual(self.client.post(url, {'do': 'nonsense'}, headers=ajax).status_code, 400)

    def test_marking_all_read_leaves_what_was_put_off(self):
        note = self.note()
        alerts.answer(note, 'tomorrow')
        self.client.post(reverse('mark-all-read'))
        note.refresh_from_db()
        self.assertFalse(note.is_read)

    def test_someone_elses_alert_cannot_be_answered(self):
        other = User.objects.create_user('other', 'o@example.com', 'pw')
        note = self.note(user=other)
        self.assertEqual(self.client.post(reverse('notification-answer', args=[note.uuid]), {'do': 'fine'}).status_code, 404)

    def test_a_day_that_has_passed_is_history(self):
        self.note(expires_on=TUESDAY - timedelta(days=1))
        page = self.client.get(reverse('notification-list'))
        self.assertEqual((page.context['alerts_need'], len(page.context['earlier'])), ([], 1))

    def test_the_settings_are_saved_and_an_older_page_leaves_them_alone(self):
        url = reverse('profile-settings')
        base = {'auth_email': 'alerts@example.com', 'salary_date': '1', 'first_name': 'A', 'last_name': 'B'}
        self.assertContains(self.client.get(url), 'On your phone’s lock screen')
        self.client.post(url, {**base, 'alerts_shown': '1', 'alert_bills': 'on', 'alert_push': 'on'})
        saved = alerts.prefs(UserProfile.objects.get(user=self.user))
        self.assertEqual(saved, {'bills': True, 'cards': False, 'budgets': False, 'checks': False, 'savings': False, 'tips': False, 'push': True, 'amounts': False})
        self.client.post(url, base)
        self.assertEqual(alerts.prefs(UserProfile.objects.get(user=self.user)), saved)

    def test_the_wallet_is_on_until_it_is_turned_off_and_an_older_page_leaves_it_alone(self):
        url = reverse('profile-settings')
        base = {'auth_email': 'alerts@example.com', 'salary_date': '1', 'first_name': 'A', 'last_name': 'B'}
        on = lambda: UserProfile.objects.get(user=self.user).wallet_animations
        self.assertContains(self.client.get(url), 'id="tmr-art-expense"')
        self.client.post(url, base)
        self.assertTrue(on())
        self.client.post(url, {**base, 'animations_shown': '1'})
        self.assertFalse(on())
        self.assertNotContains(self.client.get(url), 'id="tmr-art-')
        self.client.post(url, base)
        self.assertFalse(on())
        self.client.post(url, {**base, 'animations_shown': '1', 'wallet_animations': 'on'})
        self.assertTrue(on())

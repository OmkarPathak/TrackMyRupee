"""Home and Analytics on a phone: the figures they show are the ones the rest of the app shows."""
from datetime import date, datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone, translation

from expenses.analytics.phone import line_path, shift_months
from expenses.models import Account, CapitalEvent, Expense, Income, Loan, LoanRepayment, RecurringTransaction
from expenses.tests.detailed import setUpModule, tearDownModule  # noqa: F401  (about the Detailed dashboard)

D = Decimal


class ShapeTests(SimpleTestCase):
    def test_a_month_back_from_the_31st_is_the_last_day_of_the_shorter_month(self):
        self.assertEqual(shift_months(date(2026, 3, 31), -1), date(2026, 2, 28))
        self.assertEqual(shift_months(date(2026, 1, 15), -1), date(2025, 12, 15))

    def test_a_line_runs_from_its_first_value_to_its_last(self):
        line = line_path([0, 50, 100], 0, 100, 5)
        self.assertEqual(line['points'], [(0.0, 100.0), (25.0, 50.0), (50.0, 0.0)])
        self.assertEqual((line['end_x'], line['end_y']), (50.0, 0.0))


class Base(TestCase):
    """December spending 10,000 with 3,000 loan interest beside it, against 20,000 in November. Today is 15 January."""
    TODAY = date(2026, 1, 15)

    def setUp(self):
        cache.clear()
        fixed = timezone.make_aware(datetime(2026, 1, 15, 12))
        patcher = mock.patch('django.utils.timezone.now', return_value=fixed)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = User.objects.create_user('phone_report', password='pw')
        profile = self.user.profile
        profile.has_seen_tutorial = profile.consent_granted = True
        profile.save()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('100000'))
        self.spend('Rent', 6000, date(2025, 12, 5))
        self.spend('Food', 4000, date(2025, 12, 20))
        self.spend('Rent', 20000, date(2025, 11, 25))
        Income.objects.create(user=self.user, date=date(2025, 12, 1), amount=D('50000'), source='Salary', account=self.bank)
        loan = Loan.objects.create(user=self.user, name='Car', loan_type='CAR', initial_principal=D('100000'), duration_months=24,
                                   start_date=date(2025, 10, 1), is_active=True)
        LoanRepayment.objects.create(loan=loan, date=date(2025, 12, 10), amount=D('9000'), principal_portion=D('6000'), interest_portion=D('3000'),
                                     from_account=self.bank)
        self.client.force_login(self.user)

    def spend(self, category, amount, when):
        return Expense.objects.create(user=self.user, date=when, amount=D(amount), description=category, category=category, account=self.bank)

    def home(self, **params):
        response = self.client.get(reverse('home'), params)
        self.assertEqual(response.status_code, 200)
        return response.context['phone_home']


class HomeTests(Base):
    def test_last_month_is_held_against_the_month_before(self):
        home = self.home(time_period='last_month')
        self.assertEqual(home['amount'], '₹13,000')
        self.assertEqual(home['loan_note'], 'Includes ₹3,000 loan interest')
        self.assertEqual((home['delta']['tone'], home['delta']['strong'], home['delta']['text']), ('good', '₹7,000', 'less than November'))
        self.assertEqual([s['amount'] for s in home['stats']], ['₹50,000', '₹0', '₹37,000'])
        self.assertEqual(home['stats'][2]['note'], '74% of income')

    def test_the_line_ends_at_the_figure_over_it(self):
        chart = self.home(time_period='last_month')['chart']
        self.assertEqual(chart['text'], 'December ₹13,000')
        self.assertEqual(chart['line']['end_x'], 100)
        self.assertEqual(chart['before']['text'], 'November ₹20,000')

    def test_a_month_still_running_is_held_against_as_many_days(self):
        self.spend('Food', 7000, date(2026, 1, 3))
        home = self.home()
        # by 15 December 6,000 of rent and 3,000 of interest had gone: the 4,000 of the 20th is not held against it
        self.assertEqual((home['delta']['arrow'], home['delta']['strong'], home['delta']['text']),
                         ('down', '₹2,000', 'less than the same days of December'))

    def test_with_the_whole_emi_counted_it_says_so(self):
        self.user.profile.count_loan_payments_as_spending = True
        self.user.profile.save()
        home = self.home(time_period='last_month')
        self.assertEqual((home['amount'], home['loan_note']), ('₹19,000', 'Includes ₹9,000 of loan payments'))

    def test_a_payment_method_filter_leaves_out_the_line_and_not_the_figure(self):
        home = self.home(time_period='last_month', payment_method='Cash')
        self.assertIsNone(home['chart'])
        self.assertIsNone(home['delta'])
        self.assertTrue(home['amount'])

    def test_the_arrows_keep_a_payment_method_and_still_name_the_month(self):
        response = self.client.get(reverse('home') + '?year=2025&month=12&payment_method=UPI')
        self.assertEqual(response.context['prev_month_url'], reverse('home') + '?payment_method=UPI&year=2025&month=11')
        self.assertEqual(response.context['next_month_url'], reverse('home') + '?payment_method=UPI&year=2026&month=1')

    def test_a_month_in_the_address_tells_the_toolbar_its_days(self):
        def days():
            state = self.client.get(reverse('home') + '?year=2025&month=11').context['applied_state']
            return state['time_period'], state['start_date'], state['end_date']
        self.assertEqual(days(), ('custom', '2025-11-01', '2025-11-30'))
        self.user.profile.salary_date = 25
        self.user.profile.save()
        cache.clear()
        self.assertEqual(days(), ('custom', '2025-11-25', '2025-12-24'))

    def test_every_period_opens(self):
        for period in ('today', 'last_3_months', 'last_6_months', 'this_year', 'all', 'calendar_month'):
            with self.subTest(period=period):
                self.assertTrue(self.home(time_period=period)['amount'])

    def test_someone_with_nothing_yet_sees_a_zero_and_a_way_to_add(self):
        Expense.objects.all().delete(), Income.objects.all().delete(), LoanRepayment.objects.all().delete()
        response = self.client.get(reverse('home'))
        self.assertEqual(response.context['phone_home']['amount'], '₹0')
        self.assertContains(response, 'Add an expense to watch your breakdown appear.')

    def test_coming_up_is_what_falls_due_in_the_next_month(self):
        for name, start in (('Netflix', date(2026, 1, 20)), ('Insurance', date(2026, 9, 1))):
            RecurringTransaction.objects.create(user=self.user, description=name, amount=D('649'), transaction_type='EXPENSE', category='Bills',
                                                frequency='MONTHLY', start_date=start, account=self.bank)
        self.assertEqual([(r['name'], r['date'], r['amount']) for r in self.home()['coming']], [('Netflix', '20 Jan', '₹649')])


class SameFigureTests(Base):
    """Home, Analytics and Transactions say the same for the same month."""

    def test_spent_is_one_figure_everywhere(self):
        period = {'time_period': 'last_month'}
        analytics = self.client.get(reverse('analytics'), period).context['phone']
        transactions = self.client.get(reverse('all-transactions'), period)
        self.assertEqual(self.home(**period)['amount'], '₹13,000')
        self.assertEqual((analytics['amount'], analytics['loan_note']), ('₹13,000', 'Includes ₹3,000 loan interest'))
        self.assertEqual(transactions.context['phone']['spent_amount'], D('13000'))
        self.assertContains(transactions, 'Includes ₹3,000 loan interest')

    def test_with_a_type_chosen_transactions_shows_only_that_type(self):
        response = self.client.get(reverse('all-transactions'), {'time_period': 'last_month', 'type': 'EXPENSE'})
        self.assertEqual(response.context['phone']['spent_amount'], D('10000'))
        self.assertNotContains(response, 'loan interest')

    def test_a_big_purchase_kept_out_of_spending_stays_out_of_all_three(self):
        CapitalEvent.objects.create(user=self.user, date=date(2025, 12, 12), amount=D('90000'), category='Vehicle',
                                    subtype='vehicle_purchase', account=self.bank, exclude_from_averages=True)
        self.test_spent_is_one_figure_everywhere()


class AnalyticsTests(Base):
    def tab(self, name, **params):
        response = self.client.get(reverse(name), {'time_period': 'last_month', **params})
        self.assertEqual(response.status_code, 200)
        return response.context['phone']

    def test_six_months_of_bars_with_the_chosen_one_marked(self):
        bars = self.tab('analytics')['chart']['bars']
        self.assertEqual([b['label'] for b in bars][-2:], ['Dec', 'Jan'])
        self.assertEqual([b['label'] for b in bars if b['on']], ['Dec'])
        self.assertEqual(len(bars), 6)
        self.assertEqual(bars[-2]['full'], '₹13,000')

    def test_categories_add_up_to_what_was_spent(self):
        self.assertEqual(self.tab('analytics')['count'], 3)
        rows = [b for b in self.screen('spend', 'categories')['blocks'] if b['kind'] == 'categories'][0]['items']
        self.assertEqual([(r['name'], r['amount']) for r in rows], [('Rent', '₹6,000'), ('Food', '₹4,000'), ('Loan interest', '₹3,000')])

    def test_kept_is_income_less_spending(self):
        phone = self.tab('analytics-cashflow')
        self.assertEqual((phone['amount'], phone['share']), ('₹37,000', '74%'))
        self.assertEqual([f['amount'] for f in phone['flows']], ['₹50,000', '₹13,000', '₹0'])

    def screen(self, tab, key, **params):
        response = self.client.get(reverse('analytics-page', args=[tab, key]), {'time_period': 'last_month', **params})
        self.assertEqual(response.status_code, 200)
        return response.context['s']

    def test_every_look_closer_row_has_a_page_with_something_in_it(self):
        for name, tab in (('analytics', 'spend'), ('analytics-cashflow', 'cashflow'), ('analytics-networth', 'networth')):
            for period in ('last_month', 'last_6_months', 'this_year', 'today', 'all'):
                with self.subTest(tab=name, period=period):
                    response = self.client.get(reverse(name), {'time_period': period})
                    for row in response.context['phone'].get('look', ()):
                        page = self.client.get(reverse('analytics-page', args=[tab, row['key']]), {'time_period': period})
                        self.assertEqual(page.status_code, 200, row['key'])
                        self.assertNotContains(page, 'Nothing to show for these dates.', msg_prefix=row['key'])

    def test_it_reads_in_hindi(self):
        from expenses.tests.test_translations import compile_catalogues
        compile_catalogues()
        self.user.profile.language = 'hi'
        self.user.profile.save()
        with translation.override('hi'):
            self.assertIn('लोन ब्याज', self.tab('analytics')['loan_note'])

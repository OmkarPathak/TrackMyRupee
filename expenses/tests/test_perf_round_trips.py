"""Fewer trips to the database on the pages people open most: a page's queries do not grow with what it shows, and the
figures it works out are the same."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from expenses.account_valuation import DepositMovements, get_baseline_deposit
from expenses.investments_overview import build_investments_overview
from expenses.ledger_read_service import LedgerReadService
from expenses.models import (
    Account,
    CapitalEvent,
    Expense,
    Income,
    Loan,
    LoanTopUp,
    Transfer,
    UserProfile,
)
from expenses.views.accounts import AccountDetailView

D = Decimal


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('roundtrips', 'r@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', currency='₹', has_seen_tutorial=True, consent_granted=True,
                                                          app_tour_pending=False)
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.bank = self.account('Bank', balance='50000')
        self.other = self.account('Other', balance='1000')

    def account(self, name, kind='SAVINGS_ACCOUNT', balance='0', **extra):
        return Account.objects.create(user=self.user, name=name, account_type=kind, balance=D(balance), currency='₹', **extra)

    def queries(self, call):
        with CaptureQueriesContext(connection) as captured:
            result = call()
        return len(captured), result


class DepositBaselineTests(Base):
    def test_an_fd_with_a_principal_never_reads_the_ledger(self):
        """Only what was paid out of it is looked up, once for every deposit that is valued together."""
        fd = self.account('FD', 'FD', balance='100000', deposit_principal=D('100000'), deposit_rate=D('7'),
                          deposit_start_date=self.today - timedelta(days=30), deposit_maturity_date=self.today + timedelta(days=300))
        another = self.account('FD 2', 'FD', balance='5', deposit_principal=D('5'), deposit_rate=D('7'), deposit_start_date=self.today)
        movements = DepositMovements.load([fd, another])
        count, baseline = self.queries(lambda: get_baseline_deposit(fd, movements=movements))
        self.assertEqual((count, baseline), (2, D('100000.00')))            # (the transfers out and the expenses, of both)
        count, baseline = self.queries(lambda: get_baseline_deposit(another, movements=movements))
        self.assertEqual((count, baseline), (0, D('5.00')))

    def test_a_deposit_with_no_principal_reads_the_ledger_once_only_when_it_has_to(self):
        ppf = self.account('PPF', 'PPF', balance='75000', deposit_rate=D('7.1'), deposit_start_date=self.today - timedelta(days=30))
        count, baseline = self.queries(lambda: get_baseline_deposit(ppf))
        self.assertEqual(baseline, D('75000.00'))
        self.assertGreater(count, 0)

    def test_a_ledger_balance_that_is_given_is_used_without_a_query(self):
        ppf = self.account('PPF', 'PPF', balance='75000', deposit_rate=D('7.1'), deposit_start_date=self.today - timedelta(days=30))
        count, baseline = self.queries(lambda: get_baseline_deposit(ppf, ledger_balance=D('123.45')))
        self.assertEqual((count, baseline), (0, D('123.45')))


class InvestmentsOverviewTests(Base):
    def schemes(self, n):
        start = Account.objects.filter(user=self.user, account_type='EPF').count()
        for i in range(start, start + n):
            self.account(f'Scheme {i}', 'EPF', balance='10000', deposit_rate=D('8'), deposit_start_date=self.today - timedelta(days=90))

    def test_deposits_without_a_principal_cost_the_same_number_of_queries_however_many_there_are(self):
        self.schemes(2)
        few, _ = self.queries(lambda: build_investments_overview(self.user))
        self.schemes(6)
        many, overview = self.queries(lambda: build_investments_overview(self.user))
        self.assertEqual(few, many)
        self.assertEqual(len(overview['schemes']), 8)

    def test_their_invested_amount_is_still_the_ledger_balance(self):
        self.schemes(1)
        overview = build_investments_overview(self.user)
        row = overview['schemes'][0]
        self.assertEqual(row['invested'], D('10000.00'))


class AccountPageTests(Base):
    def entry(self, model, days_ago, **fields):
        when = self.today - timedelta(days=days_ago)
        if model is Expense:
            return Expense.objects.create(user=self.user, account=self.bank, date=when, amount=D('10'), base_amount=D('10'),
                                          description='x', category='Food', currency='₹', **fields)
        if model is Income:
            return Income.objects.create(user=self.user, account=self.bank, date=when, amount=D('10'), base_amount=D('10'),
                                         source='Salary', source_type='Salary', currency='₹', **fields)
        return Transfer.objects.create(user=self.user, from_account=self.other, to_account=self.bank, amount=D('10'), date=when, **fields)

    def earliest(self, account=None):
        return AccountDetailView.earliest_transaction_date(account or self.bank, self.user)

    def test_no_transactions_means_no_date(self):
        self.assertIsNone(self.earliest())

    def test_the_earliest_of_every_kind_is_found(self):
        self.entry(Expense, 40)
        self.entry(Income, 90)
        self.entry(Transfer, 60)
        self.assertEqual(self.earliest(), self.today - timedelta(days=90))

    def test_each_kind_can_be_the_earliest(self):
        kinds = [(Expense, 200), (Income, 300), (Transfer, 400)]
        for model, days in kinds:
            Expense.objects.all().delete(), Income.objects.all().delete(), Transfer.objects.all().delete()
            self.entry(model, days)
            self.assertEqual(self.earliest(), self.today - timedelta(days=days), model.__name__)

    def test_a_capital_event_counts_too(self):
        CapitalEvent.objects.create(user=self.user, account=self.bank, date=self.today - timedelta(days=500), amount=D('100'),
                                    currency='₹', subtype='large_purchase', include_in_net_worth=True)
        self.entry(Expense, 10)
        self.assertEqual(self.earliest(), self.today - timedelta(days=500))

    def test_a_capital_event_left_out_of_net_worth_does_not_count(self):
        CapitalEvent.objects.create(user=self.user, account=self.bank, date=self.today - timedelta(days=500), amount=D('100'),
                                    currency='₹', subtype='large_purchase', include_in_net_worth=False)
        self.entry(Expense, 10)
        self.assertEqual(self.earliest(), self.today - timedelta(days=10))

    def test_other_accounts_and_other_people_do_not_count(self):
        Expense.objects.create(user=self.user, account=self.other, date=self.today - timedelta(days=700), amount=D('1'), base_amount=D('1'),
                               description='y', category='Food', currency='₹')
        stranger = User.objects.create_user('someone', 's@example.com', 'pw')
        theirs = Account.objects.create(user=stranger, name='Theirs', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')
        Expense.objects.create(user=stranger, account=theirs, date=self.today - timedelta(days=900), amount=D('1'), base_amount=D('1'),
                               description='z', category='Food', currency='₹')
        self.entry(Income, 30)
        self.assertEqual(self.earliest(), self.today - timedelta(days=30))

    def test_it_is_one_query_however_much_history_there_is(self):
        for n in range(20):
            self.entry(Expense, 10 + n)
            self.entry(Income, 5 + n)
        count, found = self.queries(self.earliest)
        self.assertEqual(count, 1)
        self.assertEqual(found, self.today - timedelta(days=29))

    def test_the_trend_is_monthly_for_an_old_account_and_daily_for_a_new_one(self):
        view = AccountDetailView()
        self.assertEqual(view.get_trend_data(self.bank, self.user)['type'], 'daily')            # nothing yet
        self.entry(Expense, 10)
        self.assertEqual(view.get_trend_data(self.bank, self.user)['type'], 'daily')
        self.entry(Expense, 200)
        trend = view.get_trend_data(self.bank, self.user)
        self.assertEqual((trend['type'], len(trend['labels'])), ('monthly', 13))

    def test_the_page_reads_the_ledger_balance_once(self):
        self.entry(Expense, 200)
        with patch.object(LedgerReadService, 'get_account_balance', wraps=LedgerReadService.get_account_balance) as read:
            response = self.client.get(reverse('account-detail', kwargs={'pk': self.bank.uuid}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(len(response.context['trend_data']['values']), 13)

    def test_the_trend_still_ends_on_the_accounts_balance(self):
        self.entry(Expense, 200)
        response = self.client.get(reverse('account-detail', kwargs={'pk': self.bank.uuid}))
        self.assertEqual(Decimal(str(response.context['trend_data']['values'][-1])), D(str(response.context['account'].display_balance)))


class LoanPageTests(Base):
    def setUp(self):
        super().setUp()
        self.loan = Loan.objects.create(user=self.user, name='Car', loan_type='CAR', initial_principal=D('500000'), duration_months=60,
                                        start_date=self.today - timedelta(days=200), currency='₹')
        for n in range(3):
            LoanTopUp.objects.create(loan=self.loan, date=self.today - timedelta(days=100 - n), amount=D('10000'), extra_months=2)

    def test_the_top_up_totals_are_not_summed_again_each_time_they_are_read(self):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(reverse('loan-detail', kwargs={'pk': self.loan.uuid}))
        self.assertEqual(response.status_code, 200)
        separate_sums = [q for q in captured.captured_queries if q['sql'].startswith('SELECT SUM(') and 'loantopup' in q['sql']]
        self.assertEqual(separate_sums, [])

    def test_the_page_still_shows_the_loan_with_its_top_ups(self):
        response = self.client.get(reverse('loan-detail', kwargs={'pk': self.loan.uuid}))
        loan = response.context['loan']
        self.assertEqual((loan.total_principal, loan.total_duration_months), (D('530000.00'), 66))


class LedgerCompareLoggingTests(Base):
    def read(self):
        with self.assertLogs('expenses.ledger_read_service', level='INFO') as logged:
            LedgerReadService.get_account_balances([self.bank, self.other])
            logging_ = [r for r in logged.records if r.getMessage() == 'ledger_read_compare']
        return len(logging_)

    def test_it_logs_a_sample_by_default_not_every_read(self):
        import os
        if 'LEDGER_READ_COMPARE_SAMPLE_RATE' in os.environ:
            self.skipTest('the environment sets the sample rate')
        from django.conf import settings
        self.assertLess(settings.LEDGER_READ_COMPARE_SAMPLE_RATE, 1)
        self.assertGreater(settings.LEDGER_READ_COMPARE_SAMPLE_RATE, 0)

    @override_settings(LEDGER_READ_COMPARE_ENABLED=True, LEDGER_READ_COMPARE_SAMPLE_RATE=1.0)
    def test_at_a_full_sample_every_account_is_logged(self):
        self.assertEqual(self.read(), 2)

    @override_settings(LEDGER_READ_COMPARE_ENABLED=True, LEDGER_READ_COMPARE_SAMPLE_RATE=0.0)
    def test_at_no_sample_nothing_is_logged(self):
        logger_name = 'expenses.ledger_read_service'
        with self.assertNoLogs(logger_name, level='INFO'):
            LedgerReadService.get_account_balances([self.bank, self.other])

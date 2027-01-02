"""The net worth on several past days at once is the net worth asked for one day at a time, to the paisa."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from expenses import account_closing
from expenses.analytics.networth import net_worth_points
from expenses.ledger_read_service import LedgerReadService
from expenses.models import (
    Account,
    CapitalEvent,
    Expense,
    FXRate,
    Income,
    Loan,
    LoanRepayment,
    LoanScheduleInstallment,
    LoanTopUp,
    Transfer,
    UserProfile,
)


class NetWorthOnDaysTests(TestCase):
    """The demo account has every kind of thing a net worth is made of: cards, deposits, funds, policies, property, a car,
    loans, goals and dollars."""

    @classmethod
    def setUpTestData(cls):
        call_command('setup_demo_user', stdout=StringIO())
        cls.user = User.objects.get(username='demo')
        cls.today = timezone.localdate()
        for back, rate in ((400, '80'), (100, '83.5'), (40, '85.25')):
            FXRate.objects.create(from_currency='USD', to_currency='INR', rate=Decimal(rate), as_of_date=cls.today - timedelta(days=back),
                                  source='test')
        rupees = Account.objects.filter(user=cls.user, account_type='SAVINGS_ACCOUNT', currency='₹').first()
        dollars = Account.objects.get(user=cls.user, currency='$')
        for back in (3, 45, 120):
            day = cls.today - timedelta(days=back)
            Expense.objects.create(user=cls.user, date=day, amount=Decimal('12.34'), currency='$', category='Travel', description='x', account=rupees)
            Income.objects.create(user=cls.user, date=day, amount=Decimal('1000'), currency='₹', source='x', account=dollars)
            Transfer.objects.create(user=cls.user, date=day, amount=Decimal('500'), from_account=rupees, to_account=dollars)
        loan = Loan.objects.filter(user=cls.user).first()
        LoanTopUp.objects.create(loan=loan, date=cls.today - timedelta(days=50), amount=Decimal('25000'), extra_months=6)
        paid = Loan.objects.filter(user=cls.user).last()
        for number, back in enumerate((95, 65, 35), 1):
            LoanScheduleInstallment.objects.create(loan=paid, installment_no=number, due_date=cls.today - timedelta(days=back), is_paid=True,
                                                   scheduled_principal=1000, scheduled_interest=100, scheduled_balance=90000 - number * 1000)
        CapitalEvent.objects.create(user=cls.user, date=cls.today - timedelta(days=50), amount=Decimal('5000'), currency='₹', note='x',
                                    subtype='loan_prepayment', linked_loan=paid, account=rupees)
        cls.days = [cls.today - timedelta(days=n) for n in (1, 2, 3, 4, 34, 36, 45, 50, 51, 66, 100, 121, 180, 400, 900)]

    def one_by_one(self, user):
        return {day: LedgerReadService.get_net_worth(user, as_of=day) for day in self.days}

    def test_every_day_is_the_same_as_asked_for_alone(self):
        self.assertGreater(LoanRepayment.objects.filter(loan__user=self.user).count(), 5)
        for user in User.objects.filter(is_active=True):                       # the family members too
            user = User.objects.get(pk=user.pk)
            alone, together = self.one_by_one(user), LedgerReadService.get_net_worth_on_days(user, self.days)
            self.assertEqual(together, alone)
        self.assertGreater(len({v[0] for v in self.one_by_one(self.user).values()}), 8)          # (the days do differ)

    def test_with_accounts_of_every_kind_closed_along_the_way(self):
        """Each is there until its day and gone after it, whether the days are asked for together or one at a time."""
        before = self.one_by_one(self.user)
        closed = {}
        for n, account in enumerate(Account.objects.filter(user=self.user, is_active=True).order_by('pk')):
            if n % 2 or account_closing.owes_on_card(account):
                continue
            day = self.today - timedelta(days=(2, 35, 60, 130, 300)[n // 2 % 5])
            closed[account.pk] = day
            account_closing.close(account, day, correct=True)
        self.assertGreater(len(closed), 5)
        user = User.objects.get(pk=self.user.pk)
        alone = self.one_by_one(user)
        self.assertEqual(LedgerReadService.get_net_worth_on_days(user, self.days), alone)
        for day in self.days:
            held, was = alone[day][1], before[day][1]
            self.assertEqual(set(held), {pk for pk in was if pk not in closed or closed[pk] > day}, day)
            self.assertEqual({pk: held[pk] for pk in held}, {pk: was[pk] for pk in held}, day)

    def test_someone_without_accounts(self):
        user = User.objects.create_user('empty', password='x')
        Account.objects.filter(user=user).delete()
        UserProfile.objects.filter(user=user).update(currency='₹')
        user = User.objects.get(pk=user.pk)
        Loan.objects.create(user=user, name='L', initial_principal=Decimal('5000'), duration_months=12,
                            start_date=self.today - timedelta(days=60), currency='₹')
        self.assertEqual(LedgerReadService.get_net_worth_on_days(user, self.days), self.one_by_one(user))

    def test_more_days_cost_no_more_queries(self):
        def queries(days):
            with CaptureQueriesContext(connection) as seen:
                LedgerReadService.get_net_worth_on_days(User.objects.get(pk=self.user.pk), days)
            return len(seen)
        queries(self.days)                                                      # (exchange rates in the cache)
        few, many = queries([self.days[0], self.days[-1]]), queries(self.days)
        self.assertLessEqual(many, few + 1)
        self.assertLess(many, 40)

    def test_today_is_not_a_past_day(self):
        with self.assertRaises(ValueError):
            LedgerReadService.get_net_worth_on_days(self.user, [self.today])
        self.assertEqual(LedgerReadService.get_net_worth_on_days(self.user, []), {})

    def test_the_chart_keeps_what_it_worked_out_and_adds_only_what_is_missing(self):
        cache.clear()
        days = [self.days[10], self.days[4], self.today]
        first = net_worth_points(self.user, days, self.today)
        self.assertEqual([p.total for p in first[:2]], [LedgerReadService.get_net_worth(self.user, as_of=d)[0] for d in days[:2]])
        self.assertEqual(first[2].total, LedgerReadService.get_net_worth(self.user)[0])
        with CaptureQueriesContext(connection) as seen:
            again = net_worth_points(self.user, days, self.today)
        self.assertEqual((again, len(seen)), (first, 0))

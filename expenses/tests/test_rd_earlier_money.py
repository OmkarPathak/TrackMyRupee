"""An RD never loses the money already in it, and a paisa of rounding is not cash left in a fund account."""
from datetime import timedelta
from decimal import Decimal as D

from dateutil.relativedelta import relativedelta
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from expenses.account_valuation import (
    DepositMovements,
    get_baseline,
    get_baseline_deposit,
    get_current,
    get_current_deposit,
    get_rd_plan,
    holdings_cash_summary,
)
from expenses.models import Account, Holding, Income, Transfer, UserProfile


class RdEarlierMoneyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('asha', 'asha@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)
        self.today = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('100000'), currency='₹')

    def rd(self, start, balance, name='RD'):
        return Account.objects.create(user=self.user, name=name, account_type='RD', balance=D(balance), currency='₹', deposit_rate=D('6'),
                                      deposit_compounding='ANNUAL', deposit_start_date=start, deposit_maturity_date=start + relativedelta(months=10),
                                      rd_installment_amount=D('2000'), rd_installment_day=start.day)

    def pay(self, rd, day):
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=rd, amount=D('2000'), date=day)
        rd.refresh_from_db()

    def test_a_balance_from_before_the_start_date_stays_after_an_installment(self):
        start = self.today + timedelta(days=25)
        rd = self.rd(start, '4000')
        self.assertEqual(get_current(rd), D('4000'))
        self.pay(rd, start)
        later = start + timedelta(days=1)
        self.assertGreaterEqual(get_current(rd, today=later), D('6000'))
        self.assertEqual(get_baseline(rd, today=later), D('6000'))
        plan = get_rd_plan(rd, today=later)
        self.assertEqual((plan['paid_total'], plan['planned_total']), (D('6000'), D('24000')))
        self.assertGreater(plan['maturity_value'], D('24000'))

    def test_a_balance_the_schedule_accounts_for_is_counted_once(self):
        rd = self.rd(self.today - relativedelta(months=1, days=5), '4000')
        self.assertEqual(get_baseline(rd), D('4000'))
        self.assertLess(get_current(rd), D('4100'))
        self.assertEqual(get_rd_plan(rd)['planned_total'], D('20000'))

    def test_interest_recorded_in_the_account_is_not_an_earlier_balance(self):
        rd = self.rd(self.today - relativedelta(months=1, days=5), '4000')
        before = get_current(rd)
        Income.objects.create(user=self.user, account=rd, amount=D('900'), currency='₹', date=self.today, source='Interest', source_type='Investment Returns')
        rd.refresh_from_db()
        self.assertEqual(get_current(rd), before)

    def test_a_balance_with_the_banks_interest_in_it_does_not_hide_the_interest(self):
        """A year of installments typed with the interest the bank shows: that interest is not counted as money put in
        (closing the RD books value less invested as its interest)."""
        start = self.today - relativedelta(months=8, days=2)
        plain, typed, more = self.rd(start, '18000', 'Plain'), self.rd(start, '18350', 'With interest'), self.rd(start, '30000', 'More')
        interest = get_current(plain) - get_baseline(plain)
        self.assertGreater(interest, D('300'))
        for rd in (typed, more):
            with self.subTest(rd.name):
                self.assertEqual(get_current(rd) - get_baseline(rd), interest)
                self.assertEqual(get_current(rd), max(rd.balance, get_current(plain)))
                self.assertEqual(get_rd_plan(rd)['interest_at_maturity'], get_rd_plan(plain)['interest_at_maturity'])
                self.assertEqual(get_rd_plan(rd)['paid_total'], get_baseline(rd))

    def test_a_past_day_is_worth_what_was_in_it_then(self):
        start = self.today - relativedelta(months=6, days=2)
        paid = self.rd(start, '0', 'Paid from the app')
        for i in range(7):
            self.pay(paid, start + relativedelta(months=i))
        typed = self.rd(start, '14000', 'Typed')
        day = self.today - relativedelta(months=3)
        self.assertEqual(get_baseline(paid, today=day), D('8000'))
        self.assertLess(get_current(paid, today=day), D('8200'))
        self.assertLess(get_current(typed, ledger_balance=D('14000'), today=day), D('8200'))       # (it grows month by month on the trend)

    def test_an_ordinary_rd_costs_no_more_queries(self):
        rd = self.rd(self.today - relativedelta(months=1, days=5), '4000')
        movements = DepositMovements.load([rd])
        movements.withdrawn(rd, self.today)                     # (looked up once for every deposit that is valued together)
        for value in (get_current_deposit, get_baseline_deposit, get_rd_plan):
            with self.subTest(value.__name__), self.assertNumQueries(1):
                value(rd, ledger_balance=D('4000'), movements=movements)


class FundRoundingTests(TestCase):
    def test_under_half_a_unit_is_not_left_over_cash(self):
        user = User.objects.create_user('ravi', 'ravi@example.com', 'pw')
        for balance, expected in (('1000.46', '0'), ('1000.50', '0.50')):
            with self.subTest(balance):
                fund = Account.objects.create(user=user, name=balance, account_type='MUTUAL_FUND', balance=D(balance), currency='₹')
                Holding.objects.create(account=fund, instrument_name='Fund', instrument_type='MUTUAL_FUND', units=D('10'), avg_cost=D('100'), currency='₹')
                self.assertEqual(holdings_cash_summary([fund])[fund.id]['uninvested'], D(expected))

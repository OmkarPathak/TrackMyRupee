"""The "where your invested money sits" insight counts everything the Investments page lists (market holdings, deposits and
schemes), not only the mutual funds."""
from datetime import timedelta
from decimal import Decimal

from expenses.insights.context import InsightContext
from expenses.insights import registry
from expenses.models import Account, Holding, Valuation

from .base import TODAY, InsightBase

D = Decimal
RULES = {r.id: r for r in registry.all_rules()}


class Base(InsightBase):
    def context(self):
        return InsightContext(self.user, today=TODAY, profile=self.profile)

    def fund(self, name='Winner Fund', value=340000, units=100):
        account = Account.objects.filter(user=self.user, account_type='MUTUAL_FUND').first() or Account.objects.create(
            user=self.user, name='Funds', account_type='MUTUAL_FUND', balance=D('0'), currency='₹')
        holding = Holding.objects.create(account=account, instrument_name=name, units=D(units), avg_cost=D('100'), instrument_type='MF', currency='₹')
        Valuation.objects.create(holding=holding, value=D(value), unit_nav=D(value) / D(units), as_of_date=TODAY)
        return holding

    def deposit(self, name, kind, balance, **extra):
        data = dict(user=self.user, name=name, account_type=kind, balance=D(balance), currency='₹', deposit_rate=D('7'),
                    deposit_start_date=TODAY - timedelta(days=100), deposit_maturity_date=TODAY + timedelta(days=265))
        if kind != 'RD':
            data['deposit_principal'] = D(balance)
        data.update(extra)
        return Account.objects.create(**data)

    def run_rule(self):
        rule = RULES['holdings.concentration']
        ctx = self.context()
        with ctx.declared(rule.needs):
            return rule.evaluate(ctx)


class LoaderTests(Base):
    def test_it_lists_the_holdings_and_the_deposits_and_schemes(self):
        self.fund('Winner Fund', 340000)
        self.deposit('Bank FD', 'FD', 340000)
        self.deposit('Monthly RD', 'RD', 100000)
        self.deposit('My PPF', 'PPF', 100000, deposit_principal=None)
        rows = {(r.kind, r.name) for r in self.context().investments}
        self.assertEqual(rows, {('MF', 'Winner Fund'), ('FD', 'Bank FD'), ('RD', 'Monthly RD'), ('PPF', 'My PPF')})

    def test_a_bank_account_and_insurance_are_not_investments(self):
        self.fund('Winner Fund', 100000)
        Account.objects.create(user=self.user, name='Savings', account_type='SAVINGS_ACCOUNT', balance=D('900000'), currency='₹')
        self.assertEqual({r.name for r in self.context().investments}, {'Winner Fund'})

    def test_a_closed_account_is_left_out(self):
        self.deposit('Old FD', 'FD', 100000, is_active=False)
        self.fund('Winner Fund', 100000)
        self.assertEqual({r.name for r in self.context().investments}, {'Winner Fund'})


class InventoryTests(Base):
    def test_a_person_with_only_deposits_has_investments(self):
        self.deposit('Bank FD', 'FD', 100000)
        inventory = self.context().inventory
        self.assertTrue(inventory['investments'])
        self.assertFalse(inventory['holdings'])

    def test_a_person_with_nothing_has_none(self):
        self.assertFalse(self.context().inventory['investments'])

    def test_a_person_with_funds_has_investments(self):
        self.fund()
        self.assertTrue(self.context().inventory['investments'])


class RuleTests(Base):
    def test_funds_and_deposits_together_are_not_all_mutual_funds(self):
        """The case that was wrong: a ₹34L fund beside ₹34L of deposits and schemes read "100% mutual funds"."""
        self.fund('Winner Fund', 340000)
        self.deposit('Bank FD', 'FD', 340000)
        self.deposit('Monthly RD', 'RD', 100000)
        self.deposit('My PPF', 'PPF', 100000, deposit_principal=None)
        self.fund('Stock-like', 120000)
        self.assertEqual(self.run_rule(), [])                 # funds 46%, FD 31%, nothing at 70% and no one holding at 40%

    def test_a_deposit_heavy_mix_is_described(self):
        self.fund('Winner Fund', 100000)
        self.deposit('Home FD', 'FD', 700000)
        self.deposit('My PPF', 'PPF', 100000, deposit_principal=None)
        [found] = self.run_rule()
        self.assertTrue(found.message.startswith('Fixed deposits are about'))        # (a deposit is worth its interest so far too, so no round share)
        self.assertIn('Home FD', found.message)

    def test_it_speaks_for_someone_with_only_deposits(self):
        self.deposit('FD one', 'FD', 500000)
        self.deposit('FD two', 'FD', 400000)
        self.deposit('RD', 'RD', 100000)
        [found] = self.run_rule()
        self.assertTrue(found.message.startswith('Fixed deposits are about 90% of your invested money'))

    def test_the_rule_waits_for_the_person_to_have_any_investment(self):
        self.assertEqual(RULES['holdings.concentration'].requires, frozenset({'investments'}))

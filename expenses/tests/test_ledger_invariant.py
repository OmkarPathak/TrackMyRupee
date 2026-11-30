"""The ledger and an account's stored balance must never come apart, whatever path changes the balance.

The accounts here are set up the way production sets them up (an opening entry on the ledger, the ledger read first),
then every operation that moves money is run, edited and deleted, and the gap is checked after each step. A new code
path that sets a balance directly, past the ledger, fails here instead of surfacing months later as a drift report.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from expenses.importing.commit import save_batch, save_income_batch
from expenses.ledger_alignment import drift, reconcilable_accounts
from expenses.ledger_service import LedgerPostingService
from expenses.models import (
    Account, CapitalEvent, Expense, GoalContribution, Income, Loan, LoanDisbursement, LoanRepayment, SavingsGoal,
    Transfer, UserProfile,
)

D = Decimal
DAY = date(2026, 9, 1)


class InvariantBase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('invariant', password='pw')
        profile, _ = UserProfile.objects.get_or_create(user=self.user)
        profile.tier = 'PRO'
        profile.currency = '₹'
        profile.save()
        self.user.refresh_from_db()
        self.client.force_login(self.user)
        self.bank = self.funded('HDFC Savings', 'SAVINGS_ACCOUNT')
        self.cash = self.funded('Cash', 'CASH_WALLET')

    def funded(self, name, kind, amount='100000'):
        """An account with an opening entry on the ledger and money in it from a real transaction."""
        account = Account.objects.create(user=self.user, name=name, account_type=kind, balance=D('0'), currency='₹')
        LedgerPostingService.post_opening_balance(account=account)
        Income.objects.create(user=self.user, account=account, date=DAY, amount=D(amount), base_amount=D(amount),
                              source='Seed', source_type='Salary', currency='₹')
        return account

    def assertInStep(self):
        gaps = {a.name: drift(a) for a in reconcilable_accounts().filter(user=self.user)}
        self.assertEqual({n: g for n, g in gaps.items() if g}, {}, 'stored balance and ledger have come apart')

    def expense(self, account=None, amount='250', **extra):
        return Expense.objects.create(user=self.user, account=account or self.bank, date=DAY, amount=D(amount),
                                      base_amount=D(amount), currency='₹', category='Food', **extra)


class StartingPointTests(InvariantBase):
    def test_the_set_up_itself_is_in_step(self):
        self.assertInStep()


class ExpenseAndIncomeTests(InvariantBase):
    def test_create_edit_amount_move_account_and_delete_an_expense(self):
        e = self.expense()
        self.assertInStep()
        e.amount = e.base_amount = D('900')
        e.save()
        self.assertInStep()
        e.account = self.cash
        e.save()
        self.assertInStep()
        e.delete()
        self.assertInStep()

    def test_create_edit_move_and_delete_an_income(self):
        i = Income.objects.create(user=self.user, account=self.bank, date=DAY, amount=D('4000'), base_amount=D('4000'),
                                  source='Bonus', source_type='Salary', currency='₹')
        self.assertInStep()
        i.amount = i.base_amount = D('5500')
        i.save()
        self.assertInStep()
        i.account = self.cash
        i.save()
        self.assertInStep()
        i.delete()
        self.assertInStep()


class TransferTests(InvariantBase):
    def test_create_edit_and_delete_a_transfer(self):
        t = Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.cash, amount=D('1500'), date=DAY)
        self.assertInStep()
        t.amount = D('2200')
        t.save()
        self.assertInStep()
        t.from_account, t.to_account = self.cash, self.bank
        t.save()
        self.assertInStep()
        t.delete()
        self.assertInStep()


class GoalAndCapitalTests(InvariantBase):
    def test_goal_contribution_create_edit_delete(self):
        goal = SavingsGoal.objects.create(user=self.user, name='Trip', target_amount=D('9999'), currency='₹')
        c = GoalContribution.objects.create(goal=goal, account=self.bank, amount=D('300'), date=DAY)
        self.assertInStep()
        c.amount = D('450')
        c.save()
        self.assertInStep()
        c.delete()
        self.assertInStep()

    def test_capital_event_create_edit_delete(self):
        c = CapitalEvent.objects.create(user=self.user, account=self.bank, date=DAY, amount=D('700'), note='Laptop',
                                        include_in_net_worth=True)
        self.assertInStep()
        c.amount = D('900')
        c.save()
        self.assertInStep()
        c.delete()
        self.assertInStep()


class LoanTests(InvariantBase):
    def setUp(self):
        super().setUp()
        self.loan = Loan.objects.create(user=self.user, name='Car Loan', loan_type='CAR', initial_principal=D('500000'),
                                        duration_months=60, start_date=DAY, currency='₹')

    def test_disbursement_create_and_delete(self):
        """A disbursement cannot be edited (the model says to delete and record again)."""
        d = LoanDisbursement.objects.create(loan=self.loan, account=self.bank, amount=D('500000'), date=DAY)
        self.assertInStep()
        d.delete()
        self.assertInStep()

    def test_repayment_create_edit_delete(self):
        r = LoanRepayment.objects.create(loan=self.loan, from_account=self.bank, date=DAY, amount=D('600'),
                                         principal_portion=D('500'), interest_portion=D('100'))
        self.assertInStep()
        r.amount, r.principal_portion = D('800'), D('700')
        r.save()
        self.assertInStep()
        r.delete()
        self.assertInStep()


class ImportTests(InvariantBase):
    def summary(self):
        return {'created_count': 0, 'total_amount': 0.0, 'duplicate_count': 0, 'errors': [], 'error_count': 0}

    def test_importing_expenses_keeps_the_ledger_in_step(self):
        items = [Expense(user=self.user, account=self.bank, date=DAY, amount=D(a), base_amount=D(a), currency='₹',
                         category='Food', description=f'row {a}') for a in ('120', '80.50')]
        save_batch(items, account=self.bank, account_rate=D('1.0'), summary=self.summary())
        self.assertInStep()

    def test_importing_income_keeps_the_ledger_in_step(self):
        items = [Income(user=self.user, account=self.bank, date=DAY, amount=D('3000'), base_amount=D('3000'), currency='₹',
                        source='Refund', source_type='Other')]
        save_income_batch(items, account=self.bank, account_rate=D('1.0'), summary=self.summary())
        self.assertInStep()


class ManualBalanceTests(InvariantBase):
    def test_typing_a_new_balance_on_the_account_keeps_the_ledger_in_step(self):
        self.client.post(reverse('account-edit', args=[self.bank.pk]), {
            'name': self.bank.name, 'account_type': 'SAVINGS_ACCOUNT', 'balance': '42000', 'currency': '₹',
        })
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, D('42000.00'))
        self.assertInStep()


class ReconciliationTests(InvariantBase):
    def test_adjusting_to_a_statement_keeps_the_ledger_in_step(self):
        from django.utils import timezone

        from expenses.reconciliation import record
        self.expense()
        record(self.bank, timezone.localdate(), D('77000'), action='adjust')
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, D('77000.00'))
        self.assertInStep()

    def test_adjusting_a_second_time_changes_nothing_more(self):
        from django.utils import timezone

        from expenses.reconciliation import record
        today = timezone.localdate()
        record(self.bank, today, D('90000'), action='adjust')
        record(self.bank, today, D('90000'), action='adjust')
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, D('90000.00'))
        self.assertInStep()

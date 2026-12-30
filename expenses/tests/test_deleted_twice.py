"""The same delete asked for twice (a double tap, a request sent twice) gives the money back once."""
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, CapitalEvent, Expense, GoalContribution, Income, Loan, LoanRepayment, SavingsGoal, Transfer


class DeletedTwiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('twice', password='x')
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('10000'))
        self.cash = Account.objects.create(user=self.user, name='Cash', account_type='CASH_WALLET', balance=D('0'))
        self.today = timezone.localdate()
        self.goal = SavingsGoal.objects.create(user=self.user, name='Trip', target_amount=D('9000'), currency='₹')
        self.loan = Loan.objects.create(user=self.user, name='Car', initial_principal=D('50000'), duration_months=12, start_date=self.today, currency='₹')

    def entries(self):
        mine = {'user': self.user, 'date': self.today, 'amount': D('100'), 'currency': '₹'}
        yield Expense.objects.create(account=self.bank, category='Food', description='Lunch', **mine)
        yield Income.objects.create(account=self.bank, source='Gift', **mine)
        yield Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.cash, amount=D('100'), date=self.today)
        yield GoalContribution.objects.create(goal=self.goal, account=self.bank, amount=D('100'), date=self.today)
        yield LoanRepayment.objects.create(loan=self.loan, from_account=self.bank, amount=D('100'), principal_portion=D('100'), interest_portion=D('0'), date=self.today)
        yield CapitalEvent.objects.create(account=self.bank, subtype='large_purchase', **mine)

    def balances(self):
        self.goal.refresh_from_db()
        return [Account.objects.get(pk=a.pk).balance for a in (self.bank, self.cash)] + [self.goal.current_amount]

    def check_all(self):
        before, entries = self.balances(), self.entries()
        for entry in entries:
            with self.subTest(type(entry).__name__):
                self.assertNotEqual(self.balances(), before)
                first, second = (type(entry).objects.get(pk=entry.pk) for _ in range(2))      # two requests, both have read it
                first.delete()
                second.delete()
                self.assertEqual(self.balances(), before)

    def test_the_money_comes_back_once(self):
        self.check_all()

    @override_settings(SOFT_DELETE_ENABLED=True)
    def test_the_money_comes_back_once_when_entries_are_kept_after_deletion(self):
        self.check_all()

    def test_the_delete_button_of_the_expense_list_sends_one_request(self):
        """It had a second one in an onclick of its own: both arrived together and the balance went up twice."""
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get(reverse('expense-list')), "getElementById('bulkDeleteForm').submit()")

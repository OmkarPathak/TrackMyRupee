"""The account page's net total for the filtered entries (income and money in, less money out), with and without entries
in another currency. The totals come from one query per kind of entry (was two)."""
import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from expenses.ledger_service import LedgerPostingService
from expenses.models import Account, Expense, Income


class AccountDetailTotalsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('adt', password='x')
        self.client.force_login(self.user)
        self.account = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT',
                                              balance=Decimal('1000.00'), currency='₹')
        LedgerPostingService.post_opening_balance(account=self.account)
        day = datetime.date.today()
        Income.objects.create(user=self.user, account=self.account, amount=Decimal('500.00'), currency='₹', date=day,
                              source='Pay', source_type='Salary')
        Expense.objects.create(user=self.user, account=self.account, amount=Decimal('100.00'), currency='₹', date=day,
                               description='Lunch', category='Food')

    def net_total(self):
        response = self.client.get(reverse('account-detail', kwargs={'pk': self.account.uuid}))
        self.assertEqual(response.status_code, 200)
        return response.context['filtered_net_total']

    def test_one_currency(self):
        self.assertEqual(self.net_total(), Decimal('400.00'))

    def test_an_expense_in_another_currency_is_converted_row_by_row(self):
        Expense.objects.create(user=self.user, account=self.account, amount=Decimal('2.00'), currency='$',
                               date=datetime.date.today(), description='Coffee abroad', category='Food')
        with mock.patch('expenses.views.accounts.get_exchange_rate', return_value=Decimal('80')):
            self.assertEqual(self.net_total(), Decimal('240.00'))      # 500 - 100 - 2 x 80

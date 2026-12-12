"""Past balances: the roll-back of what happened after the day (LedgerReadService._roll_back_balances).

A person with one currency should cost one grouped query per kind of entry; the second look for entries in another
currency only runs when there is one, and then it must still take them back out."""
import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase

from expenses.ledger_read_service import LedgerReadService
from expenses.ledger_service import LedgerPostingService
from expenses.models import Account, Expense


class RollBackBalancesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('rb', password='x')
        self.account = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT',
                                              balance=Decimal('1000.00'), currency='₹')
        LedgerPostingService.post_opening_balance(account=self.account)
        self.category = 'Food'
        self.as_of = datetime.date(2026, 1, 1)
        self.later = datetime.date(2026, 2, 1)

    def spend(self, amount, currency='₹'):
        return Expense.objects.create(user=self.user, account=self.account, amount=Decimal(amount), currency=currency,
                                      date=self.later, description='later', category=self.category)

    def roll(self, balance='900.00'):
        return LedgerReadService._roll_back_balances([self.account], {self.account.id: Decimal(balance)}, self.as_of)

    def test_an_entry_after_the_day_is_taken_back_out(self):
        self.spend('100.00')
        self.assertEqual(self.roll()[self.account.id], Decimal('1000.00'))

    def test_one_currency_costs_one_query_per_kind_of_entry_and_one_for_transfers_out(self):
        self.spend('100.00')
        with self.assertNumQueries(8):                 # 7 kinds of entry + money transferred out
            self.roll()

    def test_an_entry_in_another_currency_is_still_taken_back_out(self):
        """Taken out at what the ledger recorded for it when it was posted, not at today's rate."""
        expense = self.spend('2.00', currency='$')
        with mock.patch('expenses.ledger_read_service.get_exchange_rate', return_value=Decimal('1')):
            rolled = self.roll(balance='840.00')[self.account.id]
        recorded = (Decimal('2.00') * expense.exchange_rate).quantize(Decimal('0.01'))
        self.assertGreater(recorded, Decimal('2.00'))              # it really was converted
        self.assertEqual(rolled, Decimal('840.00') + recorded)

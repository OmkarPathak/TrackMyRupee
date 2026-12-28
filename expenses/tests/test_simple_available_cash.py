"""The Available cash card on the Simple dashboard, and the Kind column of the transfers export."""
import csv
import io
from decimal import Decimal as D

from django.core.cache import cache
from django.urls import reverse

from expenses import dashboard_simple
from expenses.models import Account, Transfer, UserProfile
from expenses.tests.test_simple_dashboard import Base, today


class CardTests(Base):
    def lay(self, on=True, **extra):
        UserProfile.objects.filter(user=self.user).update(simple_layout=dict({'blocks': [{'id': 'available_cash', 'on': on}]}, **extra))

    def account(self, name, kind, balance, **extra):
        return Account.objects.create(user=self.user, name=name, account_type=kind, balance=D(balance), currency='₹', **extra)

    def test_it_is_not_on_the_page_until_switched_on(self):
        self.assertNotIn('id="simple-cash"', self.page().content.decode())

    def test_it_is_on_the_page_when_switched_on(self):
        self.lay()
        self.assertIn('id="simple-cash"', self.page().content.decode())

    def test_it_is_not_worked_out_while_off(self):
        from unittest.mock import patch
        self.lay(on=False)
        with patch.object(dashboard_simple, 'cash_account_count') as fn:
            self.page()
        fn.assert_not_called()

    def test_the_slot_shows_what_can_be_spent_across_the_cash_and_bank_accounts(self):
        self.bank.balance = D('50000'); self.bank.save()
        self.account('Federal Bank', 'BANK', 7000)                       # an older type still counts
        self.account('Nifty Fund', 'MUTUAL_FUND', 90000)                 # an investment never does
        self.account('SBI Card', 'CREDIT_CARD', -4000)                   # nor does a card
        cache.clear()
        html = self.client.get(reverse('dashboard-simple-cash')).content.decode()
        self.assertIn('₹57,000', html)
        self.assertIn('in 2 cash and bank accounts', html)

    def test_an_account_set_aside_is_left_out(self):
        self.account('Emergency', 'SAVINGS_ACCOUNT', 20000, include_in_available_cash=False)
        cache.clear()
        html = self.client.get(reverse('dashboard-simple-cash')).content.decode()
        self.assertNotIn('20,000', html)
        self.assertIn('in 1 cash or bank account', html)

    def test_it_needs_a_sign_in(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('dashboard-simple-cash')).status_code, 302)

    def test_with_no_cash_account_the_card_counts_as_empty(self):
        Account.objects.filter(user=self.user).delete()
        self.lay(hide_empty=True)
        self.assertNotIn('id="simple-cash"', self.page().content.decode())
        self.lay(hide_empty=False)
        self.assertIn('id="simple-cash"', self.page().content.decode())


class ExportTests(Base):
    def test_each_transfer_says_what_kind_it_is(self):
        fund = Account.objects.create(user=self.user, name='Nifty Fund', account_type='MUTUAL_FUND', balance=D('0'), currency='₹')
        other = Account.objects.create(user=self.user, name='Other bank', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')
        self.bank.balance = D('50000'); self.bank.save()                       # enough to move money out of
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=fund, amount=D('5000'), converted_amount=D('5000'),
                                description='SIP', date=today())
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=other, amount=D('900'), converted_amount=D('900'),
                                description='Top up', date=today())
        response = self.client.post(reverse('export-data'), {'entities': ['transfers']})
        rows = list(csv.DictReader(io.StringIO(response.content.decode())))
        self.assertEqual({r['Description']: r['Kind'] for r in rows}, {'SIP': 'Investment', 'Top up': 'Account transfer'})

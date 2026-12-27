import json
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, FundNAVCache, Holding


def fund(name='HSBC Midcap Fund', units='100', price='600', code='151036'):
    return {'name': name, 'units': units, 'price': price, 'scheme_code': code}


@patch('expenses.nav_provider.NAVFetchService.fetch_scheme', return_value=(None, False))
class AccountFormFundsTests(TestCase):
    """A new mutual fund account can be added with its funds; its balance is what was paid for them."""

    def setUp(self):
        self.user = User.objects.create_user('funds', password='test-pass-123')
        self.client.force_login(self.user)

    def add(self, funds=(), uninvested='', kind='MUTUAL_FUND', **extra):
        data = {'name': 'My funds', 'account_type': kind, 'currency': '₹', 'balance': '0.00', 'funds_step': '1',
                'funds': json.dumps(list(funds)), 'uninvested': uninvested, **extra}
        return self.client.post(reverse('account-create'), data)

    def test_balance_is_what_was_paid_plus_money_not_invested(self, fetch):
        response = self.add([fund(), fund('Axis ELSS Fund', '50', '80', '120503')], uninvested='1,500')
        self.assertEqual(response.status_code, 302)
        account = Account.objects.get(user=self.user, name='My funds')
        self.assertEqual(account.balance, Decimal('65500.00'))
        self.assertEqual(
            sorted(Holding.objects.filter(account=account).values_list('instrument_name', 'units')),
            [('Axis ELSS Fund', Decimal('50')), ('HSBC Midcap Fund', Decimal('100'))])
        self.assertEqual(sorted(c.args[0] for c in fetch.call_args_list), ['120503', '151036'])

    def test_funds_are_optional(self, fetch):
        self.assertEqual(self.add(uninvested='2500').status_code, 302)
        account = Account.objects.get(user=self.user, name='My funds')
        self.assertEqual(account.balance, Decimal('2500.00'))
        self.assertFalse(account.holdings.exists())

    def test_an_incomplete_fund_creates_nothing_and_keeps_what_was_typed(self, fetch):
        response = self.add([fund(price='')])
        self.assertContains(response, 'Enter the fund name, units and average price for each fund.')
        self.assertContains(response, 'HSBC Midcap Fund')
        self.assertFalse(Account.objects.filter(user=self.user, name='My funds').exists())

    def test_bad_values_are_refused(self, fetch):
        for funds, uninvested in (([fund(units='-1')], ''), ([fund(code='../x')], ''), ([], '-5'), ([], 'abc')):
            self.assertEqual(self.add(funds, uninvested).status_code, 200, (funds, uninvested))
        self.assertFalse(Account.objects.filter(user=self.user, name='My funds').exists())

    def test_without_the_script_or_for_other_types_the_balance_is_used(self, fetch):
        self.add([fund()], balance='900', funds_step='')
        self.assertEqual(Account.objects.get(user=self.user, name='My funds').balance, Decimal('900.00'))
        self.add([fund()], kind='SAVINGS_ACCOUNT', balance='700', name='Bank')
        bank = Account.objects.get(user=self.user, name='Bank')
        self.assertEqual(bank.balance, Decimal('700.00'))
        self.assertFalse(bank.holdings.exists())

    def edit(self, account, funds=(), balance='64294.00'):
        return self.client.post(reverse('account-edit', args=[account.uuid]), {
            'name': account.name, 'account_type': 'MUTUAL_FUND', 'currency': '₹', 'balance': balance,
            'funds_step': '1', 'funds': json.dumps(list(funds))})

    def test_edit_lists_the_funds_and_what_was_paid(self, fetch):
        self.add([fund(price='614.96')], uninvested='2798')
        account = Account.objects.get(user=self.user, name='My funds')
        response = self.client.get(reverse('account-edit', args=[account.uuid]))
        self.assertContains(response, 'HSBC Midcap Fund')
        self.assertContains(response, 'Paid for these funds')
        self.assertContains(response, '100 units at ₹614.96')
        self.assertContains(response, reverse('holding-detail', args=[account.holdings.get().pk]))
        self.assertContains(response, 'data-paid="61496.00"')
        self.assertContains(response, 'id="useFundsPaid"')

    def test_adding_a_fund_on_edit_keeps_the_balance(self, fetch):
        self.add(uninvested='64294')
        account = Account.objects.get(user=self.user, name='My funds')
        self.assertEqual(self.edit(account, [fund()]).status_code, 302)
        account.refresh_from_db()
        self.assertEqual(account.balance, Decimal('64294.00'))
        self.assertEqual(account.holdings.get().units, Decimal('100'))
        self.assertEqual(self.edit(account, balance='60000').status_code, 302)     # saving again adds nothing
        account.refresh_from_db()
        self.assertEqual((account.balance, account.holdings.count()), (Decimal('60000.00'), 1))

    def test_an_incomplete_fund_on_edit_changes_nothing(self, fetch):
        self.add(uninvested='500')
        account = Account.objects.get(user=self.user, name='My funds')
        self.assertContains(self.edit(account, [fund(units='')], balance='900'), 'Enter the fund name')
        account.refresh_from_db()
        self.assertEqual((account.balance, account.holdings.count()), (Decimal('500.00'), 0))

    def test_nav_of_a_fund(self, fetch):
        FundNAVCache.objects.create(scheme_code='151036', latest_nav=Decimal('545.5'), nav_as_of_date=timezone.localdate())
        url = reverse('amfi-scheme-nav', args=[151036])
        self.assertEqual(Decimal(self.client.get(url).json()['nav']), Decimal('545.5'))
        fetch.assert_not_called()
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 401)

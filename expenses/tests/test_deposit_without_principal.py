"""A deposit saved without a principal shows the same value on Accounts, on its own page and in net worth (its interest is counted once)."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.ledger_read_service import LedgerReadService
from expenses.models import Account, Transfer, UserProfile


class DepositWithoutPrincipalTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('asha', 'asha@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True, has_seen_tutorial=True)
        self.client.force_login(self.user)
        self.today = timezone.localdate()

    def deposit(self, name, kind='FD', **more):
        return Account.objects.create(user=self.user, name=name, account_type=kind, balance=D('100000'), currency='₹', deposit_rate=D('7'),
                                      deposit_start_date=self.today - timedelta(days=360), **more)

    def check(self, *accounts):
        net, values = LedgerReadService.get_net_worth(self.user)
        listed = {a.id: a for a in self.client.get(reverse('account-list')).context['accounts']}
        for account in accounts:
            with self.subTest(account.name):
                self.assertGreater(values[account.id], D('100000'))
                self.assertEqual(listed[account.id].accrued_value, values[account.id])
                self.assertEqual(listed[account.id].effective_principal, account.deposit_principal if account.deposit_principal is not None else D('100000'))
                page = self.client.get(reverse('account-detail', args=[account.uuid])).context['account']
                self.assertEqual(page.accrued_value, values[account.id])
                self.assertEqual(listed[account.id].has_maturity_value, page.has_maturity_value)
                if page.has_maturity_value:
                    self.assertEqual(listed[account.id].maturity_value, page.maturity_value)
        return net

    def test_interest_is_counted_once(self):
        ends = self.today + timedelta(days=6)
        self.check(self.deposit('No principal', deposit_maturity_date=ends), self.deposit('With principal', deposit_principal=D('100000'), deposit_maturity_date=ends),
                   self.deposit('No end date'))

    def test_a_scheme_opened_with_nothing_in_it(self):
        scheme = self.deposit('PPF', 'PPF', deposit_principal=D('0'))
        bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS', balance=D('500000'), currency='₹')
        Transfer.objects.create(user=self.user, from_account=bank, to_account=scheme, amount=D('50000'), date=self.today - timedelta(days=300))
        scheme.refresh_from_db()
        self.check(scheme)

    def test_the_total_on_the_page_is_the_net_worth(self):
        net = self.check(self.deposit('No principal'))
        self.assertEqual(self.client.get(reverse('account-list')).context['total_balance'].quantize(D('1')), net.quantize(D('1')))

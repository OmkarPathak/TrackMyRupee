"""An NPS (or any scheme) saved with a principal and no rate is worth that principal, not nothing."""
import datetime
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.account_valuation import get_current_deposit
from expenses.ledger_read_service import LedgerReadService
from expenses.models import Account, Expense, Transfer, UserProfile


class DepositWithoutARateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('saver', password='x')
        self.user.profile.tier = 'PRO'
        self.user.profile.is_lifetime = True
        self.user.profile.save()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('200000'))
        self.today = timezone.localdate()

    def nps(self, principal='50000', balance='0'):
        return Account.objects.create(user=self.user, name='My NPS', account_type='NPS', balance=D(balance), deposit_principal=D(principal))

    def pay_in(self, account, amount, back=False):
        a, b = (account, self.bank) if back else (self.bank, account)
        Transfer.objects.create(user=self.user, from_account=a, to_account=b, amount=D(amount), converted_amount=D(amount), date=self.today)
        account.refresh_from_db()

    def test_the_principal_is_what_it_is_worth(self):
        self.assertEqual(get_current_deposit(self.nps()), D('50000'))

    def test_it_counts_in_net_worth_and_shows_on_the_accounts_pages(self):
        account = self.nps()
        self.assertEqual(LedgerReadService.get_net_worth(self.user)[0], D('250000'))
        self.client.force_login(self.user)
        for url in (reverse('account-list'), reverse('account-detail', kwargs={'pk': account.uuid})):
            self.assertContains(self.client.get(url), '50,000')

    def test_a_principal_typed_as_the_opening_balance_too_is_counted_once(self):
        self.assertEqual(get_current_deposit(self.nps('250000', balance='250000')), D('250000'))

    def test_a_principal_moved_in_from_the_bank_is_counted_once(self):
        account = self.nps()
        self.pay_in(account, '50000')
        self.assertEqual(get_current_deposit(account), D('50000'))

    def test_later_payments_add_to_it_and_money_taken_out_leaves_it(self):
        account = self.nps()
        self.pay_in(account, '5000')
        self.assertEqual(get_current_deposit(account), D('55000'))
        self.pay_in(account, '2000', back=True)
        Expense.objects.create(user=self.user, account=account, amount=D('100'), date=self.today, category='Bills', description='Fee', currency='₹')
        account.refresh_from_db()
        self.assertEqual(get_current_deposit(account), D('52900'))

    def test_a_day_before_the_account_was_added_has_none_of_it(self):
        self.assertEqual(get_current_deposit(self.nps(), today=self.today - datetime.timedelta(days=40)), D('0'))


class CompoundingLeftOpenTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('fd', password='x')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)
        self.client.force_login(self.user)

    def save(self, instance=None, **values):
        from expenses.forms import AccountForm
        form = AccountForm({'name': 'FD', 'account_type': 'FIXED_DEPOSIT', 'currency': '₹', 'balance': '0', 'deposit_principal': '100000',
                            'deposit_rate': '8', 'deposit_start_date': '2026-01-01', 'deposit_maturity_date': '2027-01-01', **values},
                           user=self.user, instance=instance)
        self.assertTrue(form.is_valid(), form.errors)
        return form.save()

    def test_a_new_deposit_is_quarterly_as_the_preview_says(self):
        self.assertEqual(self.save().deposit_compounding, 'QUARTERLY')
        self.assertEqual(self.save(name='FD 2', deposit_compounding='SIMPLE').deposit_compounding, 'SIMPLE')
        self.assertContains(self.client.get(reverse('account-create')), "blankCompounding: 'QUARTERLY'")

    def test_one_saved_before_keeps_its_worth_when_it_is_edited(self):
        old = self.save()
        Account.objects.filter(pk=old.pk).update(deposit_compounding='')
        old.refresh_from_db()
        self.assertFalse(self.save(instance=old).deposit_compounding)
        self.assertContains(self.client.get(reverse('account-edit', args=[old.uuid])), "blankCompounding: 'SIMPLE'")

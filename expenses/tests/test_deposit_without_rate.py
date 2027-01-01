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


class PrincipalInSeveralPaymentsTests(TestCase):
    nps = DepositWithoutARateTests.nps

    def setUp(self):
        DepositWithoutARateTests.setUp(self)
        self.bank = Account.objects.create(user=self.user, name='Big bank', account_type='SAVINGS_ACCOUNT', balance=D('2000000'))

    def pay_on(self, account, amount, days):
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=account, amount=D(amount), converted_amount=D(amount),
                                date=self.today + datetime.timedelta(days=days))
        account.refresh_from_db()

    def worth_after(self, account, days):
        return get_current_deposit(account, today=self.today + datetime.timedelta(days=days))

    def test_a_principal_that_arrived_as_two_transfers_is_counted_once(self):
        for number, (name, days) in enumerate((('same day', (0, 0)), ('days apart', (1, 5)), ('before it was added here', (-300, -200)))):
            with self.subTest(name):
                account = self.nps('100000')
                Account.objects.filter(pk=account.pk).update(name=f'NPS {number}')
                self.pay_on(account, '60000', days[0])
                self.pay_on(account, '40000', days[1])
                self.assertEqual(self.worth_after(account, 10), D('100000'))
                self.pay_on(account, '2000', 20)                # and what is paid in later adds to it
                self.assertEqual(self.worth_after(account, 30), D('102000'))

    def test_payments_that_come_to_a_little_more_than_the_principal_hold_it_too(self):
        for number, amounts in enumerate((('60000', '50000'), ('40000', '40000', '40000'), ('110000',))):
            for kind in ('NPS', 'PPF'):
                with self.subTest(kind, amounts=amounts):
                    account = self.nps('100000')
                    Account.objects.filter(pk=account.pk).update(name=f'{kind} {number}', account_type=kind)
                    for day, amount in enumerate(amounts):
                        self.pay_on(account, amount, day * 3)
                    total = sum(D(amount) for amount in amounts)
                    self.assertEqual(self.worth_after(account, 10), total)
                    self.pay_on(account, '5000', 60)
                    self.assertEqual(self.worth_after(account, 70), total + 5000)

    def test_a_payment_much_larger_than_the_principal_is_new_money(self):
        account = self.nps('20000')
        self.pay_on(account, '150000', 3)
        self.assertEqual(self.worth_after(account, 10), D('170000'))

    def test_what_a_schedule_pays_in_is_new_money(self):
        account = self.nps('8000')
        for day in (1, 15):
            self.pay_on(account, '5000', day)
        Transfer.objects.filter(to_account=account).update(description='NPS (Recurring)')
        self.assertEqual(self.worth_after(account, 20), D('18000'))

    def test_a_small_sum_every_month_never_swallows_the_principal(self):
        account = self.nps('30000')
        for month in range(8):
            self.pay_on(account, '5000', 30 * month + 1)
            self.assertEqual(self.worth_after(account, 30 * month + 1), D(30000 + 5000 * (month + 1)))

    def test_a_principal_typed_on_an_account_already_filled_is_refused(self):
        from expenses.forms import AccountForm
        account = Account.objects.create(user=self.user, name='Filled', account_type='NPS', balance=D('0'))
        for month in range(4):
            self.pay_on(account, '25000', 40 * month - 200)
        Account.objects.filter(pk=account.pk).update(created_at=timezone.now() - datetime.timedelta(days=300))
        form = AccountForm({'name': 'Filled', 'account_type': 'NPS', 'currency': '₹', 'balance': '100000', 'deposit_principal': '100000'},
                           user=self.user, instance=Account.objects.get(pk=account.pk))
        self.assertIn('deposit_principal', form.errors)


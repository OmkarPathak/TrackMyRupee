from datetime import date
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from expenses.forms import AccountForm
from expenses.models import Account, Expense, Income, RecurringTransaction, UserProfile


def posted(form):
    """What the edit page sends back when nothing is touched: each field's starting value."""
    data = {}
    for name, field in form.fields.items():
        value = form.get_initial_for_field(field, name)
        if value is None or value is False or name == 'is_pinned':       # the page has no pin checkbox
            continue
        data[name] = getattr(value, 'pk', value)
    return data


class AccountResaveTests(TestCase):
    """Saving an account's edit form without changing anything changes nothing."""

    def setUp(self):
        self.user = User.objects.create_user('resave', password='test-pass-123')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)
        self.user = User.objects.get(pk=self.user.pk)
        self.cash = Account.objects.create(user=self.user, name='Cash', account_type='CASH_WALLET',
                                           balance=Decimal('50000'), currency='₹')

    def edit(self, account, **changes):
        account = Account.objects.get(pk=account.pk)
        data = posted(AccountForm(instance=account, user=self.user))
        data.update(changes)
        form = AccountForm(data, instance=account, user=self.user)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()

    def policy(self):
        form = AccountForm({
            'name': 'Policy', 'account_type': 'LIFE_INSURANCE', 'currency': '₹', 'balance': '0',
            'create_new_asset': 'CREATE_NEW', 'asset_name': 'Policy', 'policy_type': 'SAVINGS',
            'policy_start_date': '2015-01-10', 'premium_amount': '5000', 'premium_frequency': 'ANNUAL',
            'premium_payment_account': self.cash.pk}, user=self.user)
        self.assertTrue(form.is_valid(), form.errors)
        account = form.save()
        return account, RecurringTransaction.objects.get(user=self.user, transaction_type='INSURANCE_PREMIUM')

    def schedule(self, rt):
        rt.refresh_from_db()
        return (rt.start_date, rt.last_processed_date, rt.next_due_date, rt.amount, rt.account_id, rt.is_active,
                rt.description)

    def own_schedule(self, rt, **values):
        """The schedule changed on its own page: another day, another amount."""
        RecurringTransaction.objects.filter(pk=rt.pk).update(**values)

    def test_a_schedule_changed_elsewhere_is_left_alone(self):
        account, rt = self.policy()
        year = timezone.localdate().year
        self.own_schedule(rt, start_date=date(2015, 1, 1), last_processed_date=date(year, 1, 1),
                          next_due_date=date(year + 1, 1, 1), amount=Decimal('5100'))
        before = self.schedule(rt)
        self.edit(account)
        self.assertEqual(self.schedule(rt), before)
        self.assertFalse(Expense.objects.filter(user=self.user).exists())

    def test_a_paused_schedule_stays_paused(self):
        account, rt = self.policy()
        self.own_schedule(rt, is_active=False)
        self.edit(account)
        self.assertFalse(self.schedule(rt)[5])

    def test_a_new_premium_amount_reaches_the_schedule(self):
        account, rt = self.policy()
        self.edit(account, premium_amount='6000')
        self.assertEqual(self.schedule(rt)[3], Decimal('6000'))

    def test_moving_the_start_date_does_not_post_a_paid_premium_again(self):
        account, rt = self.policy()
        self.edit(account, policy_start_date='2015-01-20')
        self.assertEqual(self.schedule(rt)[0], date(2015, 1, 20))
        self.assertGreater(self.schedule(rt)[2], timezone.localdate())
        self.assertFalse(Expense.objects.filter(user=self.user).exists())

    def test_a_pinned_account_stays_pinned(self):
        Account.objects.filter(pk=self.cash.pk).update(is_pinned=True)
        self.edit(self.cash)
        self.cash.refresh_from_db()
        self.assertTrue(self.cash.is_pinned)

    def test_maturity_income_is_not_switched_on_by_saving(self):
        deposit = Account.objects.create(
            user=self.user, name='FD', account_type='FD', balance=Decimal('1000'), currency='₹',
            deposit_principal=Decimal('1000'), deposit_rate=Decimal('7'), deposit_start_date=date(2024, 1, 1),
            deposit_compounding='ANNUAL')
        Income.objects.create(user=self.user, account=deposit, date=date(2025, 1, 1), amount=Decimal('70'),
                              source='Interest', source_type='Investment Returns')
        self.edit(deposit)
        deposit.refresh_from_db()
        self.assertFalse(deposit.record_maturity_income)

    def test_a_deposit_saved_without_terms_can_still_be_edited(self):
        deposit = Account.objects.create(user=self.user, name='Old PPF', account_type='PPF',
                                         balance=Decimal('1500'), currency='₹')
        self.edit(deposit, name='My PPF')
        deposit.refresh_from_db()
        self.assertEqual((deposit.name, deposit.balance, deposit.deposit_rate), ('My PPF', Decimal('1500'), None))
        data = posted(AccountForm(instance=deposit, user=self.user))
        half = AccountForm({**data, 'deposit_rate': '7'}, instance=deposit, user=self.user)
        self.assertIn('deposit_start_date', half.errors)

    def test_a_new_deposit_still_needs_terms(self):
        form = AccountForm({'name': 'PPF', 'account_type': 'PPF', 'currency': '₹', 'balance': '1',
                            'deposit_principal': '1'}, user=self.user)
        self.assertIn('deposit_rate', form.errors)

    def test_the_premium_report_lists_two_premiums_in_one_cycle_and_changes_nothing(self):
        account, rt = self.policy()
        for day in (date(2025, 10, 16), date(2025, 10, 27)):
            Expense.objects.create(user=self.user, account=self.cash, date=day, amount=Decimal('5000'),
                                   category='Insurance', description=f'premium {day}',
                                   linked_physical_asset=rt.physical_asset)
        before = list(Expense.objects.values_list('pk', 'updated_at'))
        out = StringIO()
        call_command('report_premium_posts', user='resave', stdout=out)
        self.assertIn('2025-10-27', out.getvalue())
        self.assertIn('second premium in the same period', out.getvalue())
        self.assertEqual(list(Expense.objects.values_list('pk', 'updated_at')), before)

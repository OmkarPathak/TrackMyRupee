"""Nothing new gets into an account the plan has locked, and no expense gets into a month that is full, whichever way it is tried."""
import csv
import io
import json
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses import plan_locks
from expenses.account_valuation import process_matured_deposit_incomes
from expenses.composer import ComposerError, save_expense
from expenses.forms import RecurringTransactionForm
from expenses.models import (
    Account, CapitalEvent, Category, Expense, Income, Loan, LoanDisbursement, LoanInterestRate, LoanRepayment, Notification,
    RecurringTransaction, Transfer,
)
from expenses.onboarding_v2 import handle_step2, handle_step3_confirm
from expenses.pre_emi import PreEmiService
from expenses.views.mixins import process_user_recurring_transactions
from finance_tracker.plans import get_limit

from .test_plan_rules import limit, move_to, person


class Base(TestCase):
    def setUp(self):
        self.user = person('locks')
        self.today = timezone.localdate()
        self.first, self.second, self.locked = [
            Account.objects.create(user=self.user, name=name, account_type='SAVINGS_ACCOUNT', balance=Decimal('100000'))
            for name in ('First bank', 'Second bank', 'Third bank')]
        Category.objects.get_or_create(user=self.user, name='Bills')
        self.client.force_login(self.user)

    def to(self, tier):
        self.user = move_to(type(self.user).objects.get(pk=self.user.pk), tier)

    def post_json(self, url, body):
        return self.client.post(url, json.dumps(body), content_type='application/json')

    def entries(self):
        return (Expense.objects.filter(user=self.user).count(), Income.objects.filter(user=self.user).count(),
                Transfer.objects.filter(user=self.user).count(), CapitalEvent.objects.filter(user=self.user).count(),
                LoanRepayment.objects.filter(loan__user=self.user).count())

    def balance(self, account=None):
        return Account.objects.get(pk=(account or self.locked).pk).balance


class LockedAccountTests(Base):
    """The first two accounts are open on Free; the third is locked."""

    def schedule(self, kind, **values):
        return RecurringTransaction.objects.create(**{
            'user': self.user, 'transaction_type': kind, 'amount': 500, 'description': kind, 'frequency': 'MONTHLY',
            'start_date': self.today, 'category': 'Bills' if kind == 'EXPENSE' else None, **values})

    def run_all(self):
        process_user_recurring_transactions(self.user, force=True)

    def refused(self, action):
        was, money = self.entries(), self.balance()
        action()
        self.assertEqual((self.entries(), self.balance()), (was, money))

    def test_no_schedule_of_any_kind_records_in_a_locked_account(self):
        loan = Loan.objects.create(user=self.user, name='Loan', initial_principal=100000, duration_months=24, loan_type='PERSONAL',
                                   start_date=self.today - timedelta(days=40))
        kinds = [('EXPENSE', {'account': self.locked}), ('INCOME', {'account': self.locked, 'source': 'Salary'}),
                 ('TRANSFER', {'from_account': self.locked, 'to_account': self.first}),
                 ('TRANSFER', {'from_account': self.first, 'to_account': self.locked}),
                 ('CAPITAL', {'account': self.locked, 'capital_subtype': 'other'}),
                 ('LOAN', {'account': self.locked, 'loan': loan})]
        for kind, values in kinds:
            with self.subTest(kind=kind, **{k: str(v) for k, v in values.items()}):
                self.to('PRO')
                RecurringTransaction.objects.filter(user=self.user).delete()
                rt = self.schedule(kind, **values)
                self.to('FREE')
                before = self.balance(self.first)
                self.refused(self.run_all)
                self.refused(lambda: self.client.get(reverse('home')))
                self.refused(lambda: self.client.post(reverse('recurring-run-now', args=[rt.uuid])))
                self.refused(lambda: self.client.post(reverse('recurring-run-now', args=[rt.uuid]), {'mode': 'early'}))
                self.refused(lambda: call_command('process_recurring_transactions', stdout=StringIO()))
                self.assertEqual(self.balance(self.first), before)
                rt.refresh_from_db()
                self.assertTrue(rt.is_active)
                self.assertIsNone(rt.last_processed_date)
                self.to('PRO')                                   # nothing was lost: it is recorded once the account is open again
                was = sum(self.entries())
                self.run_all()
                self.assertEqual(sum(self.entries()), was + 1)

    def test_other_schedules_go_on(self):
        self.schedule('EXPENSE', account=self.locked)
        self.schedule('EXPENSE', account=self.first, description='Rent')
        self.to('FREE')
        self.run_all()
        self.assertEqual(list(Expense.objects.filter(user=self.user).values_list('description', flat=True)), ['Rent (Recurring)'])

    def test_a_waiting_schedule_is_not_announced_and_the_list_says_why(self):
        rt = self.schedule('EXPENSE', account=self.locked, start_date=self.today + timedelta(days=1), description='Broadband')
        self.assertIn(rt, plan_locks.open_schedules(self.user))
        self.to('FREE')
        self.assertNotIn(rt, plan_locks.open_schedules(self.user))
        call_command('send_notifications', stdout=StringIO())
        self.assertFalse(Notification.objects.filter(user=self.user, related_transaction=rt).exists())
        page = self.client.get(reverse('recurring-list'))
        self.assertContains(page, 'Account locked')
        self.assertContains(page, 'Third bank is locked on your plan')
        self.to('PRO')
        self.assertNotContains(self.client.get(reverse('recurring-list')), 'Account locked')

    def test_a_schedule_cannot_be_saved_on_a_locked_account_but_can_be_moved_off_it(self):
        rt = self.schedule('EXPENSE', account=self.locked, start_date=self.today + timedelta(days=5))
        self.to('FREE')
        data = {'transaction_type': 'EXPENSE', 'amount': '600', 'currency': '₹', 'description': 'EXPENSE', 'frequency': 'MONTHLY',
                'category': 'Bills', 'payment_method': 'Cash', 'start_date': rt.start_date.isoformat(), 'is_active': 'on'}
        rt.refresh_from_db()
        form = RecurringTransactionForm({**data, 'account': self.locked.pk}, user=self.user, instance=rt)
        self.assertIn('Third bank is locked', str(form.errors['account']))
        self.assertIn('account', RecurringTransactionForm({**data, 'account': self.locked.pk}, user=self.user).errors)
        rt.refresh_from_db()
        form = RecurringTransactionForm({**data, 'account': self.first.pk}, user=self.user, instance=rt)
        self.assertTrue(form.is_valid(), form.errors)

    def test_no_sheet_or_form_takes_a_locked_account(self):
        self.to('FREE')
        day = self.today.isoformat()
        move = {'key': 'k1', 'date': day, 'amount': '50', 'description': 'x'}
        for body in ({**move, 'from': self.locked.pk, 'to': self.first.pk}, {**move, 'from': self.first.pk, 'to': self.locked.pk}):
            self.refused(lambda: self.assertGreaterEqual(self.post_json(reverse('money-sheet-save', args=['move']), body).status_code, 400))
        self.refused(lambda: self.assertGreaterEqual(self.post_json(reverse('money-sheet-save', args=['income']), {
            **move, 'account': self.locked.pk, 'source': 'Salary', 'currency': '₹'}).status_code, 400))
        self.refused(lambda: self.assertEqual(self.post_json(reverse('expense-composer-save'), {
            **move, 'account_id': self.locked.pk, 'category': 'Bills', 'currency': '₹', 'payment_method': 'UPI'}).status_code, 400))
        for name, data in (
                ('transfer-create', {'date': day, 'amount': '50', 'from_account': self.first.pk, 'to_account': self.locked.pk}),
                ('income-create', {'date': day, 'amount': '50', 'currency': '₹', 'account': self.locked.pk, 'source_type': 'Salary'}),
                ('capital-event-create', {'date': day, 'amount': '50', 'currency': '₹', 'account': self.locked.pk, 'subtype': 'other'})):
            with self.subTest(name):
                self.refused(lambda: self.client.post(reverse(name), data))

    def test_pre_emi_interest_waits_for_a_locked_account(self):
        start = self.today - timedelta(days=100)
        loan = Loan.objects.create(user=self.user, name='Home', loan_type='HOME', initial_principal=4000000, duration_months=240, start_date=start,
                                   pre_emi_enabled=True, emi_start_date=self.today + timedelta(days=300), pre_emi_day=5, pre_emi_account=self.locked)
        LoanInterestRate.objects.create(loan=loan, interest_rate=12, effective_date=start)
        LoanDisbursement.objects.create(loan=loan, account=self.first, amount=1000000, date=start)
        with limit('PLUS', accounts=2):
            self.to('PLUS')
            self.refused(lambda: PreEmiService.post_due_for_user(self.user))
        self.to('PRO')
        self.assertGreater(PreEmiService.post_due_for_user(self.user), 0)

    def test_a_matured_deposit_waits_too(self):
        deposit = Account.objects.create(
            user=self.user, name='FD', account_type='FD', balance=100000, record_maturity_income=True,
            deposit_start_date=self.today - timedelta(days=400), deposit_maturity_date=self.today - timedelta(days=1))
        self.to('FREE')
        with patch('expenses.account_valuation.get_current', return_value=Decimal('107000')), \
                patch('expenses.account_valuation.get_baseline', return_value=Decimal('100000')):
            process_matured_deposit_incomes(self.user)
            self.assertFalse(Income.objects.filter(account=deposit).exists())
            self.to('PRO')
            process_matured_deposit_incomes(self.user)
            self.assertTrue(Income.objects.filter(account=deposit).exists())

    def test_an_import_moves_nothing_into_a_locked_account(self):
        Account.objects.filter(pk=self.locked.pk).update(name='Kotak Mahindra Savings')
        out = io.StringIO()
        csv.writer(out).writerows([['Date', 'Description', 'Amount'], [self.today.isoformat(), 'Transfer to Kotak Mahindra Savings', 900],
                                   [self.today.isoformat(), 'Tea', 20]])

        def upload(account):
            return self.client.post(reverse('upload'), {'account': account.pk, 'currency': '₹', 'file': SimpleUploadedFile('s.csv', out.getvalue().encode())})
        self.to('FREE')
        self.refused(lambda: upload(self.locked))
        answer = upload(self.first)
        self.assertEqual(answer.context['results']['created_count'], 1)
        self.assertContains(answer, 'Kotak Mahindra Savings is locked on your plan')
        self.assertFalse(Transfer.objects.filter(user=self.user).exists())
        self.assertEqual(self.balance(), Decimal('100000'))

    def test_the_guided_setup_opened_again(self):
        self.to('FREE')
        self.refused(lambda: self.assertFalse(handle_step3_confirm(self.user, Decimal('50'), 'Tea', 'Bills', self.locked.pk)['success']))
        accounts = Account.objects.count()
        self.refused(lambda: self.assertFalse(handle_step2(self.user, 1, Decimal('5000'), 'OTHER', 'Third bank', Decimal('10'), True)['success']))
        self.refused(lambda: self.assertFalse(handle_step2(self.user, 1, Decimal('5000'), 'HDFC', '', Decimal('10'), True)['success']))
        self.assertEqual((Account.objects.count(), RecurringTransaction.objects.count()), (accounts, 0))


class FullMonthTests(Base):
    def setUp(self):
        super().setUp()
        self.to('FREE')
        self.other_month = self.today.replace(day=1) - timedelta(days=1)
        self.fill(self.today)

    def fill(self, day, spare=0):
        cap = get_limit('FREE', 'expenses_per_month')
        Expense.objects.bulk_create([Expense(user=self.user, date=day, amount=1, base_amount=1, description=f'{day} {i}', category='Bills',
                                             account=self.first) for i in range(cap - spare)])

    def add(self, key, day):
        return self.post_json(reverse('expense-composer-save'), {
            'key': key, 'date': day.isoformat(), 'amount': '50', 'description': key, 'category': 'Bills', 'currency': '₹',
            'account_id': self.first.pk, 'payment_method': 'UPI'})

    def edit(self, expense, day):
        return self.client.post(reverse('expense-edit', args=[expense.uuid]), {
            'date': day.isoformat(), 'amount': '50', 'currency': '₹', 'account': self.first.pk, 'description': expense.description,
            'category': 'Bills', 'payment_method': 'UPI'})

    def test_one_more_is_refused_in_the_month_that_is_full(self):
        self.assertEqual(self.add('today', self.today).status_code, 403)
        self.assertEqual(self.add('earlier', self.other_month).status_code, 200)          # that month still has room
        self.fill(self.other_month, spare=1)
        self.assertEqual(self.add('earlier again', self.other_month).status_code, 403)

    def test_an_expense_cannot_be_moved_into_a_full_month(self):
        self.assertEqual(self.add('earlier', self.other_month).status_code, 200)
        entry = Expense.objects.get(description='earlier')
        answer = self.edit(entry, self.today)
        self.assertEqual(answer.status_code, 200)
        self.assertIn('used up', str(answer.context['form'].errors['date']))
        entry.refresh_from_db()
        self.assertEqual(entry.date, self.other_month)
        self.assertEqual(self.edit(entry, self.other_month).status_code, 302)             # the rest of it can be corrected...
        within = Expense.objects.filter(user=self.user, date=self.today).first()
        self.assertEqual(self.edit(within, self.today).status_code, 302)                  # ...and so can the ones in the full month

    def test_a_deleted_expense_makes_room(self):
        Expense.objects.filter(user=self.user).first().delete()
        self.assertEqual(self.add('room', self.today).status_code, 200)
        self.assertEqual(self.add('no room', self.today).status_code, 403)

    def test_a_big_purchase_cannot_become_the_extra_expense(self):
        event = CapitalEvent.objects.create(user=self.user, date=self.today, amount=100, currency='₹', subtype='other', account=self.first, note='Sofa')
        self.client.post(reverse('capital-event-convert', args=[event.uuid]))
        self.assertFalse(Expense.objects.filter(description='Sofa').exists())
        self.assertTrue(CapitalEvent.objects.filter(pk=event.pk).exists())

    def test_the_guided_setup_and_the_assistant(self):
        self.assertFalse(handle_step3_confirm(self.user, Decimal('50'), 'Tea', 'Bills', self.first.pk)['success'])
        with self.assertRaises(ComposerError) as problem:            # (what add_expense of the assistant calls)
            save_expense(self.user, {'key': 'a', 'amount': 5, 'category': 'Bills', 'description': 'x', 'date': self.today.isoformat(),
                                     'account_id': self.first.pk, 'payment_method': 'UPI'})
        self.assertEqual(problem.exception.code, 'limit')

    def test_run_early_is_an_extra_expense_but_a_schedule_that_is_due_still_records(self):
        ahead = RecurringTransaction.objects.create(user=self.user, transaction_type='EXPENSE', amount=5, description='Ahead', category='Bills',
                                                    frequency='MONTHLY', start_date=self.today + timedelta(days=9), account=self.first)
        self.client.post(reverse('recurring-run-now', args=[ahead.uuid]), {'mode': 'early'})
        self.assertFalse(Expense.objects.filter(description__startswith='Ahead').exists())
        RecurringTransaction.objects.create(user=self.user, transaction_type='EXPENSE', amount=5, description='Rent', category='Bills',
                                            frequency='MONTHLY', start_date=self.today, account=self.first)
        process_user_recurring_transactions(self.user, force=True)
        self.assertTrue(Expense.objects.filter(description__startswith='Rent').exists())

    def test_upgrading_opens_the_month(self):
        self.to('PLUS')
        self.assertEqual(self.add('more', self.today).status_code, 200)

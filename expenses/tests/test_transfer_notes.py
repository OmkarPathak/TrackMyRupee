"""Money is not moved into or out of a loan's account; an FD that is full and more taken out than there was are said, not refused."""
import json
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.forms import RecurringTransactionForm, TransferForm
from expenses.models import Account, Holding, Loan, RecurringTransaction, Transfer, UserProfile
from expenses.transfer_notes import notes


class TransferNotesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('mover', password='x')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True, has_seen_tutorial=True, consent_granted=True)
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.bank = self.account('Bank', 'SAVINGS_ACCOUNT', balance=D('500000'))
        self.loan = Loan.objects.create(user=self.user, name='Car loan', initial_principal=D('100000'), duration_months=12, start_date=self.today)
        self.loan_account = self.account('Car', 'VEHICLE_LOAN', linked_loan=self.loan)

    def account(self, name, kind, **more):
        return Account.objects.create(**{'user': self.user, 'name': name, 'account_type': kind, 'balance': D('0'), **more})

    def fd(self, **more):
        return self.account('FD', 'FD', deposit_principal=D('100000'), deposit_rate=D('7'), deposit_compounding='QUARTERLY', deposit_start_date=self.today, **more)

    def move(self, source, to, amount):
        return Transfer.objects.create(user=self.user, from_account=Account.objects.get(pk=source.pk), to_account=Account.objects.get(pk=to.pk),
                                       amount=D(amount), date=self.today)

    def old_one(self):
        """A transfer into the loan from before it was refused."""
        entry = self.move(self.bank, self.account('Wallet', 'CASH_WALLET'), '500')
        Transfer.objects.filter(pk=entry.pk).update(to_account=self.loan_account)
        return Transfer.objects.get(pk=entry.pk)

    # ── loans ──────────────────────────────────────────────────────────────

    def test_money_is_not_moved_into_a_loan(self):
        with self.assertRaises(ValidationError):
            self.move(self.bank, self.loan_account, '5000')
        data = {'date': self.today.isoformat(), 'amount': '5000', 'from_account': self.bank.pk, 'to_account': self.loan_account.pk}
        page = self.client.post(reverse('transfer-create'), data)
        self.assertContains(page, 'would not lower what you owe')
        self.assertContains(page, f'href="{reverse("loan-detail", args=[self.loan.uuid])}"')
        sheet = self.client.post(reverse('money-sheet-data', args=['move']) + 'save/', json.dumps(
            {'key': 'a', 'amount': '5000', 'date': self.today.isoformat(), 'from': self.bank.pk, 'to': self.loan_account.pk}), content_type='application/json')
        self.assertEqual(sheet.status_code, 400)
        self.assertIn('would not lower', sheet.json()['field_errors']['to'])
        self.assertEqual(sheet.json()['help']['url'], reverse('loan-detail', args=[self.loan.uuid]))
        self.assertFalse(Transfer.objects.exists())
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, D('500000'))

    def test_nor_out_of_it(self):
        with self.assertRaises(ValidationError) as refused:
            self.move(self.loan_account, self.bank, '5000')
        self.assertEqual(list(refused.exception.message_dict), ['from_account'])
        data = {'date': self.today.isoformat(), 'amount': '5000', 'from_account': self.loan_account.pk, 'to_account': self.bank.pk}
        page = self.client.post(reverse('transfer-create'), data)
        self.assertContains(page, 'would not raise what you owe')
        self.assertContains(page, 'data-open-loan', count=1)
        sheet = self.client.post(reverse('money-sheet-data', args=['move']) + 'save/', json.dumps(
            {'key': 'a', 'amount': '5000', 'date': self.today.isoformat(), 'from': self.loan_account.pk, 'to': self.bank.pk}), content_type='application/json')
        self.assertIn('would not raise', sheet.json()['field_errors']['from'])
        self.assertEqual(sheet.json()['help']['url'], reverse('loan-detail', args=[self.loan.uuid]))
        schedule = {'transaction_type': 'TRANSFER', 'amount': '50', 'currency': '₹', 'frequency': 'MONTHLY', 'description': 'X', 'is_active': 'on',
                    'start_date': self.today.isoformat(), 'from_account': self.loan_account.pk, 'to_account': self.bank.pk}
        self.assertIn('from_account', RecurringTransactionForm(schedule, user=self.user).errors)
        self.assertFalse(Transfer.objects.exists())

    def test_an_old_one_out_of_it_stays_editable_but_not_turned_round(self):
        entry = self.move(self.account('Wallet', 'CASH_WALLET', balance=D('900')), self.bank, '500')
        Transfer.objects.filter(pk=entry.pk).update(from_account=self.loan_account)
        entry = Transfer.objects.get(pk=entry.pk)
        entry.amount = D('400')
        entry.save()
        entry.from_account, entry.to_account = entry.to_account, entry.from_account
        with self.assertRaises(ValidationError):
            entry.save()

    def test_a_statement_row_that_would_do_it_is_not_imported(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        Account.objects.filter(pk=self.loan_account.pk).update(name='Kotak Mahindra Car Loan')
        rows = f'Date,Description,Debit,Credit\n{self.today},Transfer to Kotak Mahindra Car Loan,900,\n{self.today},Transfer from Kotak Mahindra Car Loan,,700\n{self.today},Tea,20,\n'
        for account in (self.bank, self.loan_account):
            self.client.post(reverse('upload'), {'account': account.pk, 'currency': '₹', 'file': SimpleUploadedFile('s.csv', rows.encode())})
            self.assertFalse(Transfer.objects.exists())

    def test_a_form_with_another_mistake_does_not_point_at_a_loan(self):
        for to in ('', 'x', self.bank.pk):
            with self.subTest(to):
                form = TransferForm({'date': self.today.isoformat(), 'amount': '5', 'from_account': self.bank.pk, 'to_account': to}, user=self.user)
                form.instance.user = self.user
                self.assertFalse(form.is_valid())
                self.assertIsNone(form.loan_refused_to)
                self.assertIsNone(form.loan_refused_from)

    def test_an_old_one_can_still_be_edited_and_deleted(self):
        entry = self.old_one()
        entry.description = 'EMI'
        entry.save()
        entry.delete()
        self.assertFalse(Transfer.objects.exists())

    def test_a_loan_account_without_a_loan_keeps_its_own_balance(self):
        self.move(self.bank, self.account('By hand', 'PERSONAL_LOAN', balance=D('-9000')), '4000')
        self.assertEqual(Account.objects.get(name='By hand').balance, D('-5000'))

    def test_a_new_schedule_into_a_loan_is_refused_and_an_old_one_goes_on(self):
        from expenses.views.mixins import process_user_recurring_transactions
        data = {'transaction_type': 'TRANSFER', 'amount': '50', 'currency': '₹', 'frequency': 'MONTHLY', 'description': 'EMI', 'is_active': 'on',
                'start_date': self.today.isoformat(), 'from_account': self.bank.pk, 'to_account': self.loan_account.pk}
        self.assertIn('to_account', RecurringTransactionForm(data, user=self.user).errors)
        old = RecurringTransaction.objects.create(user=self.user, transaction_type='TRANSFER', amount=D('50'), frequency='MONTHLY', description='EMI',
                                                  account=self.bank, from_account=self.bank, to_account=self.loan_account, start_date=self.today, currency='₹')
        self.assertNotIn('to_account', RecurringTransactionForm(data, user=self.user, instance=old).errors)
        process_user_recurring_transactions(self.user)
        self.assertEqual(Transfer.objects.filter(recurring_schedule=old).count(), 1)

    # ── an FD that is full ─────────────────────────────────────────────────

    def test_an_fd_says_it_takes_no_more_only_once_its_principal_is_in(self):
        fd = self.fd()
        self.assertEqual(notes(self.move(self.bank, fd, '60000')), [])
        self.assertEqual(notes(self.move(self.bank, fd, '40000')), [])
        self.assertIn('already has its full ₹1,00,000', notes(self.move(self.bank, fd, '5000'))[0])
        other = self.account('PPF', 'PPF', deposit_principal=D('10'), deposit_rate=D('7'), deposit_start_date=self.today)
        self.assertEqual(notes(self.move(self.bank, other, '5000')), [])            # (a scheme does take more)

    # ── more than there was ────────────────────────────────────────────────

    def test_more_taken_out_than_there_was_is_said(self):
        demat = self.account('Demat', 'DEMAT', balance=D('1000'))
        Holding.objects.create(account=demat, instrument_name='Fund', instrument_type='MUTUAL_FUND', units=D('8'), avg_cost=D('100'), currency='₹')
        cases = ((self.fd(), '100000', '30000'), (demat, '1000', '500'),
                 (self.account('RD', 'RD', deposit_rate=D('7'), rd_installment_amount=D('1000'), rd_installment_day=self.today.day if self.today.day < 29 else 28,
                               deposit_start_date=self.today - timedelta(days=100), balance=D('0')), None, '100'))
        for account, held, part in cases:
            with self.subTest(account.name):
                self.assertEqual(notes(self.move(account, self.bank, part)), [])
                said = notes(self.move(account, self.bank, '200000'))
                self.assertEqual(len(said), 1)
                self.assertIn(f'{account.name} held ₹', said[0])
        closed = self.account('Old FD', 'FD', deposit_principal=D('1000'), deposit_rate=D('0'), deposit_start_date=self.today - timedelta(days=9),
                              deposit_closed_date=self.today)
        self.assertEqual(notes(self.move(closed, self.bank, '1000')), [])

    def test_both_ways_to_move_money_say_it(self):
        fd = self.fd()
        data = {'date': self.today.isoformat(), 'amount': '150000', 'from_account': fd.pk, 'to_account': self.bank.pk}
        page = self.client.post(reverse('transfer-create'), data)
        self.assertIn('FD held ₹1,00,000 here', ' '.join(str(m) for m in get_messages(page.wsgi_request)))
        sheet = self.client.post(reverse('money-sheet-data', args=['move']) + 'save/', json.dumps(
            {'key': 'b', 'amount': '100', 'date': self.today.isoformat(), 'from': fd.pk, 'to': self.bank.pk}), content_type='application/json')
        self.assertTrue(sheet.json()['success'])
        self.assertIn('FD held ₹0', ' '.join(str(m) for m in get_messages(sheet.wsgi_request)))

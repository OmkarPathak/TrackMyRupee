"""Postings left behind by a deleted transaction are found, listed, and cancelled only when asked, once."""
from datetime import date
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import TestCase

from expenses.ledger_alignment import drift, ledger_balance
from expenses.ledger_orphans import find_orphans, reverse_orphan
from expenses.ledger_service import LedgerPostingService
from expenses.models import Account, Expense, Income, JournalEntry, Loan, LoanRepayment, UserProfile

D = Decimal
DAY = date(2026, 9, 1)


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('orphans', password='pw')
        UserProfile.objects.filter(user=self.user).update(currency='₹')
        self.user = User.objects.get(pk=self.user.pk)
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')
        LedgerPostingService.post_opening_balance(account=self.bank)
        Income.objects.create(user=self.user, account=self.bank, date=DAY, amount=D('10000'), base_amount=D('10000'),
                              source='Seed', source_type='Salary', currency='₹')
        self.loan = Loan.objects.create(user=self.user, name='Car', loan_type='CAR', initial_principal=D('50000'),
                                        duration_months=12, start_date=DAY, currency='₹')

    def orphaned_repayment(self):
        """A repayment removed past the model: the money is given back to the account, the ledger posting stays."""
        r = LoanRepayment.objects.create(loan=self.loan, from_account=self.bank, date=DAY, amount=D('600'),
                                         principal_portion=D('500'), interest_portion=D('100'))
        LoanRepayment.objects.filter(pk=r.pk).delete()
        Account.objects.filter(pk=self.bank.pk).update(balance=D('10000.00'))
        return r.pk

    def run_command(self, *args):
        out = StringIO()
        call_command('reverse_orphaned_ledger_postings', *args, stdout=out)
        return out.getvalue()


class FindTests(Base):
    def test_a_normal_delete_leaves_no_orphan(self):
        r = LoanRepayment.objects.create(loan=self.loan, from_account=self.bank, date=DAY, amount=D('600'),
                                         principal_portion=D('500'), interest_portion=D('100'))
        r.delete()
        self.assertEqual(find_orphans(), [])

    def test_a_delete_past_the_model_is_an_orphan_holding_the_repayment(self):
        pk = self.orphaned_repayment()
        (orphan,) = find_orphans()
        self.assertEqual((orphan.source_type, orphan.source_id, orphan.user_id, orphan.size), ('LOAN_REPAYMENT', pk, self.user.pk, D('600.00')))
        self.assertEqual(orphan.account_ids, [self.bank.pk])

    def test_a_live_transaction_is_not_an_orphan(self):
        Expense.objects.create(user=self.user, account=self.bank, date=DAY, amount=D('50'), base_amount=D('50'), currency='₹', category='Food')
        self.assertEqual(find_orphans(), [])

    def test_the_user_filter_limits_the_search(self):
        self.orphaned_repayment()
        self.assertEqual(find_orphans(user_id=self.user.pk + 99), [])


class ReverseTests(Base):
    def test_reversing_cancels_what_was_left_and_closes_the_gap(self):
        self.orphaned_repayment()
        self.bank.refresh_from_db()
        self.assertEqual(drift(self.bank), D('600.00'))          # stored 10,000; the ledger still has the 600 paid out
        (orphan,) = find_orphans()
        self.assertTrue(reverse_orphan(orphan))
        self.assertEqual(find_orphans(), [])
        self.assertEqual(drift(self.bank), D('0.00'))
        self.assertEqual(ledger_balance(self.bank), D('10000.00'))

    def test_reversing_twice_posts_once(self):
        self.orphaned_repayment()
        (orphan,) = find_orphans()
        self.assertTrue(reverse_orphan(orphan))
        self.assertFalse(reverse_orphan(orphan))
        self.assertEqual(JournalEntry.objects.filter(metadata__kind='ORPHAN_REVERSAL').count(), 1)

    def test_a_source_that_came_back_is_left_alone(self):
        pk = self.orphaned_repayment()
        (orphan,) = find_orphans()
        LoanRepayment.objects.bulk_create([LoanRepayment(
            pk=pk, loan=self.loan, from_account=self.bank, date=DAY, amount=D('600'),
            principal_portion=D('500'), interest_portion=D('100'))])
        self.assertFalse(reverse_orphan(orphan))


class CommandTests(Base):
    def test_a_dry_run_lists_and_changes_nothing(self):
        self.orphaned_repayment()
        before = JournalEntry.objects.count()
        out = self.run_command()
        self.assertIn('1 orphaned posting(s).', out)
        self.assertIn('LOAN_REPAYMENT', out)
        self.assertIn('orphans', out)
        self.assertIn('Dry run', out)
        self.assertEqual(JournalEntry.objects.count(), before)

    def test_applying_needs_a_selector(self):
        self.orphaned_repayment()
        with self.assertRaises(CommandError):
            self.run_command('--apply')

    def test_applying_with_a_user_posts_the_cancelling_entry(self):
        self.orphaned_repayment()
        out = self.run_command('--apply', '--user-id', str(self.user.pk))
        self.assertIn('Posted 1 cancelling entry.', out)
        self.assertEqual(find_orphans(), [])

    def test_the_find_command_still_reports(self):
        self.orphaned_repayment()
        out = StringIO()
        call_command('find_orphaned_ledger_postings', stdout=out)
        self.assertIn('Found 1 orphaned ledger postings.', out.getvalue())

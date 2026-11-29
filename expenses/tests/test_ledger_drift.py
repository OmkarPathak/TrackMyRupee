"""The ledger and an account's stored balance must say the same: the first-time setup no longer leaves them apart, and a
repair command closes the gaps that exist, only when asked, one adjustment per account, safely repeatable."""
import json
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse

from expenses.ledger_alignment import align_ledger_to_balance, drift, ledger_balance, set_stored_balance_to_ledger
from expenses.models import Account, Income, JournalEntry, Loan, OnboardingState, UserProfile

D = Decimal


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('driftuser', 'd@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(currency='₹')
        self.user = User.objects.get(pk=self.user.pk)

    def account(self, name='Savings', kind='SAVINGS_ACCOUNT', **extra):
        return Account.objects.create(user=self.user, name=name, account_type=kind, balance=D('0'), currency='₹', **extra)

    def set_stored(self, account, amount):
        """What the first-time setup did: set the stored balance directly, past the ledger."""
        Account.objects.filter(pk=account.pk).update(balance=D(amount))
        account.refresh_from_db()

    def adjustments(self, account):
        return JournalEntry.objects.filter(source_type='ADJUSTMENT', source_id=account.pk)


class AlignmentTests(Base):
    def test_an_account_set_past_the_ledger_drifts_by_what_was_set(self):
        account = self.account()
        self.set_stored(account, '35000')
        self.assertEqual((ledger_balance(account), drift(account)), (D('0.00'), D('35000.00')))

    def test_aligning_posts_one_adjustment_that_closes_the_gap(self):
        account = self.account()
        self.set_stored(account, '35000')
        self.assertEqual(align_ledger_to_balance(account, kind='TEST'), D('35000.00'))
        self.assertEqual((ledger_balance(account), drift(account)), (D('35000.00'), D('0.00')))
        entry = self.adjustments(account).get()
        self.assertEqual((entry.metadata['kind'], entry.metadata['stored_balance'], entry.metadata['ledger_balance_before']),
                         ('TEST', '35000.00', '0.00'))

    def test_a_negative_gap_is_closed_too_such_as_a_card_with_something_owed(self):
        card = self.account('Visa', 'CREDIT_CARD')
        self.set_stored(card, '-141000')
        self.assertEqual(align_ledger_to_balance(card, kind='TEST'), D('-141000.00'))
        self.assertEqual((ledger_balance(card), drift(card)), (D('-141000.00'), D('0.00')))

    def test_nothing_is_posted_when_they_already_agree(self):
        account = self.account()
        self.assertEqual(align_ledger_to_balance(account, kind='TEST'), D('0.00'))
        self.assertFalse(self.adjustments(account).exists())

    def test_asking_twice_posts_nothing_the_second_time(self):
        account = self.account()
        self.set_stored(account, '500')
        align_ledger_to_balance(account, kind='TEST')
        self.assertEqual(align_ledger_to_balance(account, kind='TEST'), D('0.00'))
        self.assertEqual(self.adjustments(account).count(), 1)

    def test_a_gap_on_top_of_real_transactions_is_the_difference_only(self):
        account = self.account()
        Income.objects.create(user=self.user, account=account, date='2026-01-05', amount=D('50000'), base_amount=D('50000'),
                              source='Salary', source_type='Salary', currency='₹')
        account.refresh_from_db()
        self.assertEqual(drift(account), D('0.00'))                       # the transaction keeps both in step
        self.set_stored(account, '35000')                                  # typed over it: 15,000 less than the ledger holds
        self.assertEqual(drift(account), D('-15000.00'))
        self.assertEqual(align_ledger_to_balance(account, kind='TEST'), D('-15000.00'))
        self.assertEqual(ledger_balance(account), D('35000.00'))

    def test_nothing_is_written_when_the_ledger_is_not_being_written(self):
        from django.test import override_settings
        account = self.account()
        self.set_stored(account, '700')
        with override_settings(LEDGER_WRITE_ENABLED=False):
            self.assertEqual(align_ledger_to_balance(account, kind='TEST'), D('0.00'))
        self.assertFalse(self.adjustments(account).exists())


class StoredToLedgerTests(Base):
    def test_the_stored_balance_is_brought_to_the_ledgers(self):
        account = self.account()
        Income.objects.create(user=self.user, account=account, date='2026-01-05', amount=D('50000'), base_amount=D('50000'),
                              source='Salary', source_type='Salary', currency='₹')
        self.set_stored(account, '-20')
        self.assertEqual(drift(account), D('-50020.00'))
        self.assertEqual(set_stored_balance_to_ledger(account), D('50020.00'))
        account.refresh_from_db()
        self.assertEqual((account.balance, ledger_balance(account), drift(account)), (D('50000.00'), D('50000.00'), D('0.00')))

    def test_nothing_is_posted_to_the_ledger(self):
        account = self.account()
        self.set_stored(account, '700')
        entries = JournalEntry.objects.count()
        set_stored_balance_to_ledger(account)
        self.assertEqual(JournalEntry.objects.count(), entries)

    def test_it_changes_nothing_when_they_already_agree(self):
        self.assertEqual(set_stored_balance_to_ledger(self.account()), D('0.00'))

    def test_it_is_not_done_when_the_ledger_is_not_being_written(self):
        from django.test import override_settings
        account = self.account()
        self.set_stored(account, '700')
        with override_settings(LEDGER_WRITE_ENABLED=False):
            self.assertIsNone(set_stored_balance_to_ledger(account))
        account.refresh_from_db()
        self.assertEqual(account.balance, D('700.00'))

    def test_a_stale_balance_in_memory_does_not_hide_the_difference(self):
        account = self.account()
        stale = Account.objects.get(pk=account.pk)                  # reads 0
        Income.objects.create(user=self.user, account=account, date='2026-01-05', amount=D('900'), base_amount=D('900'),
                              source='Salary', source_type='Salary', currency='₹')
        Account.objects.filter(pk=account.pk).update(balance=D('0'))      # stored back to zero, ledger holds 900
        self.assertEqual(set_stored_balance_to_ledger(stale), D('900.00'))


class OnboardingTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def step2(self, **fields):
        payload = {'action': 'step2', 'payday': 25, 'bank_choice': 'SBI', 'auto_log_salary': False, **fields}
        response = self.client.post(reverse('onboarding'), json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 200)
        return OnboardingState.objects.get(user=self.user).account

    def test_the_balance_the_person_typed_is_in_the_ledger_too(self):
        account = self.step2(salary_amount='50,000', balance_now='35,000')
        self.assertEqual(account.balance, D('35000.00'))
        self.assertEqual((ledger_balance(account), drift(account)), (D('35000.00'), D('0.00')))

    def test_a_balance_with_no_salary_is_in_the_ledger(self):
        account = self.step2(balance_now='35,000')
        self.assertEqual((account.balance, ledger_balance(account)), (D('35000.00'), D('35000.00')))

    def test_a_salary_with_no_balance_typed_is_not_wiped_by_a_balance_nobody_typed(self):
        account = self.step2(salary_amount='50,000')
        self.assertEqual((account.balance, ledger_balance(account), drift(account)), (D('50000.00'), D('50000.00'), D('0.00')))

    def test_no_salary_and_no_balance_leaves_an_empty_account(self):
        account = self.step2()
        self.assertEqual((account.balance, ledger_balance(account), drift(account)), (D('0.00'), D('0.00'), D('0.00')))

    def test_resubmitting_with_no_balance_and_a_new_salary_holds_the_new_salary(self):
        self.step2(salary_amount='50,000')
        account = self.step2(salary_amount='60,000')
        self.assertEqual((account.balance, ledger_balance(account), drift(account)), (D('60000.00'), D('60000.00'), D('0.00')))

    def test_resubmitting_after_a_typed_balance_with_none_keeps_the_two_in_step(self):
        self.step2(salary_amount='50,000', balance_now='35,000')
        account = self.step2(salary_amount='50,000')
        self.assertEqual(drift(account), D('0.00'))

    def test_going_back_and_resubmitting_still_agrees(self):
        self.step2(salary_amount='50,000', balance_now='35,000')
        account = self.step2(salary_amount='60,000', balance_now='41,000')
        self.assertEqual((account.balance, ledger_balance(account), drift(account)), (D('41000.00'), D('41000.00'), D('0.00')))


class RepairCommandTests(Base):
    def setUp(self):
        super().setUp()
        self.drifting = self.account('Drifting')
        self.set_stored(self.drifting, '35000')
        self.fine = self.account('Fine')
        self.other = self.account('Other', 'CREDIT_CARD')
        self.set_stored(self.other, '-68000')

    def run_command(self, *args, **options):
        out = StringIO()
        call_command('repair_ledger_drift', *args, stdout=out, **options)
        return out.getvalue()

    def test_by_default_it_lists_the_drift_and_changes_nothing(self):
        text = self.run_command()
        self.assertIn('2 account(s) drift', text)
        self.assertIn(f'account {self.drifting.pk:>6}', text)
        line = next(row for row in text.splitlines() if f'account {self.drifting.pk:>6}' in row)
        self.assertIn(f'user {self.user.pk:>5} driftuser', line)              # who owns it, by id and by username
        self.assertIn('Dry run: nothing written', text)
        self.assertEqual(drift(self.drifting), D('35000.00'))
        self.assertFalse(JournalEntry.objects.filter(source_type='ADJUSTMENT', metadata__kind='LEDGER_DRIFT_REPAIR').exists())

    def test_apply_needs_to_be_told_which_accounts(self):
        with self.assertRaises(CommandError):
            self.run_command(apply=True)

    def test_apply_with_all_repairs_every_listed_account_once(self):
        self.assertIn('Repaired 2 account(s)', self.run_command(apply=True, everything=True))
        for account in (self.drifting, self.other, self.fine):
            account.refresh_from_db()
            self.assertEqual(drift(account), D('0.00'))
        self.assertEqual(self.adjustments(self.drifting).count(), 1)
        self.assertFalse(self.adjustments(self.fine).exists())

    def test_a_second_run_finds_nothing(self):
        self.run_command(apply=True, everything=True)
        self.assertIn('Nothing to repair', self.run_command())

    def test_one_account_can_be_repaired_alone(self):
        self.run_command(apply=True, account_ids=[self.drifting.pk])
        self.assertEqual(drift(self.drifting), D('0.00'))
        self.assertEqual(drift(self.other), D('-68000.00'))

    def test_one_persons_accounts_can_be_repaired_alone(self):
        stranger = User.objects.create_user('stranger', 's@example.com', 'pw')
        theirs = Account.objects.create(user=stranger, name='Theirs', account_type='SAVINGS_ACCOUNT', balance=D('10'), currency='₹')
        self.run_command(apply=True, user_id=self.user.pk)
        self.assertEqual(drift(theirs), D('10.00'))
        self.assertEqual(drift(self.drifting), D('0.00'))

    def test_a_small_gap_below_the_threshold_is_ignored(self):
        small = self.account('Small')
        self.set_stored(small, '0.30')
        self.assertIn(f'account {small.pk:>6}', self.run_command())
        self.assertNotIn(f'account {small.pk:>6}', self.run_command(min_drift='0.50'))

    def test_inactive_accounts_are_left_alone(self):
        self.drifting.is_active = False
        self.drifting.save()
        self.assertNotIn(f'account {self.drifting.pk:>6}', self.run_command())

    def test_accounts_valued_from_their_terms_are_left_out(self):
        loan = Loan.objects.create(user=self.user, name='Car', loan_type='CAR', initial_principal=D('100000'), duration_months=12,
                                   start_date='2026-01-01', currency='₹')
        loan_account = self.account('Car loan', 'VEHICLE_LOAN', linked_loan=loan)
        self.set_stored(loan_account, '-50000')
        text = self.run_command(apply=True, everything=True)
        self.assertNotIn(f'account {loan_account.pk:>6}', text)
        self.assertEqual(drift(loan_account), D('-50000.00'))

    def test_ledger_wins_sets_the_stored_balance_and_posts_nothing(self):
        before = JournalEntry.objects.count()
        out = self.run_command(apply=True, everything=True, ledger_wins=True)
        self.assertIn('Repaired 2 account(s)', out)
        self.assertEqual(JournalEntry.objects.count(), before)
        for account in (self.drifting, self.other):
            account.refresh_from_db()
            self.assertEqual((account.balance, drift(account)), (D('0.00'), D('0.00')))

    def test_ledger_wins_dry_run_says_what_it_would_do_and_changes_nothing(self):
        text = self.run_command(ledger_wins=True)
        self.assertIn("set each stored balance to the ledger's", text)
        self.drifting.refresh_from_db()
        self.assertEqual(self.drifting.balance, D('35000.00'))

    def test_ledger_wins_also_needs_to_be_told_which_accounts(self):
        with self.assertRaises(CommandError):
            self.run_command(apply=True, ledger_wins=True)

    def test_ledger_wins_can_take_one_account_and_leave_the_rest(self):
        self.run_command(apply=True, account_ids=[self.drifting.pk], ledger_wins=True)
        self.drifting.refresh_from_db()
        self.assertEqual(self.drifting.balance, D('0.00'))
        self.assertEqual(drift(self.other), D('-68000.00'))

    def test_a_repaired_account_reconciles_as_a_match(self):
        from expenses.models import LedgerReconciliationReport
        self.run_command(apply=True, everything=True)
        call_command('reconcile_ledgers', stdout=StringIO())
        report = LedgerReconciliationReport.objects.get(account=self.drifting)
        self.assertEqual((report.status, report.drift_amount), ('MATCH', D('0.00')))

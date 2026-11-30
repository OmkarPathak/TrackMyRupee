"""The daily reconcile and the drift repair look only at accounts whose stored balance should equal their ledger's: not the
shared demo account, and not accounts valued from their terms (loans, properties, insurance). A real drift still shows."""
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase

from expenses.ledger_alignment import not_ledger_valued_codes, reconcilable_accounts
from expenses.models import Account, LedgerReconciliationReport as Report, Loan, UserProfile

D = Decimal


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('realperson', 'r@example.com', 'pw')
        self.demo = User.objects.create_user('demo', 'demo@example.com', 'pw')
        for user in (self.user, self.demo):
            UserProfile.objects.filter(user=user).update(currency='₹')

    def account(self, user, name, kind='SAVINGS_ACCOUNT', stored='0', **extra):
        account = Account.objects.create(user=user, name=name, account_type=kind, balance=D('0'), currency='₹', **extra)
        if D(stored):
            Account.objects.filter(pk=account.pk).update(balance=D(stored))     # past the ledger, as the setup used to
            account.refresh_from_db()
        return account

    def reconcile(self, *args):
        out = StringIO()
        call_command('reconcile_ledgers', *args, stdout=out)
        return out.getvalue()

    def repair(self, **options):
        out = StringIO()
        call_command('repair_ledger_drift', stdout=out, **options)
        return out.getvalue()


class ScopeTests(Base):
    def test_the_demo_accounts_are_not_reconciled(self):
        mine = self.account(self.user, 'Mine')
        theirs = self.account(self.demo, 'Demo savings')
        ids = set(reconcilable_accounts().values_list('pk', flat=True))
        self.assertIn(mine.pk, ids)
        self.assertNotIn(theirs.pk, ids)

    def test_inactive_accounts_are_not_reconciled(self):
        closed = self.account(self.user, 'Closed')
        Account.objects.filter(pk=closed.pk).update(is_active=False)
        self.assertNotIn(closed.pk, set(reconcilable_accounts().values_list('pk', flat=True)))

    def test_accounts_valued_from_their_terms_are_not_reconciled(self):
        loan = Loan.objects.create(user=self.user, name='Car', loan_type='CAR', initial_principal=D('100000'), duration_months=12,
                                   start_date='2026-01-01', currency='₹')
        loan_account = self.account(self.user, 'Car loan', 'VEHICLE_LOAN', linked_loan=loan)
        flat = self.account(self.user, 'Flat', 'REAL_ESTATE')
        policy = self.account(self.user, 'Policy', 'LIFE_INSURANCE')
        ids = set(reconcilable_accounts().values_list('pk', flat=True))
        for account in (loan_account, flat, policy):
            self.assertNotIn(account.pk, ids, account.account_type)

    def test_every_other_kind_of_account_is_reconciled(self):
        kinds = ['SAVINGS_ACCOUNT', 'CASH_WALLET', 'CREDIT_CARD', 'FD', 'RD', 'MUTUAL_FUND', 'DEMAT', 'PPF', 'SALARY_ACCOUNT']
        accounts = [self.account(self.user, f'A {kind}', kind) for kind in kinds]
        ids = set(reconcilable_accounts().values_list('pk', flat=True))
        for account in accounts:
            self.assertIn(account.pk, ids, account.account_type)

    def test_the_excluded_types_are_the_ones_valued_from_their_terms(self):
        codes = set(not_ledger_valued_codes())
        for code in ('HOME_LOAN', 'VEHICLE_LOAN', 'REAL_ESTATE', 'VEHICLE', 'LIFE_INSURANCE', 'HEALTH_INSURANCE'):
            self.assertIn(code, codes)
        for code in ('SAVINGS_ACCOUNT', 'CREDIT_CARD', 'FD', 'MUTUAL_FUND'):
            self.assertNotIn(code, codes)


class ReconcileTests(Base):
    def setUp(self):
        super().setUp()
        self.mine = self.account(self.user, 'Mine', stored='35000')
        self.demo_account = self.account(self.demo, 'Demo savings', stored='1230000')
        self.flat = self.account(self.user, 'Flat', 'REAL_ESTATE', stored='5000000')

    def test_a_real_drift_is_still_reported(self):
        out = self.reconcile()
        report = Report.objects.get(account=self.mine)
        self.assertEqual((report.status, report.drift_amount), ('DRIFT', D('35000.00')))
        self.assertIn('accounts=1, drifts=1', out)

    def test_no_report_is_made_for_the_demo_or_for_an_account_valued_from_its_terms(self):
        self.reconcile()
        self.assertFalse(Report.objects.filter(account=self.demo_account).exists())
        self.assertFalse(Report.objects.filter(account=self.flat).exists())

    def test_reports_made_earlier_for_those_accounts_are_removed_and_reported(self):
        for account in (self.demo_account, self.flat):
            Report.objects.create(user=account.user, account=account, as_of_date='2026-11-01', account_balance=D('1'),
                                  ledger_balance=D('0'), drift_amount=D('1'), status='DRIFT')
        out = self.reconcile()
        self.assertFalse(Report.objects.filter(account__in=[self.demo_account, self.flat]).exists())
        self.assertIn('Removed 2 earlier report(s)', out)

    def test_earlier_reports_of_a_real_account_are_kept(self):
        Report.objects.create(user=self.user, account=self.mine, as_of_date='2026-11-01', account_balance=D('1'),
                              ledger_balance=D('0'), drift_amount=D('1'), status='DRIFT')
        self.reconcile()
        self.assertTrue(Report.objects.filter(account=self.mine, as_of_date='2026-11-01').exists())

    def test_nothing_is_said_about_removals_when_there_are_none(self):
        self.assertNotIn('Removed', self.reconcile())

    def test_the_gate_flags_only_real_drift(self):
        Account.objects.filter(pk=self.mine.pk).update(balance=D('0'))
        self.reconcile('--fail-on-drift')            # the demo and the property drift, but are not counted: no error raised

    def test_the_gate_still_fails_for_a_real_drift(self):
        from django.core.management import CommandError
        with self.assertRaises(CommandError):
            self.reconcile('--fail-on-drift')

    def test_one_persons_stale_reports_only_when_asked_for_that_person(self):
        Report.objects.create(user=self.demo, account=self.demo_account, as_of_date='2026-11-01', account_balance=D('1'),
                              ledger_balance=D('0'), drift_amount=D('1'), status='DRIFT')
        self.reconcile('--user-id', str(self.user.pk))
        self.assertTrue(Report.objects.filter(account=self.demo_account).exists())      # not that person's: left alone


class RepairScopeTests(Base):
    def test_the_repair_leaves_the_demo_account_out_and_says_so(self):
        mine = self.account(self.user, 'Mine', stored='35000')
        demo_account = self.account(self.demo, 'Demo savings', stored='1230000')
        text = self.repair()
        self.assertIn(f'account {mine.pk:>6}', text)
        self.assertNotIn(f'account {demo_account.pk:>6}', text)
        self.assertIn('1 account(s) drift (1 valued from their terms or on the demo account, left out)', text)
        self.repair(apply=True, everything=True)
        demo_account.refresh_from_db()
        self.assertEqual(demo_account.balance, D('1230000.00'))

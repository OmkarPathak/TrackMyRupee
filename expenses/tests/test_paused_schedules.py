"""Schedules the plan has locked: the person is told when they stop, and told again when the missed dates are recorded."""
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.urls import reverse

from expenses.models import (
    Expense, Loan, LoanDisbursement, LoanInterestRate, LoanRepayment, Notification, RecurringTransaction,
)
from expenses.plan_locks import open_schedules
from expenses.pre_emi import PreEmiService
from expenses.views.mixins import process_user_recurring_transactions

from .test_locked_and_full import Base


class PausedSchedulesTests(Base):
    def schedule(self, name, days_ago, account=None):
        rt = RecurringTransaction.objects.create(
            user=self.user, transaction_type='EXPENSE', amount=500, description=name, frequency='WEEKLY', category='Bills',
            start_date=self.today - timedelta(days=days_ago), account=account or self.locked)
        return rt

    def nightly(self):
        call_command('send_notifications', stdout=StringIO())

    def notes(self, start):
        return list(Notification.objects.filter(user=self.user, slug__startswith=start))

    def test_told_once_when_they_stop_and_once_when_they_catch_up(self):
        self.schedule('Broadband', 15)
        self.schedule('Gym', 8)
        self.to('FREE')
        self.nightly()
        self.nightly()
        note, = self.notes('paused-')
        self.assertEqual(note.title, '2 schedules are paused')
        self.assertIn('Broadband and Gym', note.message)
        self.assertEqual(note.link, '/recurring/')
        self.assertFalse(Expense.objects.filter(user=self.user).exists())

        self.to('PRO')
        self.run_all()
        self.run_all()
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 5)
        told, = self.notes('caught-up-')
        self.assertTrue(told.title.startswith('5 entries were added'))
        note.refresh_from_db()
        self.assertTrue(note.is_read)

    def run_all(self):
        from expenses.views.mixins import process_user_recurring_transactions
        process_user_recurring_transactions(self.user, force=True)

    def test_nothing_is_said_before_a_date_is_missed_or_on_a_plan_that_has_room(self):
        rt = self.schedule('Broadband', -5)
        self.to('FREE')
        self.nightly()
        self.assertEqual(self.notes('paused-'), [])
        RecurringTransaction.objects.filter(pk=rt.pk).delete()
        self.schedule('Broadband', 5)
        self.to('PRO')
        self.nightly()
        self.assertEqual(self.notes('paused-'), [])

    def test_a_schedule_the_person_dated_in_the_past_is_not_announced(self):
        self.schedule('Rent', 20, self.first)
        self.run_all()
        self.assertTrue(Expense.objects.filter(user=self.user).exists())
        self.assertEqual(self.notes('caught-up-'), [])

    def test_one_beyond_the_plans_number_counts_too(self):
        from finance_tracker.plans import get_limit
        for n in range(get_limit('FREE', 'recurring_transactions')):
            self.schedule(f'Open {n}', -9, self.first)
        self.schedule('One too many', 3, self.first)
        self.to('FREE')
        self.nightly()
        note, = self.notes('paused-')
        self.assertIn('One too many', note.message)

    def test_a_waiting_schedule_does_not_take_the_place_of_one_that_works(self):
        from finance_tracker.plans import get_limit
        limit = get_limit('FREE', 'recurring_transactions')
        waiting = [self.schedule(f'Waiting {n}', 3) for n in range(limit)]
        working = [self.schedule(f'Works {n}', 3, self.first) for n in range(limit - 1)]
        self.to('FREE')
        self.run_all()
        self.assertEqual(Expense.objects.filter(user=self.user).count(), limit - 1)
        profile = self.user.profile
        self.assertTrue(profile.can_add_recurring())
        self.assertFalse(any(profile.is_recurring_locked(rt) for rt in waiting + working))
        working.append(self.schedule('Fills it', 3, self.first))
        self.assertFalse(profile.can_add_recurring())
        beyond = self.schedule('Beyond', 3, self.first)
        self.assertTrue(profile.is_recurring_locked(beyond))
        self.assertEqual({rt.pk for rt in open_schedules(self.user)}, {rt.pk for rt in working})
        shown = {sub.pk: (sub.is_locked, bool(sub.waiting_for)) for sub in self.client.get('/recurring/').context['active_subs']}
        self.assertEqual(shown, {**{rt.pk: (False, True) for rt in waiting}, **{rt.pk: (False, False) for rt in working}, beyond.pk: (True, False)})


class LockedLoanTests(Base):
    """No EMI and no interest goes into a loan the plan has locked; the months it missed are added when it is open again."""

    def setUp(self):
        super().setUp()
        self.loan = Loan.objects.create(user=self.user, name='Car loan', initial_principal=100000, duration_months=24, loan_type='CAR',
                                        start_date=self.today - timedelta(days=100))
        LoanInterestRate.objects.create(loan=self.loan, interest_rate=10, effective_date=self.loan.start_date)
        self.emi = RecurringTransaction.objects.create(
            user=self.user, transaction_type='LOAN', amount=5000, description='Car EMI', frequency='MONTHLY', loan=self.loan,
            account=self.first, start_date=self.today - timedelta(days=65))

    def run_all(self):
        process_user_recurring_transactions(self.user, force=True)

    def test_no_emi_is_added_while_it_is_locked(self):
        self.to('FREE')
        money = self.balance(self.first)
        self.run_all()
        for data in ({}, {'mode': 'early'}):
            answer = self.client.post(reverse('recurring-run-now', args=[self.emi.uuid]), data, follow=True)
            self.assertContains(answer, 'This loan is locked on your plan')
        self.assertContains(answer, 'Loan locked')
        self.assertEqual((LoanRepayment.objects.count(), self.balance(self.first)), (0, money))
        self.emi.refresh_from_db()
        self.assertTrue(self.emi.is_active)
        call_command('send_notifications', stdout=StringIO())
        self.assertIn('Car EMI', Notification.objects.get(user=self.user, slug__startswith='paused-').message)

        self.to('PLUS')                                         # (one loan)
        self.run_all()
        self.assertGreaterEqual(LoanRepayment.objects.count(), 2)
        self.assertTrue(Notification.objects.filter(user=self.user, slug__startswith='caught-up-').exists())

    def test_only_the_loan_beyond_the_number_waits(self):
        newer = Loan.objects.create(user=self.user, name='Home loan', initial_principal=100000, duration_months=24, loan_type='HOME',
                                    start_date=self.today - timedelta(days=100))
        LoanInterestRate.objects.create(loan=newer, interest_rate=10, effective_date=newer.start_date)
        RecurringTransaction.objects.create(user=self.user, transaction_type='LOAN', amount=5000, description='Home EMI', frequency='MONTHLY',
                                            loan=newer, account=self.first, start_date=self.today - timedelta(days=65))
        self.to('PLUS')
        self.run_all()
        self.assertTrue(LoanRepayment.objects.filter(loan=self.loan).exists())
        self.assertFalse(LoanRepayment.objects.filter(loan=newer).exists())

    def test_interest_before_the_emis_waits_too(self):
        Loan.objects.filter(pk=self.loan.pk).update(pre_emi_enabled=True, pre_emi_day=5, pre_emi_account=self.first,
                                                    emi_start_date=self.today + timedelta(days=200))
        LoanDisbursement.objects.create(loan=self.loan, amount=50000, date=self.loan.start_date, account=self.second)
        self.emi.delete()
        self.to('FREE')
        PreEmiService.post_due_for_user(self.user, self.today)
        self.assertEqual(LoanRepayment.objects.count(), 0)
        self.to('PLUS')
        PreEmiService.post_due_for_user(self.user, self.today)
        self.assertGreater(LoanRepayment.objects.count(), 0)

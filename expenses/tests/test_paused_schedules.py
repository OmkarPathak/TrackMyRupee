"""Schedules the plan has locked: the person is told when they stop, and told again when the missed dates are recorded."""
from datetime import timedelta
from io import StringIO

from django.core.management import call_command

from expenses.models import Expense, Notification, RecurringTransaction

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

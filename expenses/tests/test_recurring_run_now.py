from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.forms import RecurringTransactionForm
from expenses.models import Account, Expense, RecurringTransaction


def today():
    return timezone.localdate()


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('runner', 'runner@example.com', 'pw')
        self.account = Account.objects.create(user=self.user, name='Bank', account_type='BANK', balance=Decimal('10000'))
        self.client.force_login(self.user)

    def schedule(self, **kw):
        values = dict(user=self.user, transaction_type='EXPENSE', amount=Decimal('100'), currency=self.user.profile.currency,
                      description='Gym', category='Health', frequency='YEARLY', account=self.account,
                      start_date=today().replace(year=today().year - 3))
        values.update(kw)
        return RecurringTransaction.objects.create(**values)

    def entries(self):
        return Expense.objects.filter(user=self.user, description='Gym (Recurring)', date=today())


class MovedOntoTodayTests(Base):
    def edit(self, rt, start):
        form = RecurringTransactionForm({
            'transaction_type': 'EXPENSE', 'amount': '100', 'currency': rt.currency, 'description': 'Gym', 'category': 'Health',
            'frequency': 'YEARLY', 'is_active': 'on', 'start_date': start.isoformat(), 'account': self.account.pk,
        }, instance=RecurringTransaction.objects.get(pk=rt.pk), user=self.user)
        self.assertTrue(form.is_valid(), dict(form.errors))
        return form.save()

    def test_moving_a_schedule_onto_today_keeps_todays_entry_due(self):
        later = today() + timedelta(days=17)
        rt = self.schedule(start_date=later.replace(year=later.year - 3), last_processed_date=later.replace(year=later.year - 1))
        saved = self.edit(rt, today().replace(year=today().year - 3))
        self.assertEqual(saved.next_due_date, today())
        self.assertLess(saved.last_processed_date, today())

    def test_the_next_run_posts_todays_entry(self):
        from expenses.views.mixins import process_user_recurring_transactions
        later = today() + timedelta(days=17)
        rt = self.schedule(start_date=later.replace(year=later.year - 3), last_processed_date=later.replace(year=later.year - 1))
        saved = self.edit(rt, today().replace(year=today().year - 3))
        process_user_recurring_transactions(self.user, force=True)
        self.assertEqual(self.entries().count(), 1)
        saved.refresh_from_db()
        self.assertEqual(saved.next_due_date, today().replace(year=today().year + 1))


class RunNowTests(Base):
    def run_now(self, rt, **kw):
        return self.client.post(reverse('recurring-run-now', args=[rt.uuid]), kw, follow=True)

    def stale(self):
        """The state the old behaviour left: today counted as done, nothing posted."""
        return self.schedule(start_date=today().replace(year=today().year - 3), last_processed_date=today())

    def test_posts_the_entry_that_is_missing(self):
        rt = self.stale()
        response = self.run_now(rt)
        self.assertEqual(self.entries().count(), 1)
        self.assertContains(response, 'was added')
        rt.refresh_from_db()
        self.assertEqual(rt.next_due_date, today().replace(year=today().year + 1))

    def test_pressing_it_again_adds_nothing(self):
        rt = self.stale()
        self.run_now(rt)
        response = self.run_now(rt)
        self.run_now(rt)
        self.assertEqual(self.entries().count(), 1)
        self.assertContains(response, 'already exists')

    def test_an_entry_made_by_hand_is_not_doubled(self):
        rt = self.stale()
        Expense.objects.create(user=self.user, date=today(), amount=Decimal('100'), currency=rt.currency, category='Health',
                               description='Gym (Recurring)', account=self.account)
        response = self.run_now(rt)
        self.assertEqual(self.entries().count(), 1)
        self.assertContains(response, 'already exists')

    def test_a_paused_schedule_is_not_run(self):
        rt = self.stale()
        RecurringTransaction.objects.filter(pk=rt.pk).update(is_active=False)
        response = self.run_now(rt)
        self.assertEqual(self.entries().count(), 0)
        self.assertContains(response, 'paused')

    def test_a_schedule_that_has_not_started_has_nothing_to_run(self):
        rt = self.schedule(start_date=today() + timedelta(days=5))
        response = self.run_now(rt)
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 0)
        self.assertContains(response, 'Nothing is due yet')

    def test_only_that_schedule_runs(self):
        rt = self.stale()
        other = self.schedule(description='Netflix', last_processed_date=today())
        self.run_now(rt)
        self.assertFalse(Expense.objects.filter(user=self.user, description='Netflix (Recurring)').exists())
        other.refresh_from_db()

    def test_someone_elses_schedule_is_not_reachable(self):
        rt = self.stale()
        intruder = User.objects.create_user('intruder', 'i@example.com', 'pw')
        self.client.force_login(intruder)
        response = self.client.post(reverse('recurring-run-now', args=[rt.uuid]))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.entries().count(), 0)

    def test_it_only_accepts_a_post(self):
        rt = self.stale()
        self.assertEqual(self.client.get(reverse('recurring-run-now', args=[rt.uuid])).status_code, 405)

    def test_the_list_menu_offers_it(self):
        rt = self.stale()
        html = self.client.get(reverse('recurring-list')).content.decode()
        self.assertIn(reverse('recurring-run-now', args=[rt.uuid]), html)


class RunNextEarlyTests(Base):
    def upcoming(self, **kw):
        due = today() + timedelta(days=17)
        start = due.replace(year=due.year - 3)
        return self.schedule(start_date=start, last_processed_date=due.replace(year=due.year - 1), **kw), due

    def early(self, rt):
        return self.client.post(reverse('recurring-run-now', args=[rt.uuid]), {'mode': 'early'}, follow=True)

    def test_posts_the_next_entry_dated_today_and_counts_that_cycle_as_done(self):
        rt, due = self.upcoming()
        start = rt.start_date
        response = self.early(rt)
        self.assertEqual(self.entries().count(), 1)
        self.assertContains(response, 'added today')
        rt.refresh_from_db()
        self.assertEqual(rt.start_date, start)                              # the schedule's own date is untouched
        self.assertEqual(rt.last_processed_date, due)
        self.assertEqual(rt.next_due_date, due.replace(year=due.year + 1))  # the cycle after is next

    def test_when_the_due_day_comes_it_is_not_posted_again(self):
        from expenses.views.mixins import process_user_recurring_transactions
        rt, due = self.upcoming()
        self.early(rt)
        with __import__('unittest.mock').mock.patch('django.utils.timezone.localdate', return_value=due):
            process_user_recurring_transactions(self.user, force=True)
        self.assertEqual(Expense.objects.filter(user=self.user, description='Gym (Recurring)').count(), 1)

    def test_pressing_it_twice_does_not_skip_another_cycle(self):
        rt, due = self.upcoming()
        self.early(rt)
        response = self.early(rt)
        self.assertEqual(self.entries().count(), 1)
        self.assertContains(response, 'already exists today')
        rt.refresh_from_db()
        self.assertEqual(rt.next_due_date, due.replace(year=due.year + 1))

    def test_an_entry_like_it_made_by_hand_today_is_not_doubled_and_nothing_is_skipped(self):
        rt, due = self.upcoming()
        Expense.objects.create(user=self.user, date=today(), amount=Decimal('100'), currency=rt.currency, category='Health',
                               description='Gym (Recurring)', account=self.account)
        self.early(rt)
        self.assertEqual(self.entries().count(), 1)
        rt.refresh_from_db()
        self.assertEqual(rt.next_due_date, due)

    def test_the_menu_shows_the_date_for_an_upcoming_one_and_run_now_for_a_due_one(self):
        rt, due = self.upcoming()
        self.schedule(description='Netflix', frequency='MONTHLY', start_date=today().replace(year=today().year - 1) - timedelta(days=40))
        due_one = RecurringTransaction.objects.get(description='Netflix')
        RecurringTransaction.objects.filter(pk=due_one.pk).update(next_due_date=today() - timedelta(days=1))
        html = self.client.get(reverse('recurring-list')).content.decode()
        self.assertIn(f'Run {due.day} {due.strftime("%b")} {due.year} now', html)
        self.assertIn('Run now', html)


class TheStateTheOldBugLeftTests(Base):
    """A yearly schedule that counted today as done with nothing posted: next due a year away, last processed today."""

    def broken(self):
        return self.schedule(start_date=today().replace(year=today().year - 3), last_processed_date=today())

    def menu_for(self, rt):
        html = self.client.get(reverse('recurring-list')).content.decode()
        form = html[html.index(reverse('recurring-run-now', args=[rt.uuid])):]
        return form[:form.index('</form>')]

    def test_the_menu_says_run_now_and_not_a_date_a_year_away(self):
        rt = self.broken()
        item = self.menu_for(rt)
        self.assertIn('Run now', item)
        self.assertNotIn('name="mode" value="early"', item)

    def test_run_now_posts_todays_entry_and_the_next_date_is_a_year_away_not_two(self):
        rt = self.broken()
        self.client.post(reverse('recurring-run-now', args=[rt.uuid]), follow=True)
        self.assertEqual(self.entries().count(), 1)
        rt.refresh_from_db()
        self.assertEqual(rt.next_due_date, today().replace(year=today().year + 1))

    def test_pressing_the_early_run_on_it_never_skips_a_cycle(self):
        rt = self.broken()
        self.client.post(reverse('recurring-run-now', args=[rt.uuid]), {'mode': 'early'}, follow=True)
        rt.refresh_from_db()
        self.assertEqual(self.entries().count(), 1)
        self.assertEqual(rt.next_due_date, today().replace(year=today().year + 1))

    def test_after_todays_entry_exists_the_same_press_adds_nothing_and_changes_nothing(self):
        rt = self.broken()
        self.client.post(reverse('recurring-run-now', args=[rt.uuid]))
        response = self.client.post(reverse('recurring-run-now', args=[rt.uuid]), {'mode': 'early'}, follow=True)
        rt.refresh_from_db()
        self.assertEqual(self.entries().count(), 1)
        self.assertEqual(rt.next_due_date, today().replace(year=today().year + 1))
        self.assertContains(response, 'already exists')

    def test_an_early_label_names_the_year_when_it_is_not_this_one(self):
        due = today() + timedelta(days=400)
        rt = self.schedule(start_date=due.replace(year=due.year - 3), last_processed_date=due.replace(year=due.year - 1))
        RecurringTransaction.objects.filter(pk=rt.pk).update(last_processed_date=due.replace(year=due.year - 1))
        item = self.menu_for(rt)
        self.assertIn(f'Run {due.day} {due.strftime("%b")} {due.year} now', item)
        self.assertIn('name="mode" value="early"', item)

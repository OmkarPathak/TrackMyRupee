"""Old daily net worth snapshots are thinned to one per month, the recent ones and the month-ends stay."""
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings

from expenses import net_worth_retention as retention
from expenses.models import NetWorthSnapshot

D = Decimal
TODAY = date(2026, 11, 30)


def snap(user, day, amount='1000'):
    return NetWorthSnapshot.objects.create(user=user, as_of_date=day, total_net_worth=D(amount), total_assets=D(amount),
                                           total_liabilities=D('0'), breakdown={})


def days(user, first, last):
    """One snapshot a day from `first` to `last`."""
    day = first
    while day <= last:
        snap(user, day)
        day += timedelta(days=1)


class Base(TestCase):
    def setUp(self):
        self.a = User.objects.create_user('a', password='x')
        self.b = User.objects.create_user('b', password='x')

    def dates(self, user):
        return list(NetWorthSnapshot.objects.filter(user=user).order_by('as_of_date').values_list('as_of_date', flat=True))


class PruneTests(Base):
    def test_the_last_ninety_days_are_all_kept(self):
        days(self.a, TODAY - timedelta(days=90), TODAY)
        self.assertEqual(retention.prune(TODAY), 0)
        self.assertEqual(NetWorthSnapshot.objects.filter(user=self.a).count(), 91)

    def test_an_older_month_keeps_only_its_last_snapshot(self):
        days(self.a, date(2026, 5, 1), date(2026, 5, 31))
        removed = retention.prune(TODAY)
        self.assertEqual(removed, 30)
        self.assertEqual(self.dates(self.a), [date(2026, 5, 31)])

    def test_the_last_snapshot_of_the_month_is_kept_even_if_it_is_not_the_last_day(self):
        for day in (date(2026, 4, 3), date(2026, 4, 17), date(2026, 4, 26)):
            snap(self.a, day)
        retention.prune(TODAY)
        self.assertEqual(self.dates(self.a), [date(2026, 4, 26)])

    def test_each_user_keeps_their_own_month_end(self):
        days(self.a, date(2026, 3, 1), date(2026, 3, 31))
        days(self.b, date(2026, 3, 1), date(2026, 3, 20))
        retention.prune(TODAY)
        self.assertEqual(self.dates(self.a), [date(2026, 3, 31)])
        self.assertEqual(self.dates(self.b), [date(2026, 3, 20)])

    def test_every_older_month_keeps_one(self):
        for month in (1, 2, 3, 4):
            days(self.a, date(2026, month, 1), date(2026, month, 15))
        retention.prune(TODAY)
        self.assertEqual(self.dates(self.a), [date(2026, m, 15) for m in (1, 2, 3, 4)])

    def test_recent_and_old_together(self):
        days(self.a, date(2026, 6, 1), date(2026, 6, 30))          # old: one stays
        days(self.a, TODAY - timedelta(days=30), TODAY)            # recent: all stay
        retention.prune(TODAY)
        self.assertEqual(NetWorthSnapshot.objects.filter(user=self.a).count(), 1 + 31)

    def test_pruning_twice_removes_nothing_the_second_time(self):
        days(self.a, date(2026, 5, 1), date(2026, 5, 31))
        retention.prune(TODAY)
        self.assertEqual(retention.prune(TODAY), 0)

    def test_a_dry_run_removes_nothing(self):
        days(self.a, date(2026, 5, 1), date(2026, 5, 31))
        self.assertEqual(retention.prune(TODAY, dry_run=True), 30)
        self.assertEqual(NetWorthSnapshot.objects.count(), 31)

    def test_the_figures_of_what_stays_are_untouched(self):
        snap(self.a, date(2026, 5, 10), '111')
        snap(self.a, date(2026, 5, 28), '222')
        retention.prune(TODAY)
        kept = NetWorthSnapshot.objects.get(user=self.a)
        self.assertEqual((kept.as_of_date, kept.total_net_worth), (date(2026, 5, 28), D('222.00')))

    def test_the_two_readers_still_find_what_they_need_after_pruning(self):
        """Insights wants a snapshot near the start of the current cycle; the family summary the last of each month."""
        days(self.a, date(2026, 1, 1), date(2026, 11, 30))
        retention.prune(TODAY)
        cycle_start = TODAY.replace(day=1) - timedelta(days=1)                    # 31 Oct, within the kept 90 days
        self.assertTrue(NetWorthSnapshot.objects.filter(user=self.a, as_of_date=cycle_start).exists())
        for month in range(1, 9):                                                  # Jan to Aug are older than 90 days
            last = date(2026, month + 1, 1) - timedelta(days=1)
            self.assertTrue(NetWorthSnapshot.objects.filter(user=self.a, as_of_date=last).exists(), last)


class SettingsTests(Base):
    @override_settings(NET_WORTH_SNAPSHOT_KEEP_DAILY_DAYS=45)
    def test_the_window_can_be_changed_in_settings(self):
        days(self.a, TODAY - timedelta(days=60), TODAY - timedelta(days=50))      # 50 to 60 days ago, same month or not
        removed = retention.prune(TODAY)
        self.assertGreater(removed, 0)


class CommandTests(Base):
    def run_prune(self, *args):
        out = StringIO()
        with patch('expenses.management.commands.prune_net_worth_snapshots.timezone.localdate', return_value=TODAY):
            call_command('prune_net_worth_snapshots', *args, stdout=out, stderr=out)
        return out.getvalue()

    def test_the_command_reports_and_changes_nothing_by_default(self):
        days(self.a, date(2026, 5, 1), date(2026, 5, 31))
        out = self.run_prune()
        self.assertIn('31 snapshot(s); 30 older than 90 days', out)
        self.assertIn('Dry run', out)
        self.assertEqual(NetWorthSnapshot.objects.count(), 31)

    def test_apply_removes_them(self):
        days(self.a, date(2026, 5, 1), date(2026, 5, 31))
        out = self.run_prune('--apply')
        self.assertIn('Removed 30 snapshot(s); 1 remain.', out)
        self.assertEqual(NetWorthSnapshot.objects.count(), 1)

    def test_a_window_shorter_than_a_month_is_refused(self):
        days(self.a, date(2026, 5, 1), date(2026, 5, 31))
        out = self.run_prune('--keep-days', '10', '--apply')
        self.assertIn('at least 31', out)
        self.assertEqual(NetWorthSnapshot.objects.count(), 31)


class CaptureCommandTests(Base):
    def capture(self, *args):
        out = StringIO()
        with patch('expenses.management.commands.capture_net_worth_snapshot.timezone.localdate', return_value=TODAY):
            call_command('capture_net_worth_snapshot', *args, stdout=out)
        return out.getvalue()

    def test_capturing_also_thins_the_old_ones(self):
        days(self.a, date(2026, 5, 1), date(2026, 5, 31))
        out = self.capture()
        self.assertIn('Removed 30 old daily snapshots', out)
        self.assertEqual(NetWorthSnapshot.objects.filter(user=self.a, as_of_date__lt=date(2026, 6, 1)).count(), 1)
        self.assertTrue(NetWorthSnapshot.objects.filter(user=self.a, as_of_date=TODAY).exists())     # today's was written

    def test_no_prune_leaves_them(self):
        days(self.a, date(2026, 5, 1), date(2026, 5, 31))
        self.capture('--no-prune')
        self.assertEqual(NetWorthSnapshot.objects.filter(user=self.a, as_of_date__lt=date(2026, 6, 1)).count(), 31)

    def test_a_failure_while_thinning_does_not_fail_the_capture(self):
        out = StringIO()
        with patch('expenses.net_worth_retention.prune', side_effect=RuntimeError('boom')), \
                patch('expenses.management.commands.capture_net_worth_snapshot.timezone.localdate', return_value=TODAY):
            call_command('capture_net_worth_snapshot', stdout=out)
        self.assertIn('Successfully captured', out.getvalue())
        self.assertIn('Could not remove old snapshots: boom', out.getvalue())

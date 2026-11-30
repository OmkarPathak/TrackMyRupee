"""The dashboard's net worth line uses the nightly snapshot of each past month's end, and falls back to the value worked
back from today's net worth for any month that has none."""
import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from expenses.models import Account, Income, NetWorthSnapshot, UserProfile
from expenses.services import FinancialService
from expenses.views.dashboard_networth import net_worth_card

D = Decimal


def today():
    return timezone.localdate()


def month_end(months_back):
    """The last day of the month `months_back` months before this one."""
    first = today().replace(day=1)
    for _ in range(months_back):
        first = (first - datetime.timedelta(days=1)).replace(day=1)
    return ((first.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)) - datetime.timedelta(days=1)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('trend', password='pw')
        profile, _ = UserProfile.objects.get_or_create(user=self.user)
        profile.tier, profile.currency, profile.has_seen_tutorial = 'PRO', '₹', True
        profile.save()
        self.user.refresh_from_db()
        Account.objects.filter(user=self.user).delete()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')
        # a salary last month, so the worked-back line is not flat
        Income.objects.create(user=self.user, account=self.bank, date=month_end(1), amount=D('7000'), base_amount=D('7000'),
                              source='Salary', source_type='Salary', currency='₹')

    def snapshot(self, day, amount):
        NetWorthSnapshot.objects.create(user=self.user, as_of_date=day, total_net_worth=D(amount), total_assets=D(amount),
                                        total_liabilities=D('0'), breakdown={})

    def trend(self, months=6):
        cache.clear()
        return FinancialService.get_net_worth_trend(self.user, D('100000'), months)

    def worked_back(self, months=6):
        cache.clear()
        return FinancialService.get_cumulative_net_worth_history(self.user, D('100000'), months)


class FallbackTests(Base):
    def test_with_no_snapshots_it_is_the_worked_back_line(self):
        self.assertEqual(self.trend(), self.worked_back())

    def test_one_month_is_just_today(self):
        self.assertEqual(self.trend(1), [100000.0])

    def test_the_current_month_is_always_todays_figure_even_with_a_snapshot_of_it(self):
        self.snapshot(today(), '55555')
        self.assertEqual(self.trend()[-1], 100000.0)


class SnapshotTests(Base):
    def test_a_month_end_snapshot_replaces_that_month_only(self):
        self.snapshot(month_end(1), '88000')
        expected = self.worked_back()
        expected[-2] = 88000.0
        self.assertEqual(self.trend(), expected)

    def test_a_snapshot_a_few_days_before_the_month_end_still_counts(self):
        self.snapshot(month_end(2) - datetime.timedelta(days=3), '70000')
        self.assertEqual(self.trend()[-3], 70000.0)

    def test_an_early_month_snapshot_is_not_taken_for_the_month_end(self):
        early = month_end(2).replace(day=2)
        self.snapshot(early, '12345')
        self.assertEqual(self.trend(), self.worked_back())

    def test_the_last_snapshot_of_the_month_wins(self):
        self.snapshot(month_end(1) - datetime.timedelta(days=2), '1')
        self.snapshot(month_end(1), '90000')
        self.assertEqual(self.trend()[-2], 90000.0)

    def test_months_with_and_without_snapshots_mix(self):
        self.snapshot(month_end(3), '60000')
        self.snapshot(month_end(1), '88000')
        trend, back = self.trend(), self.worked_back()
        self.assertEqual((trend[-4], trend[-2]), (60000.0, 88000.0))
        self.assertEqual((trend[-3], trend[-1]), (back[-3], back[-1]))

    def test_another_users_snapshots_are_not_used(self):
        other = User.objects.create_user('other', password='pw')
        NetWorthSnapshot.objects.create(user=other, as_of_date=month_end(1), total_net_worth=D('1'), total_assets=D('1'),
                                        total_liabilities=D('0'), breakdown={})
        self.assertEqual(self.trend(), self.worked_back())

    def test_a_snapshot_outside_the_window_is_ignored(self):
        self.snapshot(month_end(8), '1')
        self.assertEqual(self.trend(), self.worked_back())


class DashboardCardTests(Base):
    def test_the_card_line_uses_the_snapshot_and_still_adds_the_forecast(self):
        self.snapshot(month_end(1), '88000')
        cache.clear()
        card = net_worth_card(self.user, currency_symbol='₹')
        line = card['net_worth_trend']
        self.assertEqual(len(line), 6 + 3)                       # six months, then three projected
        self.assertEqual(line[4], 88000.0)
        self.assertEqual(len(card['net_worth_labels']), len(line))

    def test_the_card_line_still_works_with_no_snapshots(self):
        cache.clear()
        card = net_worth_card(self.user, currency_symbol='₹')
        self.assertEqual(len(card['net_worth_trend']), 9)


class HeadlineTests(Base):
    """The Net Worth card's "this month" figure is how far net worth moved since last month's end, from the snapshot;
    with no usable snapshot it is the month's savings, as before."""

    def card(self):
        cache.clear()
        return net_worth_card(self.user, currency_symbol='₹')

    def test_with_a_snapshot_it_is_the_move_since_last_month_end(self):
        Account.objects.filter(pk=self.bank.pk).update(balance=D('100000'))
        from expenses.ledger_service import LedgerPostingService
        LedgerPostingService.post_opening_balance(account=self.bank)
        now = self.card()['net_worth']
        start = D('10000')                                   # last month's end, a positive start
        self.snapshot(month_end(1), str(start))
        card = self.card()
        self.assertEqual(card['net_worth_moved'], now - start)
        self.assertEqual(card['net_worth_moved_percent'], ((now - start) / start * 100).quantize(D('0.1')))

    def test_the_savings_figure_stays_the_months_savings_for_the_hero_metrics(self):
        """Nothing was earned or spent this month, so savings are 0 however far net worth moved."""
        now = self.card()['net_worth']
        self.snapshot(month_end(1), str(now - D('2500')))
        card = self.card()
        self.assertEqual((card['net_worth_moved'], card['net_worth_change']), (D('2500.00'), D('0.00')))

    def test_with_no_snapshot_it_is_the_months_savings(self):
        card = self.card()
        self.assertEqual(card['net_worth_moved'], card['net_worth_change'])
        self.assertEqual(card['net_worth_moved_percent'], card['net_worth_percent'])

    def test_a_snapshot_from_early_in_the_month_is_not_taken_for_its_end(self):
        self.snapshot(month_end(1).replace(day=2), '123')
        card = self.card()
        self.assertEqual(card['net_worth_moved'], card['net_worth_change'])

    def test_from_a_zero_start_a_rise_is_one_hundred_percent(self):
        self.snapshot(month_end(1), '0')                          # and last month's 7,000 salary is in net worth now
        card = self.card()
        self.assertGreater(card['net_worth_moved'], 0)
        self.assertEqual(card['net_worth_moved_percent'], D('100.0'))

    def test_from_a_negative_start_the_percentage_is_zero(self):
        self.snapshot(month_end(1), '-50000')
        card = self.card()
        self.assertEqual(card['net_worth_moved_percent'], D('0.00'))

    def test_a_card_cached_before_this_figure_existed_is_not_used(self):
        from django.core.cache import cache as c
        from expenses.views.dashboard_networth import cached_net_worth_card, networth_cache_key
        from django.utils import translation
        c.set(networth_cache_key(self.user.pk), {'net_worth': 1, 'language': translation.get_language()}, 60)
        self.assertIsNone(cached_net_worth_card(self.user.pk))
        c.set(networth_cache_key(self.user.pk), {'net_worth': 1, 'net_worth_moved': 0, 'language': translation.get_language()}, 60)
        self.assertIsNotNone(cached_net_worth_card(self.user.pk))

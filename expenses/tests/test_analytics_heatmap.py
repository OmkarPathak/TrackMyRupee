"""The year heatmap on the Spending tab: the grid, the levels, the filters, privacy, caching, and how it loads."""
import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation

from expenses.analytics import heatmap
from expenses.analytics.money import Money
from expenses.models import Expense, UserProfile

from .test_analytics_module import AnalyticsBase

D = Decimal
YEAR = timezone.localdate().year - 1                  # a finished year: nothing in it is still to come
URL = 'analytics-heatmap'


def grid(year, totals, today=None):
    return heatmap.build_grid(year, totals, today or datetime.date(year + 1, 6, 1), Money('₹'), lambda d: f'/x/?d={d}')


def day_cells(data):
    return [c for col in data['columns'] for c in col['cells'] if c['kind'] == 'day']


class GridTests(AnalyticsBase):
    def test_weeks_start_on_monday_and_the_year_is_padded_either_side(self):
        data = grid(2026, {})                                       # 1 Jan 2026 is a Thursday
        first = data['columns'][0]['cells']
        self.assertEqual([c['kind'] for c in first], ['pad', 'pad', 'pad'] + ['day'] * 4)
        self.assertEqual(first[3]['date'], '2026-01-01')
        last = data['columns'][-1]['cells']
        self.assertEqual([c['kind'] for c in last], ['day'] * 4 + ['pad'] * 3)    # 31 Dec 2026 is a Thursday
        self.assertEqual(len(day_cells(data)), 365)

    def test_a_leap_year_has_366_days(self):
        self.assertEqual(len(day_cells(grid(2028, {}))), 366)

    def test_days_after_today_are_left_empty_in_the_current_year(self):
        today = datetime.date(2026, 3, 10)
        data = grid(2026, {datetime.date(2026, 3, 5): (D('100'), 2)}, today=today)
        kinds = [c['kind'] for col in data['columns'] for c in col['cells']]
        self.assertEqual(kinds.count('future'), (datetime.date(2026, 12, 31) - today).days)
        self.assertEqual(data['days_elapsed'], '69')
        self.assertEqual(data['quiet_days'], '63')                   # 1 Jan to 4 Mar, before the one spending day
        self.assertEqual(data['today_column'], 10)

    def test_month_names_sit_over_the_week_holding_the_first(self):
        months = [c['month'] for c in grid(2026, {})['columns'] if c['month']]
        self.assertEqual(months, ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'])

    def test_levels_follow_rank_so_one_huge_day_does_not_wash_out_the_rest(self):
        totals = {datetime.date(2026, 2, d): (D(amount), 1) for d, amount in enumerate((10, 20, 30, 40, 50, 60, 70, 80), 1)}
        totals[datetime.date(2026, 3, 1)] = (D('1000000'), 1)
        levels = {c['date']: c['l'] for c in day_cells(grid(2026, totals)) if c['l']}
        self.assertEqual(levels['2026-03-01'], 4)
        self.assertEqual(sorted(set(levels.values())), [1, 2, 3, 4])        # still four distinct shades
        self.assertEqual(levels['2026-02-01'], 1)

    def test_a_single_spending_day_gets_the_darkest_shade_and_days_without_any_get_none(self):
        data = grid(2026, {datetime.date(2026, 5, 5): (D('250'), 3)})
        cells = {c['date']: c for c in day_cells(data)}
        self.assertEqual(cells['2026-05-05']['l'], 4)
        self.assertEqual(cells['2026-05-06']['l'], 0)
        self.assertEqual(data['days_with'], '1')
        self.assertEqual(data['priciest_day'], '5 May')
        self.assertEqual(data['priciest_amount'], '₹250')

    def test_entries_have_their_own_levels(self):
        totals = {datetime.date(2026, 5, 1): (D('900'), 1), datetime.date(2026, 5, 2): (D('10'), 9)}
        cells = {c['date']: c for c in day_cells(grid(2026, totals))}
        self.assertGreater(cells['2026-05-01']['l'], cells['2026-05-02']['l'])
        self.assertLess(cells['2026-05-01']['e'], cells['2026-05-02']['e'])

    def test_a_tooltip_names_the_day_the_amount_and_the_entries(self):
        cells = {c['date']: c for c in day_cells(grid(2026, {datetime.date(2026, 5, 4): (D('1250'), 2)}))}
        self.assertEqual(cells['2026-05-04']['tip'], 'Mon 4 May · ₹1,250 · 2 entries')
        self.assertEqual(cells['2026-05-05']['tip'], 'Tue 5 May · No spending')

    def test_the_longest_quiet_stretch_is_found_between_spending_days(self):
        days = {datetime.date(2026, 1, 1), datetime.date(2026, 1, 10)}
        self.assertEqual(heatmap.longest_quiet_run(days, datetime.date(2026, 1, 1), datetime.date(2026, 1, 10)),
                         (8, datetime.date(2026, 1, 2)))

    def test_the_longest_run_of_spending_days_is_found_with_the_day_it_began(self):
        d = datetime.date
        days = {d(2026, 1, 1), d(2026, 1, 3), d(2026, 1, 4), d(2026, 1, 5), d(2026, 1, 9)}
        self.assertEqual(heatmap.longest_spending_run(days, d(2026, 1, 1), d(2026, 1, 10)), (3, d(2026, 1, 3)))
        self.assertEqual(heatmap.longest_spending_run(set(), d(2026, 1, 1), d(2026, 1, 10)), (0, None))


class ViewTests(AnalyticsBase):
    def setUp(self):
        super().setUp()
        for month in range(1, 13):
            self.expense(100 * month, datetime.date(YEAR, month, 5), category='Food' if month % 2 else 'Rent')
        self.expense(40, datetime.date(YEAR, 5, 5), category='Food')            # a second entry on a day

    def heat(self, **params):
        return self.client.get(reverse(URL), {'year': YEAR, **params})

    def test_it_draws_a_square_for_every_day_with_the_day_in_the_tooltip(self):
        response = self.heat()
        html = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(html.count('data-d="'), 366 if YEAR % 4 == 0 else 365)
        self.assertIn(f'data-d="{YEAR}-05-05"', html)
        self.assertIn('2 entries', html)

    def test_the_spending_tab_only_holds_a_placeholder_that_fetches_it(self):
        response = self.client.get(reverse('analytics'), {'time_period': 'custom', 'start_date': f'{YEAR}-01-01',
                                                          'end_date': f'{YEAR}-12-31'})
        html = response.content.decode()
        self.assertIn('hx-get="/analytics/heatmap/?', html)
        self.assertIn(f'year={YEAR}', html)
        self.assertNotIn('class="hm-c"', html)                   # no squares until it is fetched

    def test_no_placeholder_for_a_year_without_spending(self):
        Expense.objects.all().delete()
        self.assertNotContains(self.get(), 'anx-heat-wait')

    def test_a_year_without_spending_answers_with_no_card(self):
        self.assertEqual(self.heat(year=YEAR - 5).content.decode().strip(), '')

    def test_the_filters_narrow_the_squares(self):
        html = self.heat(category='Rent').content.decode()
        self.assertNotIn(f'data-d="{YEAR}-01-05" data-t="Sun 5 Jan · ₹100', html)
        self.assertIn('₹200', html)                                       # February's rent
        self.assertNotIn('₹100 ·', html)                                  # January's food is not shown

    def test_an_account_filter_narrows_the_squares(self):
        other = type(self.bank).objects.create(user=self.user, name='Wallet', account_type='CASH', balance=D('0'), currency='₹')
        self.expense(777, datetime.date(YEAR, 8, 8)).__class__.objects.filter(amount=777).update(account=other)
        mine = self.heat(account=str(self.bank.pk)).content.decode()
        theirs = self.heat(account=str(other.pk)).content.decode()
        self.assertNotIn('₹777', mine)
        self.assertIn('₹777', theirs)
        self.assertNotIn('₹200', theirs)

    def test_it_only_ever_shows_the_signed_in_persons_spending(self):
        stranger = User.objects.create_user('someone-else', password='pw')
        UserProfile.objects.get_or_create(user=stranger, defaults={'currency': '₹'})
        Expense.objects.create(user=stranger, amount=D('98765'), category='Food', date=datetime.date(YEAR, 6, 6), currency='₹')
        self.assertNotIn('98,765', self.heat().content.decode())

    @override_settings(ANALYTICS_CACHE_SECONDS=300)
    def test_it_costs_one_data_query_and_a_repeat_costs_none(self):
        self.heat()                                                         # (warms the session and cache)
        cache.clear()
        with CaptureQueriesContext(connection) as first:
            self.heat()
        expense_queries = [q for q in first.captured_queries if 'expenses_expense' in q['sql'] and 'GROUP BY' in q['sql']]
        self.assertEqual(len(expense_queries), 1)
        with CaptureQueriesContext(connection) as again:
            self.heat()
        self.assertEqual([q['sql'] for q in again.captured_queries if 'GROUP BY' in q['sql']], [])

    def test_a_new_expense_shows_up_on_the_next_visit(self):
        self.heat()
        self.assertNotIn('₹5,555', self.heat().content.decode())
        # saving an expense bumps the analytics version, exactly as it does for the tabs
        self.expense(5555, datetime.date(YEAR, 9, 9))
        cache.delete(f'analytics_version_{self.user.id}')
        self.assertIn('₹5,555', self.heat().content.decode())

    def test_a_failure_shows_a_small_note_and_not_an_error_page(self):
        from unittest import mock
        with mock.patch('expenses.analytics.heatmap.build', side_effect=RuntimeError('boom')):
            response = self.heat()
        self.assertEqual(response.status_code, 200)
        self.assertIn("Couldn&#x27;t load this", response.content.decode().replace("'", '&#x27;'))

    def test_it_needs_a_signed_in_user(self):
        self.client.logout()
        self.assertEqual(self.heat().status_code, 302)

    def test_it_is_translated_into_hindi(self):
        UserProfile.objects.filter(user=self.user).update(language='hi')
        html = self.client.get(reverse(URL), {'year': YEAR}, HTTP_ACCEPT_LANGUAGE='hi').content.decode()
        self.assertIn('दिन', html)
        self.assertNotIn('Days with spending', html)

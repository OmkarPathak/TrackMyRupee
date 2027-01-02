"""The Simple dashboard: who gets it, the figure it is built around (what is safe to spend today), every block on the page,
that it links to everything the sidebar does, and that it makes only a handful of queries."""
import pathlib
import re
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from expenses import dashboard_simple as simple
from expenses.models import UserProfile
from expenses.budget_page import build_budget_page
from expenses.budget_cycle import current_budget_month
from expenses.budget_writes import EVERY_MONTH, set_limit
from expenses.greetings import openings
from expenses.models import (Account, Category, Expense, Income, RecurringTransaction, SavingsGoal, Transfer,
                             UserProfile)
from expenses.views.dashboard_simple import wants_simple

D = Decimal


def today():
    return timezone.localdate()


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('simple', 'simple@example.com', 'pw', first_name='Riya')
        UserProfile.objects.filter(user=self.user).update(
            has_seen_tutorial=True, consent_granted=True, app_tour_pending=False, tier='PRO', dashboard_view='SIMPLE', currency='₹')
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')

    def budget(self, amount, name='Food'):
        category, _ = Category.objects.get_or_create(user=self.user, name=name)
        set_limit(self.user, category, current_budget_month(self.user, today()), D(amount), EVERY_MONTH)

    def spend(self, amount, description='Lunch', category='Food', days_ago=0):
        return Expense.objects.create(user=self.user, account=self.bank, date=today() - timedelta(days=days_ago), amount=D(amount),
                                      base_amount=D(amount), currency='₹', description=description, category=category)

    def earn(self, amount, description='Salary', days_ago=0):
        return Income.objects.create(user=self.user, account=self.bank, date=today() - timedelta(days=days_ago), amount=D(amount),
                                     base_amount=D(amount), currency='₹', source='Salary', source_type='Salary', description=description)

    def schedule(self, description, amount, days_ahead, kind='EXPENSE', active=True):
        due = today() + timedelta(days=days_ahead)
        return RecurringTransaction.objects.create(
            user=self.user, description=description, amount=D(amount), base_amount=D(amount), currency='₹', account=self.bank,
            transaction_type=kind, category='Bills', source='Salary' if kind == 'INCOME' else '', frequency='MONTHLY',
            start_date=due, next_due_date=due, is_active=active)

    def cycle(self, elapsed=10, total=30):
        """A cycle in which today is day `elapsed` of `total`."""
        start = today() - timedelta(days=elapsed - 1)
        return start, start + timedelta(days=total - 1)

    def page(self, **params):
        return self.client.get(reverse('home'), params)


class DispatchTests(Base):
    def test_someone_on_simple_gets_the_simple_page(self):
        self.assertTemplateUsed(self.page(), 'expenses/dashboard_simple.html')

    def test_someone_on_detailed_gets_the_detailed_page(self):
        UserProfile.objects.filter(user=self.user).update(dashboard_view='DETAILED')
        response = self.page()
        self.assertTemplateUsed(response, 'home.html')
        self.assertTemplateNotUsed(response, 'expenses/dashboard_simple.html')

    def test_a_link_that_carries_detailed_filters_shows_the_detailed_page_for_that_visit(self):
        for params in ({'time_period': 'last_month'}, {'year': '2026'}, {'category': 'Food'}):
            response = self.page(**params)
            self.assertTemplateUsed(response, 'home.html')
        self.assertTemplateUsed(self.page(), 'expenses/dashboard_simple.html')      # and the next plain visit is Simple again

    def test_the_simple_page_links_to_the_detailed_one_for_that_visit_only(self):
        html = self.page().content.decode()
        link = f'href="{reverse("home")}?view=detailed"'
        self.assertIn('id="simple-hero-detailed-link"', html)
        self.assertLess(html.index('id="tour-hero-card"'), html.index('id="simple-hero-detailed-link"'))    # in the main card
        self.assertGreaterEqual(html.count(link), 2)                     # the card's icon and the line at the foot
        response = self.page(view='detailed')
        self.assertTemplateUsed(response, 'home.html')
        self.assertEqual(UserProfile.objects.get(user=self.user).dashboard_view, 'SIMPLE')     # the setting is untouched
        self.assertTemplateUsed(self.page(), 'expenses/dashboard_simple.html')

    def test_the_app_tour_parameter_does_not_count_as_a_filter(self):
        self.assertTemplateUsed(self.page(tour='true'), 'expenses/dashboard_simple.html')

    def test_the_demo_account_stays_on_the_detailed_page(self):
        with patch('sys.stdout'):
            call_command('setup_demo_user')
        demo = User.objects.get(username='demo')
        request = type('R', (), {'user': demo, 'GET': {}})()
        self.assertFalse(wants_simple(request))

    def test_switching_in_settings_changes_what_dashboard_shows(self):
        self.client.post(reverse('dashboard-view'), {'dashboard_view': 'DETAILED'})
        self.assertTemplateUsed(self.page(), 'home.html')
        self.client.post(reverse('dashboard-view'), {'dashboard_view': 'SIMPLE'})
        self.assertTemplateUsed(self.page(), 'expenses/dashboard_simple.html')


class SafeToSpendTests(Base):
    def figure(self, spent, elapsed=10, total=30):
        return simple.safe_to_spend(self.user, today(), spent=D(spent), cycle=self.cycle(elapsed, total))

    def test_without_a_budget_there_is_nothing_to_measure_against(self):
        result = self.figure(500)
        self.assertEqual((result['status'], result['safe_today']), ('no_budget', 0))

    def test_what_is_left_is_spread_over_the_days_left(self):
        self.budget(30000)
        result = self.figure(9000)                    # day 10 of 30: 21 days left including today
        self.assertEqual((result['left'], result['days_left'], result['safe_today']), (D('21000'), 21, D('1000')))

    def test_on_track_when_spending_is_at_or_under_an_even_pace(self):
        self.budget(30000)
        self.assertEqual(self.figure(9000)['status'], 'on_track')          # an even pace would be 10,000

    def test_a_little_ahead_when_spending_runs_well_past_an_even_pace(self):
        self.budget(30000)
        self.assertEqual(self.figure(14000)['status'], 'ahead')            # 10,000 even + 5% of the budget (1,500) = 11,500

    def test_just_past_an_even_pace_is_still_on_track(self):
        self.budget(30000)
        self.assertEqual(self.figure(11000)['status'], 'on_track')

    def test_over_budget_shows_how_much_and_nothing_left_to_spend(self):
        self.budget(30000)
        result = self.figure(32500)
        self.assertEqual((result['status'], result['over_by'], result['safe_today'], result['left']), ('over', D('2500'), 0, 0))

    def test_exactly_on_the_budget_is_over(self):
        self.budget(30000)
        self.assertEqual(self.figure(30000)['status'], 'over')

    def test_the_figure_is_rounded_down_never_up(self):
        self.budget(1000)
        result = self.figure(0, elapsed=1, total=30)                       # 1000 / 30 days = 33.33
        self.assertEqual(result['safe_today'], D('33'))

    def test_on_the_last_day_it_is_all_that_is_left(self):
        self.budget(30000)
        result = self.figure(25000, elapsed=30, total=30)
        self.assertEqual((result['days_left'], result['safe_today']), (1, D('5000')))

    def test_the_bar_numbers(self):
        self.budget(30000)
        result = self.figure(15000)
        self.assertEqual((result['used_percent'], result['pace_percent']), (50.0, 33.3))

    def test_the_bar_never_runs_past_full(self):
        self.budget(1000)
        self.assertEqual(self.figure(5000)['used_percent'], 100.0)

    def test_the_budget_counts_only_the_categories_the_plan_allows(self):
        for i in range(7):                                                  # set on a plan that allows them all ...
            self.budget(1000, name=f'Cat{i}')
        UserProfile.objects.filter(user=self.user).update(tier='FREE')       # ... then on Free, which budgets 5 categories
        self.user = User.objects.get(pk=self.user.pk)
        total = simple.safe_to_spend(self.user, today(), spent=D('0'), cycle=self.cycle())['budget']
        # A new account has three default categories (no limits) and the plan budgets the first five by id, so only the
        # first two of the seven budgets below count.
        self.assertEqual(total, D('2000'))

    def test_the_cycle_follows_the_salary_day(self):
        UserProfile.objects.filter(user=self.user).update(salary_date=15)
        self.user = User.objects.get(pk=self.user.pk)
        start, end = simple.cycle_of(self.user, today())
        self.assertLessEqual(start, today())
        self.assertGreaterEqual(end, today())
        self.assertEqual(start.day, 15 if today().day >= 15 else start.day)


class FiguresTests(Base):
    def test_totals_are_the_detailed_dashboards_own_figures(self):
        from expenses.savings import savings_for_period

        self.earn(50000)
        self.spend(1200)
        start, end = simple.cycle_of(self.user, today())
        totals = simple.month_totals(self.user, start, end)
        expected = savings_for_period(self.user, start, end)
        self.assertEqual((totals['income'], totals['spent'], totals['saved']), (expected.income, expected.spending, expected.savings))
        self.assertEqual(totals['rate'], int(expected.rate_rounded(0)))

    def test_no_rate_without_income(self):
        start, end = simple.cycle_of(self.user, today())
        self.assertIsNone(simple.month_totals(self.user, start, end)['rate'])


class ComingUpTests(Base):
    def test_the_next_scheduled_entries_come_soonest_first(self):
        self.schedule('Rent', 25000, 3)
        self.schedule('Netflix', 649, 1)
        self.schedule('Car EMI', 17000, 2)
        items = simple.coming_up(self.user, today())
        self.assertEqual([i['description'] for i in items], ['Netflix', 'Car EMI', 'Rent'])

    def test_only_the_next_week(self):
        self.schedule('Soon', 100, 6)
        self.schedule('Later', 100, 20)
        self.assertEqual([i['description'] for i in simple.coming_up(self.user, today())], ['Soon'])

    def test_at_most_four(self):
        for n in range(6):
            self.schedule(f'Bill {n}', 100, 1)
        self.assertEqual(len(simple.coming_up(self.user, today())), 4)

    def test_expected_income_is_marked_as_coming_in(self):
        self.schedule('Salary', 90000, 2, kind='INCOME')
        (item,) = simple.coming_up(self.user, today())
        self.assertEqual(item['kind'], 'in')

    def test_a_switched_off_schedule_is_not_listed(self):
        self.schedule('Old gym', 500, 1, active=False)
        self.assertEqual(simple.coming_up(self.user, today()), [])

    def test_someone_elses_schedules_are_not_listed(self):
        other = User.objects.create_user('other', 'o@example.com', 'pw')
        account = Account.objects.create(user=other, name='X', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')
        RecurringTransaction.objects.create(user=other, description='Theirs', amount=D('1'), base_amount=D('1'), currency='₹', account=account,
                                            transaction_type='EXPENSE', category='Bills', frequency='MONTHLY',
                                            start_date=today() + timedelta(days=1), next_due_date=today() + timedelta(days=1))
        self.assertEqual(simple.coming_up(self.user, today()), [])


class RecentTests(Base):
    def test_expenses_income_and_transfers_are_mixed_newest_first(self):
        savings = Account.objects.create(user=self.user, name='Savings', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')
        self.spend(100, 'Oldest', days_ago=3)
        self.earn(5000, 'Salary', days_ago=2)
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=savings, amount=D('700'), date=today() - timedelta(days=1))
        self.spend(250, 'Newest', days_ago=0)
        rows = simple.recent_transactions(self.user)
        self.assertEqual([r['kind'] for r in rows], ['expense', 'transfer', 'income', 'expense'])
        self.assertEqual(rows[0]['description'], 'Newest')

    def test_at_most_four(self):
        for n in range(7):
            self.spend(10 + n, f'Item {n}', days_ago=n)
        self.assertEqual(len(simple.recent_transactions(self.user)), 4)

    def test_nothing_yet(self):
        self.assertEqual(simple.recent_transactions(self.user), [])

    def test_someone_elses_transactions_are_not_listed(self):
        other = User.objects.create_user('other2', 'o2@example.com', 'pw')
        account = Account.objects.create(user=other, name='X', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')
        Expense.objects.create(user=other, account=account, date=today(), amount=D('5'), base_amount=D('5'), currency='₹', category='Food', description='Theirs')
        self.assertEqual(simple.recent_transactions(self.user), [])


class GoalsTests(Base):
    def goal(self, name, current, target=1000, **extra):
        return SavingsGoal.objects.create(user=self.user, name=name, current_amount=D(current), target_amount=D(target), currency='₹', **extra)

    def test_the_two_closest_to_done(self):
        self.goal('Far', 100)
        self.goal('Close', 900)
        self.goal('Middle', 500)
        self.assertEqual([g.name for g in simple.top_goals(self.user)], ['Close', 'Middle'])

    def test_a_finished_goal_is_not_listed(self):
        self.goal('Done', 1000)
        self.goal('Open', 10)
        self.assertEqual([g.name for g in simple.top_goals(self.user)], ['Open'])


class SparklineTests(TestCase):
    def test_a_line_through_the_values_oldest_first(self):
        points = simple.sparkline_points([10, 20, 15], width=100, height=40, pad=0)
        self.assertEqual(points, '0.0,40.0 50.0,0.0 100.0,20.0')

    def test_a_rising_line_ends_higher_on_the_screen(self):
        ys = [float(p.split(',')[1]) for p in simple.sparkline_points([1, 2, 3, 4]).split()]
        self.assertEqual(ys, sorted(ys, reverse=True))

    def test_one_value_or_none_draws_nothing(self):
        self.assertEqual(simple.sparkline_points([5]), '')
        self.assertEqual(simple.sparkline_points([]), '')

    def test_a_flat_line_does_not_divide_by_zero(self):
        self.assertTrue(simple.sparkline_points([7, 7, 7]))


class PageTests(Base):
    def test_the_figure_the_page_is_built_around(self):
        self.budget(30000)
        self.spend(900)
        html = self.page().content.decode()
        self.assertIn('Safe to spend today', html)
        self.assertRegex(html, r'left of your')
        self.assertIn('id="tour-hero-card"', html)

    def test_every_block_is_there(self):
        self.spend(100)
        self.schedule('Rent', 100, 3)
        html = self.page().content.decode()
        for block in ('id="simple-coming-up"', 'id="simple-recent"', 'id="bento-card-networth"', 'id="simple-goals"',
                      'id="simple-switch-nudge"', 'sdx-links'):
            self.assertIn(block, html, block)

    def test_the_page_does_not_have_the_detailed_pages_charts(self):
        html = self.page().content.decode()
        for chart in ('trendChart', 'categoryChart', 'paymentChart', 'projectionChart'):
            self.assertNotIn(chart, html)

    def test_with_no_budget_it_asks_for_one(self):
        self.spend(100)
        html = self.page().content.decode()
        self.assertIn('Spent this month', html)
        self.assertIn(reverse('budget'), html)

    def test_over_budget_is_said_calmly_without_a_red_warning(self):
        self.budget(1000)
        self.spend(1500)
        html = self.page().content.decode()
        hero = html.split('id="tour-hero-card"')[1].split('</section>')[0]
        self.assertIn('Over budget this month', hero)
        self.assertIn('₹500 over', hero)             # how far over, not a percentage
        self.assertIn('Keep new spending to essentials', hero)
        self.assertNotIn('sdx-chip-warn', hero)      # the chip would only repeat it
        self.assertNotIn('danger', hero)

    def test_the_hero_amounts_follow_the_lakh_rule_of_the_tiles(self):
        self.budget(300000)
        self.spend(125450)
        hero = self.page().content.decode().split('id="tour-hero-card"')[1].split('</section>')[0]
        self.assertIn('₹1.25L', hero)
        self.assertNotIn('125,450', hero)

    def test_a_new_account_is_invited_to_add_a_first_expense(self):
        html = self.page().content.decode()
        self.assertIn('id="hero-expense-btn"', html)
        self.assertIn(reverse('expense-create'), html)

    def test_the_net_worth_card_loads_after_the_page(self):
        html = self.page().content.decode()
        self.assertIn(f'hx-get="{reverse("dashboard-simple-networth")}"', html)

    def test_a_locked_net_worth_offers_the_upgrade_instead(self):
        with patch.object(UserProfile, 'has_net_worth_access', new=False):
            html = self.page().content.decode()
        self.assertIn('Unlock Net Worth', html)
        self.assertNotIn(reverse('dashboard-simple-networth'), html)

    def test_goals_show_and_an_empty_list_invites_one(self):
        self.assertIn(reverse('goal-create'), self.page().content.decode())
        SavingsGoal.objects.create(user=self.user, name='Goa trip', target_amount=D('1000'), current_amount=D('620'), currency='₹')
        self.assertIn('Goa trip', self.page().content.decode())

    def test_coming_up_and_recent_show_what_there_is(self):
        self.schedule('Rent', 25000, 2)
        self.spend(198, 'Lunch')
        html = self.page().content.decode()
        self.assertIn('Rent', html)
        self.assertIn('Lunch', html)

    def test_the_nudge_leads_to_the_dashboard_setting_without_switching_anything(self):
        html = self.page().content.decode()
        self.assertIn(reverse('profile-settings') + '#dashboard-view-setting', html)
        self.assertEqual(UserProfile.objects.get(user=self.user).dashboard_view, 'SIMPLE')

    def test_the_one_insight_is_asked_for_when_insights_are_on(self):
        with patch('expenses.insights.context_processors.is_engine_on', return_value=True):
            html = self.page().content.decode()
        self.assertIn('id="simple-insight"', html)
        self.assertIn('surface=dashboard&strip=1&limit=1', html)

    def test_there_is_no_insight_slot_when_insights_are_off(self):
        with patch('expenses.insights.context_processors.is_engine_on', return_value=False):
            self.assertNotIn('id="simple-insight"', self.page().content.decode())

    def test_the_tour_assets_load_only_when_the_tour_will_start(self):
        self.assertNotIn('tutorial.js', self.page().content.decode())
        UserProfile.objects.filter(user=self.user).update(app_tour_pending=True)
        self.assertNotIn('tutorial.js', self.page().content.decode())        # offered, never started by itself
        self.assertIn('id="tour-offer"', self.page().content.decode())
        self.assertIn('tutorial.js', self.client.get(reverse('home') + '?tour=true').content.decode())

    def test_an_unfinished_setup_is_shown_with_what_is_next(self):
        UserProfile.objects.filter(user=self.user).update(onboarding_completed_at=timezone.now())
        html = self.page().content.decode()
        self.assertIn('id="setup-card"', html)
        self.assertIn('Finish setting up', html)

    def test_a_dismissed_setup_is_not_shown(self):
        UserProfile.objects.filter(user=self.user).update(onboarding_completed_at=timezone.now(), dismissed_onboarding_checklist=True)
        self.assertNotIn('id="setup-card"', self.page().content.decode())

    def test_a_signed_out_visitor_is_sent_to_sign_in(self):
        self.client.logout()
        self.assertEqual(self.page().status_code, 302)


@override_settings(FAMILY_ENABLED=True)
class LinksTests(Base):
    def test_every_page_the_sidebar_links_to_is_one_tap_away(self):
        sidebar = pathlib.Path('templates/components/sidebar.html').read_text()
        names = set(re.findall(r'''href="\{% url '([\w-]+)' %\}"\s+(?:id="[\w-]+"\s+)?class="nav-link''', sidebar))
        names.discard('home')                       # the page itself
        self.assertGreaterEqual(len(names), 12)      # the pattern found the sidebar's pages
        html = self.page().content.decode()
        missing = sorted(n for n in names if f'href="{reverse(n)}"' not in html)
        self.assertEqual(missing, [], 'in the sidebar but not on the Simple dashboard')

    def test_loans_follow_the_plan_like_the_sidebar(self):
        self.assertIn(f'href="{reverse("loan-list")}"', self.page().content.decode())
        UserProfile.objects.filter(user=self.user).update(tier='FREE')
        self.assertNotIn(f'href="{reverse("loan-list")}"', self.page().content.decode())


class NetWorthFragmentTests(Base):
    def test_it_shows_the_figure_and_how_far_it_moved(self):
        self.earn(100000)
        html = self.client.get(reverse('dashboard-simple-networth')).content.decode()
        self.assertIn('Net worth', html)
        self.assertIn('since last month', html)
        self.assertIn('sdx-nw-number', html)

    def test_it_reads_the_same_cached_card_as_the_detailed_dashboard(self):
        from expenses.views.dashboard_networth import networth_cache_key

        cache.set(networth_cache_key(self.user.pk), {
            'net_worth': D('1234567'), 'net_worth_moved': D('-5000'), 'net_worth_moved_percent': D('-1'),
            'net_worth_trend': [1.0, 2.0, 3.0, 9.0, 9.0, 9.0], 'forecast_index_start': 3, 'currency_symbol': '₹',
            'language': 'en'}, 60)
        html = self.client.get(reverse('dashboard-simple-networth')).content.decode()
        self.assertIn('₹12.35L', html)                 # the cached figure, not a new calculation
        self.assertIn('sdx-warn', html)               # it fell, so it is said in the quieter amber
        self.assertIn('polyline', html)

    def test_the_line_uses_the_history_only_not_the_forecast(self):
        from expenses.views.dashboard_networth import networth_cache_key

        cache.set(networth_cache_key(self.user.pk), {
            'net_worth': D('100'), 'net_worth_moved': D('1'), 'net_worth_moved_percent': D('1'),
            'net_worth_trend': [1.0, 2.0, 3.0, 50.0, 60.0], 'forecast_index_start': 3, 'currency_symbol': '₹', 'language': 'en'}, 60)
        html = self.client.get(reverse('dashboard-simple-networth')).content.decode()
        points = re.search(r'points="([^"]+)"', html).group(1).split()
        self.assertEqual(len(points), 3)

    def test_only_a_signed_in_get_is_answered(self):
        self.assertEqual(self.client.post(reverse('dashboard-simple-networth')).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('dashboard-simple-networth')).status_code, 302)


class InsightLimitTests(Base):
    def ask(self, **params):
        with patch('expenses.insights.views.is_engine_on', return_value=True), \
                patch('expenses.insights.views.engine.needs_refresh', return_value=False), \
                patch('expenses.insights.views.engine.generate', return_value=[]) as generate:
            self.client.get(reverse('insights-panel'), dict(surface='dashboard', strip='1', **params))
        return generate.call_args.kwargs['limit']

    def test_a_page_can_ask_for_fewer(self):
        self.assertEqual(self.ask(limit='1'), 1)

    def test_nothing_asked_means_the_usual_number(self):
        self.assertIsNone(self.ask())

    def test_too_many_is_held_to_five(self):
        self.assertEqual(self.ask(limit='99'), 5)

    def test_nonsense_means_the_usual_number(self):
        self.assertIsNone(self.ask(limit='lots'))

    def test_zero_or_negative_is_at_least_one(self):
        self.assertEqual(self.ask(limit='0'), 1)
        self.assertEqual(self.ask(limit='-4'), 1)


class WeightTests(Base):
    def test_the_page_makes_only_a_handful_of_queries(self):
        for n in range(6):
            self.spend(100 + n, f'Item {n}', days_ago=n)
        self.budget(20000)
        self.schedule('Rent', 25000, 2)
        self.page()                                                        # warm the per-process caches
        with CaptureQueriesContext(connection) as queries:
            response = self.page()
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 60, f'{len(queries)} queries')


class StyleTests(TestCase):
    def test_the_stylesheet_uses_only_theme_variables_and_colours_the_detailed_dashboard_already_uses(self):
        css = pathlib.Path('static/css/dashboard_simple.css').read_text()
        self.assertEqual(set(re.findall(r'#[0-9a-fA-F]{3,8}', css)), {'#0F7657', '#1e1e2d', '#4cc9a0'})
        for rgba in re.findall(r'rgba\(([^)]*)\)', css):
            self.assertTrue(rgba.startswith(('var(--bs-', 'var(--brand', '0, 0, 0', '255, 255, 255')), rgba)

    def test_dark_mode_is_handled_for_the_surfaces_that_have_a_fixed_colour(self):
        css = pathlib.Path('static/css/dashboard_simple.css').read_text()
        self.assertIn('[data-bs-theme="dark"] .sdx-card', css)
        self.assertIn('[data-bs-theme="dark"] .sdx-chip-link', css)
        self.assertIn('[data-bs-theme="dark"] .sdx-stats', css)

    def test_the_three_totals_look_like_the_other_cards(self):
        css = pathlib.Path('static/css/dashboard_simple.css').read_text()
        stat = css.split('.sdx-stats {')[1].split('}')[0]           # one card holds the three
        card = css.split('.sdx-card {')[1].split('}')[0]
        for rule in ('background-color: var(--color-surface', 'border: 1px solid var(--border-color', 'border-radius: var(--r-lg)', 'box-shadow'):
            self.assertIn(rule, stat)
            self.assertIn(rule, card)
        self.assertIn('[data-bs-theme="dark"] { --sdx-green: var(--brand-lift, #4cc9a0); }', css)         # one green for text, lighter on dark
        self.assertIn('.sdx-link { font-size: 0.78rem; color: var(--sdx-green)', css)


class CalendarStripTests(Base):
    """The week card under the figures. The days themselves are read from the Calendar page by static/js/day_log.js."""

    def test_it_comes_after_the_figures_and_before_the_other_cards(self):
        self.earn(100000)
        html = self.page().content.decode()
        order = [html.index(m) for m in ('id="tour-hero-card"', 'class="sdx-stats"', 'id="simple-calendar"', 'id="simple-recent"')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(html.count('class="sdx-stats"'), 1)

    def test_figures_moved_down_keep_their_place(self):
        self.earn(100000)
        profile = self.user.profile
        profile.simple_layout = {'blocks': [{'id': 'recent', 'on': True}, {'id': 'stats', 'on': True}]}
        profile.save()
        html = self.page().content.decode()
        order = [html.index(m) for m in ('id="tour-hero-card"', 'id="simple-calendar"', 'id="simple-recent"', 'class="sdx-stats"')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(html.count('class="sdx-stats"'), 1)

    def test_an_empty_account_is_not_asked_about_blank_days(self):
        html = self.page().content.decode()
        self.assertNotIn('id="simple-calendar"', html)
        self.assertEqual(html.count('class="sdx-stats"'), 1)

    def test_the_calendar_gives_each_day_its_numbers_for_the_script(self):
        self.spend(250)
        html = self.client.get(reverse('calendar'), HTTP_HX_REQUEST='true').content.decode()
        self.assertRegex(html, r'data-count="1"[^>]*data-expense="250(\.0+)?" data-expense-count="1"')


class GreetingTests(Base):
    """A phone has no top bar, so the page itself greets the person and holds the way to their notifications."""

    def test_the_greeting_and_the_bell_are_on_the_page_for_a_phone(self):
        page = self.page()
        html = page.content.decode()
        self.assertEqual(page.context['greeting_user_name'], 'Riya')
        greeting = page.context['greeting_before'] + 'Riya' + page.context['greeting_after']
        self.assertIn(greeting, [words % {'name': 'Riya'} for part in ('morning', 'afternoon', 'evening', 'night') for words in openings(part)])
        self.assertIn(f'class="sdx-greeting d-lg-none">{greeting}</p>', html)
        bell = html[html.index('id="simple-bell"'):html.index('</a>', html.index('id="simple-bell"'))]
        self.assertIn(f'href="{reverse("notification-list")}"', bell)

    def test_the_count_shows_only_when_something_is_unread(self):
        from expenses.models import Notification
        Notification.objects.filter(user=self.user).delete()
        self.assertNotIn('sdx-bell-count', self.page().content.decode())
        Notification.objects.create(user=self.user, title='Rent is due', message='Tomorrow')
        cache.clear()
        self.assertRegex(self.page().content.decode(), r'sdx-bell-count" aria-hidden="true">1<')


class SafeToSpendMatchesTheBudgetPageTests(TestCase):
    """Spending in a category without a limit is not taken off the budget, here as on the Budget page."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('same-figure', password='pw')
        UserProfile.objects.get_or_create(user=self.user)
        food = Category.objects.create(user=self.user, name='Rations')
        set_limit(self.user, food, current_budget_month(self.user, today()), D(49000), EVERY_MONTH)
        for category, amount in (('Rations', 46158), ('Gifts', 1223)):
            Expense.objects.create(user=self.user, category=category, amount=D(amount), date=today(), description='x')

    def test_the_two_pages_agree(self):
        data = simple.build(self.user, today())
        page = build_budget_page(self.user, current_budget_month(self.user, today()), today())
        hero = data['hero']
        self.assertEqual((hero['spent'], hero['unbudgeted'], hero['left']), (D(46158), D(1223), D(2842)))
        self.assertEqual(data['totals']['spent'], D(47381))                     # the Spent tile still says all of it
        self.assertEqual(float(hero['spent']), page['spent'])
        self.assertEqual(hero['safe_today'], int(page['safe_to_spend_per_day']))
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True)
        self.client.force_login(User.objects.get(pk=self.user.pk))
        self.assertContains(self.client.get(reverse('budget')), f'class="bdx-amount" data-roll="safe">₹{int(hero["safe_today"]):,}<')

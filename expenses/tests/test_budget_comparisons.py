"""Every screen that compares spending with the budget counts only categories with a limit, as the Budget page does."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.analytics import spending
from expenses.budget_cycle import current_budget_month, user_budget_range
from expenses.budget_page import build_budget_page
from expenses.budget_writes import EVERY_MONTH, THIS_MONTH, set_limit
from expenses.models import Category, Expense, UserProfile


class BudgetComparisonTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('pace', password='pw')
        UserProfile.objects.get_or_create(user=self.user)
        UserProfile.objects.filter(user=self.user).update(
            has_seen_tutorial=True, app_tour_pending=False, consent_granted=True, tier='PRO',
            subscription_end_date=timezone.now() + timedelta(days=30))

    def seed(self, salary_day):
        today = timezone.localdate()
        UserProfile.objects.filter(user=self.user).update(salary_date=salary_day)
        user = User.objects.get(pk=self.user.pk)
        food, _ = Category.objects.get_or_create(user=user, name='Rations')
        month = current_budget_month(user, today)
        set_limit(user, food, month, Decimal(49000), EVERY_MONTH)
        start, _end = user_budget_range(user, month)
        for category, amount in (('Rations', 46158), ('Gifts', 1223)):
            Expense.objects.create(user=user, category=category, amount=Decimal(amount),
                                   date=max(start, today - timedelta(days=1)), description='x')
        self.client.force_login(user)
        return user, build_budget_page(user, month, today)

    def chart(self, query=''):
        seen, real = [], spending.cumulative_chart

        def spy(page):
            seen.append(real(page))
            return seen[-1]

        with patch.object(spending, 'cumulative_chart', spy):
            self.client.get(reverse('analytics') + '?time_period=this_month' + query)
        return seen[-1]

    def check(self, salary_day):
        _user, page = self.seed(salary_day)
        self.assertEqual((page['spent'], page['unbudgeted_spent']), (46158.0, 1223.0))

        response = self.client.get(reverse('home') + '?view=detailed')
        pace = response.context['salary_breakdown']['spending_pace']
        self.assertEqual((pace['spent'], pace['unbudgeted']), (46158.0, 1223.0))
        self.assertEqual(pace['spent_percent'], page['percent'])
        self.assertEqual(pace['budget_diff'], round(page['pace_delta'], 0))
        self.assertContains(response, 'Not in budget: ₹1,223')

        chart = self.chart()
        self.assertEqual(chart['budget_total'], '₹49,000')
        self.assertEqual(chart['split'], {'counted': '₹46,158', 'outside': '₹1,223'})
        self.assertEqual(chart['counted'][-1], 46158.0)
        self.assertEqual(chart['current'][-1], 47381.0)          # total spending is still shown as it is

    def test_calendar_month(self):
        self.check(1)

    def test_salary_cycle(self):
        self.check(20)

    def test_a_salary_cycle_reads_the_limits_of_the_month_it_belongs_to(self):
        user, page = self.seed(20)
        first_day_month = user_budget_range(user, current_budget_month(user, timezone.localdate()))[0].replace(day=1)
        month = current_budget_month(user, timezone.localdate())
        self.assertNotEqual(month, first_day_month)
        set_limit(user, Category.objects.get(user=user, name='Rations'), first_day_month, Decimal(1000), THIS_MONTH)
        cache.clear()
        self.assertEqual(self.chart()['budget_total'], '₹49,000')

    def test_nothing_outside_the_budget_adds_nothing(self):
        self.seed(1)
        Expense.objects.filter(user=self.user, category='Gifts').delete()
        cache.clear()
        chart = self.chart()
        self.assertIsNone(chart['split'])
        self.assertIsNone(chart['counted'])
        self.assertNotContains(self.client.get(reverse('home') + '?view=detailed'), 'Not in budget')

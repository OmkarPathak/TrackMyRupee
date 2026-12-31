"""Admin: what people use, and what those who stay did in their first week."""
from datetime import datetime, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from expenses.admin_usage import what_people_use
from expenses.models import Account, Expense, SavingsGoal

NOW = timezone.make_aware(datetime(2026, 12, 30, 12, 0))


def ago(days):
    return NOW - timedelta(days=days)


class UsageTests(TestCase):
    def setUp(self):
        cache.clear()

    def person(self, name, joined, opened=None, entries=(), goals=()):
        user = User.objects.create_user(name, password='x')
        User.objects.filter(pk=user.pk).update(date_joined=ago(joined), last_login=None if opened is None else ago(opened))
        Account.objects.filter(user=user).update(created_at=ago(joined))
        for days in entries:
            made = Expense.objects.create(user=user, category='Food', amount=Decimal('10'), date=ago(days).date(), description='Lunch')
            Expense.objects.filter(pk=made.pk).update(created_at=ago(days))
        for days in goals:
            made = SavingsGoal.objects.create(user=user, name='Trip', target_amount=100)
            SavingsGoal.objects.filter(pk=made.pk).update(created_at=ago(days))
        return user

    def row(self, found, label, period=0):
        return next(r for r in found['periods'][period]['rows'] if r['label'] == label)

    def test_nobody_yet(self):
        found = what_people_use(NOW)
        self.assertEqual((found['periods'][0]['people'], found['best']), (0, None))

    def test_people_and_another_day(self):
        self.person('a', 60, entries=[1, 2])
        self.person('b', 60, entries=[1, 1.01, 40])             # one day this month, another last month
        self.person('demo', 60, entries=[1])
        found = what_people_use(NOW)
        self.assertEqual([p['label'] for p in found['periods']][:2] + [found['periods'][-1]['label']], ['December 2026', 'November 2026', 'All of 2026'])
        self.assertEqual({k: self.row(found, 'Added an expense')[k] for k in ('people', 'again')}, {'people': 2, 'again': 50})
        self.assertEqual({k: self.row(found, 'Added an expense', -1)[k] for k in ('people', 'again')}, {'people': 2, 'again': 100})
        self.assertEqual(self.row(found, 'Added an account')['people'], 0)      # (the one the app makes)

    def test_the_first_week_of_those_who_stayed(self):
        for n in range(10):
            self.person(f'stay{n}', 100, opened=5, goals=[98] if n < 6 else [50])
            self.person(f'stop{n}', 100, opened=95, goals=[98] if n < 1 else [])
        self.person('new', 5, opened=1, goals=[4])              # too early to say
        found = what_people_use(NOW)
        self.assertEqual((found['stayed'], found['stopped']), (10, 10))
        self.assertEqual(found['best'], {'label': 'Goals', 'stayed': 60, 'stopped': 10})

    def test_the_page(self):
        admin = User.objects.create_superuser('boss', 'boss@example.com', 'x')
        self.person('a', 60, entries=[1])
        self.client.force_login(admin)
        page = self.client.get(reverse('admin:auth_user_usage'))
        self.assertContains(page, 'What people use')
        self.assertContains(page, 'Too early to say')
        self.assertEqual(self.client.get(reverse('admin:auth_user_usage'), {'period': 'nonsense'}).status_code, 200)
        self.client.force_login(User.objects.get(username='a'))
        self.assertEqual(self.client.get(reverse('admin:auth_user_usage')).status_code, 302)

    def test_the_same_queries_however_many_people(self):
        def queries():
            with CaptureQueriesContext(connection) as found:
                what_people_use(NOW)
            return len(found)
        self.person('a', 60, entries=[1])
        few = queries()
        for n in range(5):
            self.person(f'p{n}', 60, entries=[1, 2], goals=[3])
        self.assertEqual(queries(), few)

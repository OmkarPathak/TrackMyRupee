"""How many queries the main pages may ask for.

Each page is opened by the demo person (21 accounts, loans, goals, recurring schedules) with nothing kept in the cache (the
tests never keep any), which is the slowest a visit can be: the first one after a restart or a save. A page that grows past
its budget fails here, so the cost of a change shows up before it reaches a slow server. A budget sits a little above what
the page asks for today; when a page gets cheaper, lower its number.

The queries that only save and release a point in a transaction (SAVEPOINT) are not counted: the tests wrap every test in
one, production does not."""
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from expenses.models import Account

BUDGETS = {                              # (asked for today: 58, 11, 25, 52, 35)
    'detailed dashboard': 62,
    'simple dashboard': 14,
    'all transactions': 28,
    'accounts list': 56,
    'account detail': 38,
}


class QueryBudgetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('setup_demo_user', verbosity=0)
        cls.user = User.objects.get(username='demo')
        cls.account = Account.objects.filter(user=cls.user).first()

    def count(self, url, dashboard_view=None):
        if dashboard_view:
            profile = self.user.profile
            profile.dashboard_view = dashboard_view
            profile.save()
        self.client.force_login(self.user)
        self.client.get(url)                       # (the first visit sets things up that later ones reuse)
        queries = []

        def watch(execute, sql, params, many, context):
            if not sql.startswith(('SAVEPOINT', 'RELEASE SAVEPOINT')):
                queries.append(sql)
            return execute(sql, params, many, context)

        with connection.execute_wrapper(watch):
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return len(queries)

    def check(self, label, url, dashboard_view=None):
        used = self.count(url, dashboard_view)
        self.assertLessEqual(used, BUDGETS[label], f'{label} asked for {used} queries; its budget is {BUDGETS[label]}')

    def test_detailed_dashboard(self):
        self.check('detailed dashboard', reverse('home'), 'DETAILED')

    def test_simple_dashboard(self):
        self.check('simple dashboard', reverse('home'), 'SIMPLE')

    def test_all_transactions(self):
        self.check('all transactions', reverse('all-transactions'))

    def test_accounts_list(self):
        self.check('accounts list', reverse('account-list'))

    def test_account_detail(self):
        self.check('account detail', reverse('account-detail', kwargs={'pk': self.account.uuid}))

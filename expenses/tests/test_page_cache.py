"""Pieces of the account page and the all-transactions page that are kept between visits (expenses/cache_utils.user_cached):
the second visit does not work them out again, and a save shows up on the very next one."""
import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from expenses.ledger_service import LedgerPostingService
from expenses.models import Account, Expense


@override_settings(PAGE_CACHE_IN_TESTS=True)
class PageCacheTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('pc', password='x')
        self.client.force_login(self.user)
        self.account = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT',
                                              balance=Decimal('1000.00'), currency='₹')
        LedgerPostingService.post_opening_balance(account=self.account)
        self.spend('100.00')

    def spend(self, amount):
        return Expense.objects.create(user=self.user, account=self.account, amount=Decimal(amount), currency='₹',
                                      date=datetime.date.today(), description='Lunch', category='Food')

    def queries(self, url):
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return len(ctx), response

    def test_all_transactions_figures_are_kept_and_a_save_shows_on_the_next_visit(self):
        url = reverse('all-transactions')
        first, response = self.queries(url)
        self.assertEqual(response.context['expense_amount'], Decimal('100.00'))
        second, response = self.queries(url)
        self.assertLess(second, first)
        self.assertEqual(response.context['expense_amount'], Decimal('100.00'))
        self.spend('50.00')
        _, response = self.queries(url)
        self.assertEqual(response.context['expense_amount'], Decimal('150.00'))

    def test_a_different_filter_is_not_served_the_figures_of_another(self):
        everything = self.client.get(reverse('all-transactions')).context['expense_count']
        none = self.client.get(reverse('all-transactions') + '?time_period=custom&start_date=2000-01-01&end_date=2000-01-31').context['expense_count']
        self.assertEqual(everything, 1)
        self.assertEqual(none, 0)

    def test_the_account_chart_is_kept_and_a_save_shows_on_the_next_visit(self):
        url = reverse('account-detail', kwargs={'pk': self.account.uuid})
        first, response = self.queries(url)
        second, response = self.queries(url)
        self.assertLess(second, first)
        before = response.context['trend_data']['values'][-1]
        self.spend('50.00')
        _, response = self.queries(url)
        self.assertEqual(response.context['trend_data']['values'][-1], before - 50.0)

    def test_nobody_sees_the_figures_of_another_person(self):
        other = User.objects.create_user('pc2', password='x')
        self.client.get(reverse('all-transactions'))
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse('all-transactions')).context['expense_count'], 0)

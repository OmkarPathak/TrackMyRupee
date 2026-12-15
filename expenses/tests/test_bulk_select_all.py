from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from expenses.models import Category, Expense
from expenses.views.utils import BULK_MATCH_CAP

User = get_user_model()


def _expenses(user, n, description, category='Food'):
    return [Expense.objects.create(user=user, description=f'{description} {i}', amount=Decimal('10'), category=category,
                                   date=date.today(), currency='₹') for i in range(n)]


class SelectAllMatchingExpensesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('bulk', password='x')
        self.client.force_login(self.user)
        self.other = User.objects.create_user('other', password='x')
        _expenses(self.user, 25, 'Lunch')
        _expenses(self.user, 5, 'Taxi')
        _expenses(self.other, 3, 'Lunch')
        self.delete_url = reverse('expense-bulk-delete')
        self.edit_url = reverse('expense-bulk-edit')

    def test_the_list_offers_the_total_across_pages(self):
        response = self.client.get(reverse('expense-list'))
        self.assertContains(response, 'id="bulkMeta"')
        self.assertContains(response, 'data-total="30"')
        self.assertContains(response, 'tmr-bulk-banner')

    def test_delete_all_matching_removes_every_page_of_the_filtered_list(self):
        response = self.client.post(self.delete_url + '?search=Lunch', {'select_all_matching': '1', 'expected_count': '25'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Expense.objects.filter(user=self.user, description__startswith='Lunch').exists())
        self.assertEqual(Expense.objects.filter(user=self.user, description__startswith='Taxi').count(), 5)
        self.assertEqual(Expense.objects.filter(user=self.other).count(), 3)      # never another person's

    def test_a_different_count_than_shown_changes_nothing(self):
        self.client.post(self.delete_url + '?search=Lunch', {'select_all_matching': '1', 'expected_count': '24'})
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 30)

    def test_a_missing_count_changes_nothing(self):
        self.client.post(self.delete_url + '?search=Lunch', {'select_all_matching': '1'})
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 30)

    def test_ids_in_the_post_are_ignored_when_all_matching_is_asked_for(self):
        taxi = list(Expense.objects.filter(user=self.user, description__startswith='Taxi').values_list('id', flat=True))
        self.client.post(self.delete_url + '?search=Lunch',
                         {'select_all_matching': '1', 'expected_count': '25', 'expense_ids': taxi})
        self.assertEqual(Expense.objects.filter(user=self.user, description__startswith='Taxi').count(), 5)

    def test_without_the_flag_only_the_ticked_rows_go(self):
        ids = list(Expense.objects.filter(user=self.user, description__startswith='Taxi').values_list('id', flat=True))[:2]
        self.client.post(self.delete_url, {'expense_ids': ids})
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 28)

    def test_too_many_records_is_refused(self):
        from unittest import mock
        with mock.patch('expenses.views.utils.BULK_MATCH_CAP', 10):
            self.client.post(self.delete_url + '?search=Lunch', {'select_all_matching': '1', 'expected_count': '25'})
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 30)
        self.assertGreater(BULK_MATCH_CAP, 25)

    def test_edit_all_matching_updates_every_page_and_keeps_the_filters(self):
        response = self.client.post(self.edit_url + '?search=Lunch',
                                    {'select_all_matching': '1', 'expected_count': '25', 'bulk_payment_method': 'UPI'})
        self.assertEqual(Expense.objects.filter(user=self.user, payment_method='UPI').count(), 25)
        self.assertEqual(Expense.objects.filter(user=self.user, description__startswith='Taxi').exclude(payment_method='UPI').count(), 5)
        self.assertIn('search=Lunch', response['Location'])

    def test_edit_all_matching_with_a_stale_count_changes_nothing(self):
        self.client.post(self.edit_url + '?search=Lunch',
                         {'select_all_matching': '1', 'expected_count': '3', 'bulk_payment_method': 'UPI'})
        self.assertFalse(Expense.objects.filter(user=self.user, payment_method='UPI').exists())


class SelectAllMatchingCategoriesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('catbulk', password='x')
        self.client.force_login(self.user)
        for i in range(14):
            Category.objects.create(user=self.user, name=f'Zed {i}')
        Category.objects.create(user=self.user, name='Keep me')
        self.url = reverse('category-bulk-delete')

    def test_the_list_offers_the_total_across_pages(self):
        response = self.client.get(reverse('category-list'))
        self.assertContains(response, 'id="bulkMeta"')

    def test_delete_all_matching_removes_every_page_of_the_filtered_list(self):
        before = Category.objects.filter(user=self.user, name__startswith='Zed').count()
        self.client.post(self.url + '?search=Zed', {'select_all_matching': '1', 'expected_count': str(before)})
        self.assertFalse(Category.objects.filter(user=self.user, name__startswith='Zed').exists())
        self.assertTrue(Category.objects.filter(user=self.user, name='Keep me').exists())

    def test_a_stale_count_changes_nothing(self):
        before = Category.objects.filter(user=self.user).count()
        self.client.post(self.url + '?search=Zed', {'select_all_matching': '1', 'expected_count': '1'})
        self.assertEqual(Category.objects.filter(user=self.user).count(), before)

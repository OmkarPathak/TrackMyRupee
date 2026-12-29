"""Transactions and an account's page: searching the words on a row, sorting equal amounts over pages, and old page links."""
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, CapitalEvent, Expense, Loan, LoanRepayment, Transfer

D = Decimal


class ListTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('riya', password='pw')
        self.user.profile.tier = 'PRO'
        self.user.profile.save()
        self.client.force_login(self.user, backend='django.contrib.auth.backends.ModelBackend')
        self.bank = Account.objects.create(user=self.user, name='HDFC Savings', balance=D('100000'), currency='₹')
        self.wallet = Account.objects.create(user=self.user, name='Paytm Wallet', account_type='CASH_WALLET', balance=D('0'), currency='₹')
        self.today = timezone.localdate()

    def get(self, url, **params):
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        return response

    def found(self, search):
        return [row['tx_description'] for row in self.get(reverse('all-transactions'), search=search, time_period='all').context['transactions']]

    def on_account(self, search):
        return len(self.get(reverse('account-detail', args=[self.bank.uuid]), search=search).context['page_obj'].object_list)

    def test_the_words_shown_on_a_row_find_it(self):
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.wallet, amount=D('500'), date=self.today, description='Top up')
        CapitalEvent.objects.create(user=self.user, account=self.bank, subtype='large_purchase', amount=D('40000'), currency='₹', date=self.today, note='Fridge')
        loan = Loan.objects.create(user=self.user, name='Car', initial_principal=D('300000'), duration_months=60, start_date=date(2026, 1, 5))
        LoanRepayment.objects.create(loan=loan, from_account=self.bank, amount=D('9000'), principal_portion=D('7000'), interest_portion=D('2000'), date=self.today)
        for search, count in (('Large Purchase', 1), ('large pur', 1), ('Fridge ', 1), ('Loan repayment', 1), ('Loan repayment - Car', 1), ('Car', 1),
                              ('paytm', 1), ('Top up ', 1), ('nothing like it', 0)):
            with self.subTest(search=search):
                self.assertEqual(len(self.found(search)), count)
                self.assertEqual(self.on_account(search), count)

    def test_equal_amounts_are_each_listed_once_over_the_pages(self):
        for n in range(60):
            Expense.objects.create(user=self.user, account=self.bank, amount=D('100'), date=self.today, category='Food', description=f'Tea {n}', currency='₹')
        for sort in ('amount_desc', 'amount_asc', 'date_desc', 'date_asc'):
            seen = [row['pk'] for page in (1, 2, 3) for row in self.get(reverse('all-transactions'), sort=sort, page=page, time_period='all').context['transactions']]
            self.assertEqual((len(seen), len(set(seen))), (60, 60), sort)

    def test_a_page_past_the_end_shows_the_last_one(self):
        Expense.objects.create(user=self.user, account=self.bank, amount=D('100'), date=self.today, category='Food', description='Tea', currency='₹')
        for name in ('expense-list', 'income-list', 'transfer-list', 'capital-event-list', 'all-transactions'):          # (categories redirect: test_budgets_module)
            for page in ('9', 'x'):
                self.get(reverse(name), page=page)
        self.assertContains(self.get(reverse('expense-list'), page=9), 'Tea')

    def test_an_account_that_is_no_number_is_ignored(self):
        self.get(reverse('all-transactions'), account='abc')

    def test_the_needs_update_count_is_the_lists_count(self):
        url = reverse('account-list')
        count = json.loads(self.client.get(url, {'needs_update': '1', 'count_only': '1'}).content)['count']
        self.assertEqual(count, self.get(url, needs_update='1').context['display_count'])
        self.assertEqual(count, 0)

    def test_the_phones_filter_sheet_offers_the_sort_where_the_button_is_hidden(self):
        from expenses.filters import definitions
        for name in ('ACCOUNT_DETAIL_FILTERS', 'GOAL_DETAIL_FILTERS', 'CATEGORY_LIST_FILTERS'):
            self.assertTrue(getattr(definitions, name).sheet_sort, name)

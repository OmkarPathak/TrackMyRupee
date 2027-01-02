import json
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse

from expenses.models import (
    Account,
    Category,
    Expense,
    Income,
    RecurringTransaction,
    Transfer,
)
from expenses.tests.detailed import setUpModule, tearDownModule  # noqa: F401  (about the Detailed dashboard)


class BaseViewTest(TestCase):
    def setUp(self):
        cache.clear()
        
        self.user = User.objects.create_user(username='testuser', password='password')
        self.client = Client()
        self.client.login(username='testuser', password='password')
        # Create a category because ExpenseForm restricts choices to existing categories
        Category.objects.get_or_create(user=self.user, name='Food')
        # Mark tutorial as seen to avoid onboarding redirect in general view tests
        profile = self.user.profile
        profile.has_seen_tutorial = True
        profile.tier = 'PLUS'
        profile.save()

class DashboardViewTest(BaseViewTest):
    def test_dashboard_access(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('recent_activity', response.context)
        self.assertIn('total_income', response.context)
        self.assertIn('savings', response.context)

    def test_dashboard_data_segregation(self):
        # Create another user and their expense
        other_user = User.objects.create_user(username='other', password='password')
        Expense.objects.create(user=other_user, date=date.today(), amount=500, description='Hidden', category='Food')
        
        # User's own expense
        Expense.objects.create(user=self.user, date=date.today(), amount=100, description='Visible', category='Food')
        
        response = self.client.get(reverse('home'))
        target_activity = response.context['recent_activity']
        expense_descriptions = [e.description for e in target_activity if getattr(e, 'transaction_type', None) == 'EXPENSE']
        self.assertEqual(len(expense_descriptions), 1)
        self.assertIn('Visible', expense_descriptions)

    def test_dashboard_filters(self):
        """Test year, month, and date range filters on dashboard."""
        today = date.today()
        last_year = today.year - 1
        
        # 1. Year Filter
        Expense.objects.create(user=self.user, date=date(last_year, 1, 1), amount=100, category='Food', description='Last Year', currency='₹')
        Expense.objects.create(user=self.user, date=today, amount=200, category='Food', description='This Year', currency='₹')
        
        response = self.client.get(reverse('home'), {'year': [str(today.year)]})
        activity = response.context['recent_activity']
        expense_descriptions = [e.description for e in activity if getattr(e, 'transaction_type', None) == 'EXPENSE']
        self.assertEqual(len(expense_descriptions), 1)
        self.assertIn('This Year', expense_descriptions)
        
        # 2. Date Range Filter
        response = self.client.get(reverse('home'), {
            'start_date': (today - timedelta(days=1)).strftime('%Y-%m-%d'),
            'end_date': (today + timedelta(days=1)).strftime('%Y-%m-%d')
        })
        activity = response.context['recent_activity']
        expense_descriptions = [e.description for e in activity if getattr(e, 'transaction_type', None) == 'EXPENSE']
        self.assertEqual(len(expense_descriptions), 1)
        self.assertIn('This Year', expense_descriptions)

    def test_dashboard_category_merging(self):
        """Test that categories with leading/trailing whitespace are merged."""
        Expense.objects.create(user=self.user, date=date.today(), amount=100, category='Food', description='Cat1', currency='₹')
        Expense.objects.create(user=self.user, date=date.today(), amount=100, category=' Food ', description='Cat2', currency='₹')
        
        response = self.client.get(reverse('home'))
        # category_data should have 'Food' as a single entry with total 200
        category_data = response.context['category_data']
        food_entry = next(item for item in category_data if item['category'] == 'Food')
        self.assertEqual(food_entry['total'], 200)

    def test_demo_user_dashboard_net_worth_positive(self):
        """Test that the demo user has a positive net worth on the dashboard."""
        from django.core.management import call_command
        call_command('setup_demo_user')
        
        demo_client = Client()
        demo_client.force_login(User.objects.get(username='demo'))
        
        response = demo_client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertGreater(response.context['net_worth_before_liabilities'], 0)
        self.assertNotIn('total_liabilities', response.context)

class ExpenseCRUDTest(BaseViewTest):
    def test_create_expense(self):
        url = reverse('expense-composer-save')
        acct = Account.objects.create(user=self.user, name='Wallet', account_type='CASH_WALLET', balance=100000, currency='₹')
        data = {
            'account_id': acct.pk,
            'key': 'k-create-1',
            'date': date.today().isoformat(),
            'amount': '250',
            'category': 'Food',
            'description': 'Lunch',
            'payment_method': 'Cash',
            'currency': '₹',
        }
        response = self.client.post(url, json.dumps(data), content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        self.assertEqual(Expense.objects.count(), 1)
        self.assertEqual(Expense.objects.first().amount, 250)

    def test_add_expense_url_renders_composer_deep_link(self):
        response = self.client.get(reverse('expense-create'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="tmr-composer"')

    def test_update_expense(self):
        # ... existing code ...

        expense = Expense.objects.create(user=self.user, date=date.today(), amount=100, category='Food', description='Old', currency='₹')
        url = reverse('expense-edit', kwargs={'pk': expense.pk})
        data = {
            'date': date.today(),
            'amount': 200,
            'category': 'Food',
            'description': 'New',
            'payment_method': 'Cash',
            'currency': '₹'
        }
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        expense.refresh_from_db()
        self.assertEqual(expense.amount, 200)
        self.assertEqual(expense.description, 'New')

    def test_update_expense_without_account(self):
        expense = Expense.objects.create(
            user=self.user,
            date=date.today(),
            amount=100,
            category='Food',
            description='Old without account',
            currency='₹',
            account=None,
        )
        url = reverse('expense-edit', kwargs={'pk': expense.pk})
        data = {
            'date': date.today(),
            'amount': 175,
            'category': 'Food',
            'description': 'Updated without account',
            'payment_method': 'Cash',
            'currency': '₹',
            'account': '',
        }

        response = self.client.post(url, data)

        self.assertEqual(response.status_code, 302)
        expense.refresh_from_db()
        self.assertEqual(expense.amount, 175)
        self.assertEqual(expense.description, 'Updated without account')
        self.assertIsNone(expense.account)

    def test_delete_expense(self):
        expense = Expense.objects.create(user=self.user, date=date.today(), amount=100, category='Food', description='Del', currency='₹')
        url = reverse('expense-delete', kwargs={'pk': expense.pk})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Expense.objects.count(), 0)


    def test_delete_retains_filters(self):
        expense = Expense.objects.create(user=self.user, date=date.today(), amount=100, category='Food', description='Del', currency='₹')
        url = reverse('expense-delete', kwargs={'pk': expense.pk})
        # Add filters to the GET URL
        url_with_filters = f"{url}?category=Food&year={date.today().year}"
        
        # Post to the URL with filters
        response = self.client.post(url_with_filters)
        self.assertEqual(response.status_code, 302)
        self.assertIn('category=Food', response.url)
        self.assertIn(f'year={date.today().year}', response.url)


class ExpenseListHtmxTest(BaseViewTest):
    def test_expense_list_standard_request_renders_full_page(self):
        Expense.objects.create(
            user=self.user,
            date=date.today(),
            amount=100,
            category='Food',
            description='Lunch',
            currency='₹',
        )

        response = self.client.get(reverse('expense-list'))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'base.html')
        self.assertTemplateUsed(response, 'expenses/expense_list.html')

    def test_expense_list_htmx_renders_partial_only(self):
        Expense.objects.create(
            user=self.user,
            date=date.today(),
            amount=100,
            category='Food',
            description='Lunch',
            currency='₹',
        )

        response = self.client.get(reverse('expense-list'), HTTP_HX_REQUEST='true')

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'expenses/partials/_expense_list.html')
        self.assertTemplateNotUsed(response, 'base.html')
        self.assertIn('HX-Request', response['Vary'])

class IncomeCRUDTest(BaseViewTest):
    def test_create_income(self):
        url = reverse('income-create')
        acct = Account.objects.create(user=self.user, name='Wallet', account_type='CASH_WALLET', balance=100000, currency='₹')
        data = {
            'account': acct.pk,
            'date': date.today(),
            'amount': 5000,
            'source_type': 'Salary',
            'description': 'Jan Salary',
            'currency': '₹'
        }
        response = self.client.post(url, data)
        # Debug helper
        if response.status_code == 200:
             self.fail(f"Form errors: {response.context['form'].errors}")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Income.objects.count(), 1)
        self.assertEqual(Income.objects.first().amount, 5000)

    def test_update_income(self):
        income = Income.objects.create(user=self.user, date=date.today(), amount=1000, source_type='Salary', source='Salary', description='Old', currency='₹')
        url = reverse('income-edit', kwargs={'pk': income.pk})
        data = {
            'date': date.today(),
            'amount': 2000,
            'source_type': 'Salary',
            'description': 'New',
            'currency': '₹'
        }
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        income.refresh_from_db()
        self.assertEqual(income.amount, 2000)
        self.assertEqual(income.description, 'New')

    def test_update_income_without_account(self):
        income = Income.objects.create(
            user=self.user,
            date=date.today(),
            amount=1000,
            source_type='Salary',
            source='Salary',
            description='Old without account',
            currency='₹',
            account=None,
        )
        url = reverse('income-edit', kwargs={'pk': income.pk})
        data = {
            'date': date.today(),
            'amount': 2200,
            'source_type': 'Salary',
            'description': 'Updated without account',
            'currency': '₹',
            'account': '',
        }

        response = self.client.post(url, data)

        self.assertEqual(response.status_code, 302)
        income.refresh_from_db()
        self.assertEqual(income.amount, 2200)
        self.assertEqual(income.description, 'Updated without account')
        self.assertIsNone(income.account)

    def test_income_list_standard_get_renders_full_page(self):
        response = self.client.get(reverse('income-list'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'base.html')
        self.assertTemplateUsed(response, 'expenses/income_list.html')

    def test_income_list_htmx_renders_partial_only(self):
        Income.objects.create(user=self.user, date=date.today(), amount=1000, source_type='Salary', source='Salary', currency='₹')
        response = self.client.get(reverse('income-list'), HTTP_HX_REQUEST='true')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'expenses/partials/_income_list.html')
        self.assertTemplateNotUsed(response, 'base.html')
        self.assertIn('HX-Request', response['Vary'])

class AccountListViewTest(BaseViewTest):
    def test_account_list_standard_get_renders_full_page(self):
        response = self.client.get(reverse('account-list'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'base.html')
        self.assertTemplateUsed(response, 'expenses/account_list.html')

    def test_account_list_htmx_renders_partial_only(self):
        Account.objects.create(user=self.user, name='Savings', account_type='SAVINGS_ACCOUNT', balance=5000, currency='₹')
        response = self.client.get(reverse('account-list'), HTTP_HX_REQUEST='true')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'expenses/partials/_account_list.html')
        self.assertTemplateNotUsed(response, 'base.html')
        self.assertIn('HX-Request', response['Vary'])

    def test_account_pin_toggle_and_grouping(self):
        acc = Account.objects.create(user=self.user, name='SBI Savings', account_type='SAVINGS_ACCOUNT', balance=10000, currency='₹')
        self.assertFalse(acc.is_pinned)

        # Pin account via POST
        pin_url = reverse('account-toggle-pin', kwargs={'pk': acc.uuid})
        response = self.client.post(pin_url)
        self.assertEqual(response.status_code, 302)
        acc.refresh_from_db()
        self.assertTrue(acc.is_pinned)

        # Check account list grouping has Pinned Accounts section AND retains account in category group
        res_list = self.client.get(reverse('account-list'))
        self.assertEqual(res_list.status_code, 200)
        grouped = res_list.context['grouped_accounts']
        self.assertTrue(len(grouped) >= 2)
        self.assertEqual(grouped[0]['type'], 'PINNED')
        self.assertEqual(grouped[0]['accounts'][0], acc)
        # Verify account also remains in Cash & Bank section to preserve aggregations
        cash_bank_group = next(g for g in grouped if 'CASH' in g['type'] or 'BANK' in g['type'])
        self.assertIn(acc, cash_bank_group['accounts'])

        # Toggle pin via HTMX
        htmx_res = self.client.post(pin_url, HTTP_HX_REQUEST='true')
        self.assertEqual(htmx_res.status_code, 200)
        self.assertTemplateUsed(htmx_res, 'expenses/partials/_account_list.html')
        acc.refresh_from_db()
        self.assertFalse(acc.is_pinned)

    def test_account_pinned_type_filter(self):
        acc1 = Account.objects.create(user=self.user, name='SBI Savings', account_type='SAVINGS_ACCOUNT', balance=10000, currency='₹', is_pinned=True)
        acc2 = Account.objects.create(user=self.user, name='HDFC Card', account_type='CREDIT_CARD', balance=5000, currency='₹', is_pinned=False)

        res = self.client.get(reverse('account-list') + '?type=PINNED')
        self.assertEqual(res.status_code, 200)
        accounts_in_ctx = res.context['accounts']
        self.assertIn(acc1, accounts_in_ctx)
        self.assertNotIn(acc2, accounts_in_ctx)

class BulkActionTest(BaseViewTest):
    def test_bulk_delete_expenses(self):
        # Create multiple expenses associated with user
        e1 = Expense.objects.create(user=self.user, date=date.today(), amount=100, category='Food', description='e1', currency='₹')
        e2 = Expense.objects.create(user=self.user, date=date.today(), amount=200, category='Food', description='e2', currency='₹')
        # Expense for another user to verify isolation
        other_user = User.objects.create_user(username='other', password='pw')
        e3 = Expense.objects.create(user=other_user, date=date.today(), amount=300, category='Food', description='e3', currency='₹')

        url = reverse('expense-bulk-delete')
        data = {'expense_ids': [e1.pk, e2.pk, e3.pk]}
        
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        
        self.assertEqual(Expense.objects.filter(pk__in=[e1.pk, e2.pk]).count(), 0)
        self.assertTrue(Expense.objects.filter(pk=e3.pk).exists())

    def test_bulk_delete_retains_filters(self):
        e1 = Expense.objects.create(user=self.user, date=date.today(), amount=100, category='Food', description='e1', currency='₹')
        url = reverse('expense-bulk-delete')
        # Add filters to the URL
        url_with_filters = f"{url}?category=Food&year={date.today().year}"
        data = {'expense_ids': [e1.pk]}
        
        response = self.client.post(url_with_filters, data)
        self.assertEqual(response.status_code, 302)
        self.assertIn('category=Food', response.url)
        self.assertIn(f'year={date.today().year}', response.url)

class AnalyticsViewTest(BaseViewTest):
    """The page itself is covered in test_analytics_page.py; these are the view-level basics."""

    def pro(self):
        self.user.profile.tier = 'PRO'
        self.user.profile.is_lifetime = True
        self.user.profile.save()

    def test_analytics_access(self):
        self.pro()
        response = self.client.get(reverse('analytics'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('in_out', response.context)
        self.assertIn('tiles', response.context)

    def test_a_finished_tab_is_kept_and_served_from_the_cache(self):
        from django.test import override_settings

        from expenses.analytics.common import cache_key
        from expenses.views.analytics import Page
        self.pro()
        url = reverse('analytics')
        with override_settings(ANALYTICS_CACHE_SECONDS=300):
            self.assertEqual(self.client.get(url).status_code, 200)
            request = RequestFactory().get(url)
            request.user = self.user
            key = cache_key(Page(request, 'spend'))
            cached = cache.get(key)
            self.assertIsNotNone(cached)

            cached['test_cache_hit_marker'] = True          # proves the next visit is served from the cache
            cache.set(key, cached, 300)
            self.assertTrue(self.client.get(url).context.get('test_cache_hit_marker'))

            # another period is another entry, so it does not see the marker
            other = self.client.get(f"{url}?time_period=last_month")
            self.assertNotIn('test_cache_hit_marker', other.context)

    def test_analytics_cache_invalidation_on_mutation(self):
        version_key = f'analytics_version_{self.user.id}'
        points_key = f'analytics_nw_points_v4_{self.user.id}'
        cache.set(version_key, 'v1', 300)
        cache.set(points_key, {'2026-01-01': {}}, 300)

        # Mutation: creating an Expense triggers invalidate_dashboard_cache
        account = Account.objects.create(user=self.user, name='Bank', balance=1000)
        cache.set(version_key, 'v1', 300)
        cache.set(points_key, {'2026-01-01': {}}, 300)
        Expense.objects.create(user=self.user, account=account, amount=50, category='Food', description='Test Snack',
                               date=date.today())
        self.assertIsNone(cache.get(version_key))
        self.assertIsNone(cache.get(points_key))

        # deleting clears them again
        cache.set(version_key, 'v1', 300)
        Expense.objects.filter(user=self.user).delete()
        self.assertIsNone(cache.get(version_key))

    def test_the_old_trends_address_goes_to_the_net_worth_tab(self):
        response = self.client.get(reverse('analytics-mom'))
        self.assertRedirects(response, reverse('analytics-networth'), status_code=301, fetch_redirect_response=False)

    def test_the_net_worth_tab_lists_a_category_that_rose_three_months_running(self):
        Category.objects.get_or_create(user=self.user, name='Food')
        today = date.today()
        first = today.replace(day=1)
        for months_back, amount in ((3, 100), (2, 150), (1, 200)):
            index = first.year * 12 + first.month - 1 - months_back
            Expense.objects.create(user=self.user, amount=amount, category='Food', currency='₹',
                                   date=date(index // 12, index % 12 + 1, 1))
        response = self.client.get(reverse('analytics'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['name'] for row in response.context['rising']], ['Food'])


class RecurringTransactionMixinTest(BaseViewTest):
    def test_recurring_expense_generation(self):
        # Create a recurring transaction due today
        start_date = date.today() 
        rt = RecurringTransaction.objects.create(
            user=self.user,
            transaction_type='EXPENSE',
            amount=500,
            description='Monthly Sub',
            frequency='MONTHLY',
            start_date=start_date,
            category='Subscription',
            last_processed_date=None,
            currency='₹'
        )
        
        # Hitting expense list (which uses the Mixin) should trigger processing
        self.client.get(reverse('expense-list'))
        
        if not Expense.objects.filter(description='Monthly Sub (Recurring)').exists():
             print("DEBUG EXPENSES:", list(Expense.objects.values()))
        
        self.assertTrue(Expense.objects.filter(description='Monthly Sub (Recurring)').exists())
        rt.refresh_from_db()
        self.assertIsNotNone(rt.last_processed_date)

    def test_recurring_income_generation(self):
        start_date = date.today()
        rt = RecurringTransaction.objects.create(
            user=self.user,
            transaction_type='INCOME',
            amount=5000,
            description='Salary',
            frequency='MONTHLY',
            start_date=start_date,
            source='Job',
            last_processed_date=None,
            currency='₹'
        )
        
        # Trigger
        self.client.get(reverse('income-list'))
        
        self.assertTrue(Income.objects.filter(description='Salary (Recurring)').exists())
        rt.refresh_from_db()
        self.assertEqual(rt.last_processed_date, date.today())

class SettingsViewTest(BaseViewTest):
    def test_language_update(self):
        url = reverse('language-settings')
        response = self.client.post(url, {'language': 'mr'})
        self.assertEqual(response.status_code, 302)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.language, 'mr')

    def test_complete_tutorial_view(self):
        # Reset tutorial status
        profile = self.user.profile
        profile.has_seen_tutorial = False
        profile.save()
        
        url = reverse('complete-tutorial')
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertTrue(data['success'])
        profile.refresh_from_db()
        self.assertTrue(profile.has_seen_tutorial)

class RecurringExpenseTest(BaseViewTest):
    def test_recurring_expense_on_dashboard(self):
        """Test that recurring expenses are processed when accessing dashboard."""
        RecurringTransaction.objects.create(
            user=self.user,
            transaction_type='EXPENSE',
            amount=100,
            description='Monthly Sub',
            frequency='MONTHLY',
            start_date=date.today() - timedelta(days=1),
            last_processed_date=None,
            category='Food',
            currency='₹'
        )
        # Hitting home view should trigger processing via RecurringTransactionMixin
        self.client.get(reverse('home'))
        self.assertTrue(Expense.objects.filter(description='Monthly Sub (Recurring)').exists())

class DashboardAggregationTest(BaseViewTest):
    def test_category_limits_on_dashboard(self):
        """Test that category limits and usage percentages are calculated correctly."""
        cat = Category.objects.get(user=self.user, name='Food')
        cat.limit = 1000
        cat.save()
        
        Expense.objects.create(user=self.user, date=date.today(), amount=250, category='Food', description='Lunch', currency='₹')
        
        response = self.client.get(reverse('home'))
        category_limits = response.context['category_limits']
        food_limit = next(item for item in category_limits if item['name'] == 'Food')
        
        self.assertEqual(food_limit['limit'], 1000.0)
        self.assertEqual(food_limit['total'], 250.0)
        self.assertEqual(food_limit['used_percent'], 25.0)

    def test_dashboard_no_data_graceful(self):
        """Test dashboard renders even with no financial data (after tutorial seen)."""
        Expense.objects.filter(user=self.user).delete()
        Income.objects.filter(user=self.user).delete()
        
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['recent_activity']), 0)

    def test_dashboard_extreme_percentage_capped_at_10x(self):
        """Test that percentage changes exceeding 999% display as 10x+ on the dashboard."""
        # Setup previous month small investment transfer and current month large investment transfer (> 10x increase, e.g. 100 to 1600000)
        today = date.today()
        # The 1st of last month: the dashboard compares the same days of both months
        if today.month == 1:
            prev_month_date = date(today.year - 1, 12, 1)
        else:
            prev_month_date = date(today.year, today.month - 1, 1)

        inv_acc = Account.objects.create(user=self.user, name="Investment Acc", account_type="MUTUAL_FUND", balance=0)
        bank_acc = Account.objects.create(user=self.user, name="Bank Acc", account_type="SAVINGS", balance=2000000)

        Transfer.objects.create(user=self.user, from_account=bank_acc, to_account=inv_acc, amount=100, date=prev_month_date)
        Transfer.objects.create(user=self.user, from_account=bank_acc, to_account=inv_acc, amount=1600000, date=today)

        url = f"{reverse('home')}?year={today.year}&month={today.month}"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "10x+")

    def test_fixed_income_maturity_and_interest_rate_display(self):
        """Test that fixed-income accounts display maturity date subtitle, interest rate badge, and smart insights alert when maturing within 30 days."""
        from datetime import timedelta
        today = date.today()
        maturity_date = today + timedelta(days=15)
        fd_acc = Account.objects.create(
            user=self.user,
            name="Baliraja FD 4 Lakh",
            account_type="FD",
            balance=Decimal("400000.00"),
            deposit_rate=Decimal("7.1000"),
            deposit_maturity_date=maturity_date,
        )

        # 1. Check account list view renders Matures on and 7.1% p.a.
        res_list = self.client.get(reverse('account-list'))
        self.assertEqual(res_list.status_code, 200)
        self.assertContains(res_list, "Matures")
        self.assertContains(res_list, "7.1% p.a.")

        # 2. Check dashboard view renders smart insight alert for maturing FD
        res_dash = self.client.get(reverse('home'))
        self.assertEqual(res_dash.status_code, 200)
        self.assertContains(res_dash, "Baliraja FD 4 Lakh")
        self.assertContains(res_dash, "will need a home.")

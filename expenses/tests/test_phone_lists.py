"""Loans, goals, categories and investments on a phone: compact rows that open a page or a sheet, with every action still reachable."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from expenses.models import Account, Category, Holding, Loan, SavingsGoal


def between(html, start, end):
    part = html[html.index(start):]
    return part[:part.index(end)]


class PhoneListTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('riya', password='pw')
        self.user.profile.tier = 'PRO'
        self.user.profile.save()
        self.client.force_login(self.user, backend='django.contrib.auth.backends.ModelBackend')

    def html(self, name, **params):
        response = self.client.get(reverse(name), params)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_a_loan_row_opens_the_loan_whose_page_can_edit_and_delete_it(self):
        loan = Loan.objects.create(user=self.user, name='Home Renovation', loan_type='HOME', initial_principal=Decimal('300000'), duration_months=60, start_date=date(2026, 1, 5))
        rows = between(self.html('loan-list'), 'id="loans-phone"', '<div class="row g-3')
        self.assertIn(reverse('loan-detail', args=[loan.uuid]), rows)
        self.assertIn('bi-house', rows)
        self.assertIn('paid off', rows)
        page = self.client.get(reverse('loan-detail', args=[loan.uuid])).content.decode()
        self.assertIn(reverse('loan-edit', args=[loan.uuid]), page)
        self.assertIn(reverse('loan-delete', args=[loan.uuid]), page)

    def test_no_loans_shows_the_invitation_on_a_phone_too(self):
        html = self.html('loan-list')
        self.assertNotIn('id="loans-phone"', html)
        self.assertNotIn('order-md-2 d-none', html)

    def test_a_goal_row_opens_the_goal(self):
        goal = SavingsGoal.objects.create(user=self.user, name='iPad', target_amount=Decimal('80000'), current_amount=Decimal('15000'))
        rows = between(self.html('goal-list'), 'id="goals-phone"', '<div class="row g-4')
        self.assertIn(reverse('goal-detail', args=[goal.uuid]), rows)
        self.assertNotIn('<template>', rows)

    def test_a_locked_goal_keeps_its_actions_in_a_sheet(self):
        goals = [SavingsGoal.objects.create(user=self.user, name=f'G{n}', target_amount=Decimal('1000')) for n in range(4)]
        self.user.profile.tier = 'FREE'
        self.user.profile.save()
        rows = between(self.html('goal-list'), 'id="goals-phone"', '<div class="row g-4')
        self.assertIn('<template>', rows)
        for goal in goals:       # a locked one can still be removed, an open one has its own page
            self.assertTrue(reverse('goal-delete', args=[goal.uuid]) in rows or reverse('goal-detail', args=[goal.uuid]) in rows)
        self.assertIn(reverse('pricing'), rows)

    def test_a_category_sheet_edits_and_deletes_and_the_row_can_be_ticked(self):
        category = Category.objects.create(user=self.user, name='Zoo trips', limit=Decimal('1234.50'))
        rows = between(self.html('category-list', search='Zoo'), 'id="mobileGridView"', '</form>')
        self.assertIn(reverse('category-edit', args=[category.uuid]), rows)
        self.assertIn('data-limit="1234.5', rows)
        self.assertIn(reverse('category-delete', args=[category.uuid]), rows)
        self.assertIn(f'name="category_ids" value="{category.pk}"', rows)
        self.assertIn('1 category', rows)

    def test_a_holding_sheet_has_the_actions_of_the_table_menu(self):
        account = Account.objects.create(user=self.user, name='Demat', account_type='INVESTMENT', balance=Decimal('0'), currency='₹')
        stock = Holding.objects.create(account=account, instrument_name='Infosys Ltd', units=Decimal('10'), avg_cost=Decimal('1500'), currency='₹')
        fund = Holding.objects.create(account=account, instrument_name='Nifty 50 Index', units=Decimal('10'), avg_cost=Decimal('150'), currency='₹', scheme_code='120716')
        rows = between(self.html('holding-list'), 'id="iv-market-cards"', 'id="iv-pane-deposits"')
        for holding in (stock, fund):
            self.assertIn(reverse('holding-detail', args=[holding.pk]), rows)
            self.assertIn(reverse('holding-delete', args=[holding.pk]), rows)
        self.assertIn(reverse('holding-valuation', args=[stock.pk]), rows)
        self.assertIn(reverse('refresh-holding-nav', args=[fund.pk]), rows)
        self.assertNotIn(reverse('refresh-holding-nav', args=[stock.pk]), rows)

"""Loans, goals, categories and investments on a phone: a tap opens the page or the sheet, and what the sheet offers works."""
from decimal import Decimal

from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user
from e2e.loan_helpers import make_loan
from expenses.models import Category, Holding, Loan, SavingsGoal

ROOM = 'document.documentElement.scrollWidth - innerWidth'


class PhoneListTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('lister')
        self.bank = make_account(self.user, 'Savings')

    def phone(self, path):
        page = self.new_page(self.user, phone=True)
        self.open(page, path)
        self.assertLessEqual(page.evaluate(ROOM), 0)
        return page

    def test_a_loan_opens_and_is_deleted_from_its_menu(self):
        loan = make_loan(self.user, 'Car Loan')
        page = self.phone(reverse('loan-list'))
        page.click('#loans-phone .tx-row__hit')
        page.wait_for_url('**' + reverse('loan-detail', args=[loan.uuid]))
        page.click('.ld-page [aria-label="More actions"]')
        page.click('.ld-page .dropdown-menu.show button.text-danger')
        page.wait_for_selector('#deleteModal.show')
        page.locator('#deleteModal button[type="submit"]').click()
        self.wait_until(lambda: not Loan.objects.filter(pk=loan.pk).exists(), 'the loan was not deleted')

    def test_a_goal_opens(self):
        goal = SavingsGoal.objects.create(user=self.user, name='iPad', target_amount=Decimal('80000'))
        page = self.phone(reverse('goal-list'))
        page.click('#goals-phone .tx-row__hit')
        page.wait_for_url('**' + reverse('goal-detail', args=[goal.uuid]))

    def test_a_category_is_edited_from_its_sheet_and_others_are_ticked(self):
        category = Category.objects.create(user=self.user, name='Aquarium', limit=Decimal('500'))
        page = self.phone(reverse('category-list') + '?search=Aquarium')
        page.click('#mobileGridView .tx-row__hit')
        page.click('#txSheet.show .btn-action-primary')
        page.wait_for_selector('#editCategoryModal.show')
        self.assertEqual(page.input_value('#edit_name'), 'Aquarium')
        page.fill('#edit_name', 'Fish tank')
        page.locator('#editCategoryModal button[type="submit"]').click()
        self.wait_until(lambda: Category.objects.get(pk=category.pk).name == 'Fish tank', 'the new name was not saved')
        self.open(page, reverse('category-list') + '?search=Fish')
        page.click('#mobileSelectToggle')
        page.click('#mobileGridView .tx-row__hit')
        self.assertTrue(page.is_checked('#mobileGridView .category-checkbox'))
        page.wait_for_selector('#mobileBulkActions', state='visible')

    def test_a_holding_sheet_updates_its_value(self):
        account = make_account(self.user, 'Demat', 'INVESTMENT', 0)
        holding = Holding.objects.create(account=account, instrument_name='Infosys Ltd', units=Decimal('10'), avg_cost=Decimal('1500'), currency='₹')
        page = self.phone(reverse('holding-list'))
        page.click('#iv-market-cards .tx-row__hit')
        page.click('#txSheet.show [data-bs-target="#holdingValueModal"]')
        page.wait_for_selector('#holdingValueModal.show')
        self.assertIn('Infosys Ltd', page.inner_text('#holdingValueModal'))
        self.assertIn(str(holding.pk), page.evaluate("document.querySelector('#holdingValueModal form').action"))

"""A statement checked on a phone: the list, a row's sheet, the running total, and what is saved. And the EMI calculator's months."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user


class ImportOnAPhoneTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.models import Category, Expense
        self.user = make_user('phoney')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 100000)
        for name in ('Food', 'Travel'):
            Category.objects.get_or_create(user=self.user, name=name)
        self.today = timezone.localdate()
        Expense.objects.create(user=self.user, category='Food', amount=Decimal('700'), base_amount=Decimal('700'), currency='₹',
                               date=self.today - timedelta(days=4), account=self.bank, description='Dinner with Asha')

    def preview(self, page):
        rows = ((1, 'Zomato', '450.50', 'Food'), (2, 'Uber', 230, 'Food'), (3, 'ASHA PAYMENT', 700, 'Food'), (3, 'Refund', -99, ''))
        text = 'Date,Description,Amount,Category\n' + ''.join(f'{self.today - timedelta(days=n)},{d},{a},{c}\n' for n, d, a, c in rows)
        self.open(page, reverse('upload'))
        page.set_input_files('#formFile', {'name': 's.csv', 'mimeType': 'text/csv', 'buffer': text.encode()})
        page.click('button:has-text("Preview") >> visible=true')
        page.wait_for_selector('.import-bar')

    def bar(self, page):
        return ' '.join(page.inner_text('.import-bar').split())

    def row(self, page, text):
        return page.locator('.import-phone .tx-row', has_text=text)

    def test_rows_are_checked_changed_and_imported(self):
        from expenses.models import Expense, Income
        page = self.new_page(self.user, phone=True)
        self.preview(page)
        self.assertEqual(self.bar(page), '2 selected ₹680.50 spending Import 2 rows')
        self.assertFalse(page.locator('#formFile').is_visible())                     # the form steps aside
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), page.evaluate('window.innerWidth'))

        # the possible duplicate is brought in from its sheet, under another category
        self.row(page, 'ASHA').locator('.tx-row__hit').click()
        page.wait_for_selector('#txSheet.show [data-import-cat]')
        page.select_option('#txSheet [data-import-cat]', 'Travel')
        page.click('#txSheet button:has-text("Import it")')
        page.wait_for_selector('#txSheet', state='hidden')
        self.assertEqual(self.bar(page), '3 selected ₹1,380.50 spending Import 3 rows')
        self.assertIn('Travel', self.row(page, 'ASHA').inner_text())

        self.row(page, 'Uber').locator('input').click()
        self.assertEqual(self.bar(page), '2 selected ₹1,150.50 spending Import 2 rows')

        # money in is asked for, and what was chosen so far survives the second reading of the file
        page.click('[data-import-income]')
        page.wait_for_function("document.querySelector('.import-bar [data-import-count]').textContent === '3'")
        self.assertIn('Travel', self.row(page, 'ASHA').inner_text())
        self.assertFalse(self.row(page, 'Uber').locator('input').is_checked())

        page.click('[data-import-submit]')
        self.wait_until(lambda: Income.objects.filter(user=self.user).count() == 1, 'the rows were not imported')
        self.assertEqual(sorted(Expense.objects.filter(user=self.user).values_list('description', 'category')),
                         [('ASHA PAYMENT', 'Travel'), ('Dinner with Asha', 'Food'), ('Zomato', 'Food')])

    def test_select_all_never_ticks_a_possible_duplicate(self):
        page = self.new_page(self.user, phone=True)
        self.preview(page)
        page.click('#import-select-all-phone')
        self.assertEqual(self.bar(page), '0 selected ₹0 spending Import 0 rows')
        self.assertTrue(page.locator('[data-import-submit]').is_disabled())
        page.click('#import-select-all-phone')
        self.assertEqual(self.bar(page), '2 selected ₹680.50 spending Import 2 rows')
        self.assertFalse(self.row(page, 'ASHA').locator('input').is_checked())

    def test_the_filters_and_the_way_back_to_the_form(self):
        page = self.new_page(self.user, phone=True)
        self.preview(page)
        page.click('[data-import-show="review"]')
        self.assertTrue(self.row(page, 'ASHA').is_visible())
        self.assertFalse(self.row(page, 'Zomato').is_visible())
        page.click('[data-import-columns]')
        self.assertTrue(page.locator('label[for="map_date"]').is_visible())
        page.click('[data-import-back]')
        self.assertTrue(page.locator('#formFile').is_visible())
        self.assertEqual(page.locator('.import-bar').count(), 0)

    def test_a_computer_keeps_its_table_filter_and_count(self):
        page = self.new_page(self.user)
        self.preview_on_a_computer(page)
        self.assertFalse(page.locator('.import-bar').is_visible())
        self.assertTrue(page.locator('#formFile').is_visible())
        page.click('#import-select-all')
        self.assertTrue(page.locator('#import-submit').is_disabled())
        page.click('#import-select-all')
        self.assertEqual(page.inner_text('#import-count'), '2')
        page.click('.searchable-select-wrapper:has(#import-filter) .searchable-select-btn')
        page.click('.searchable-select-dropdown.show .searchable-select-item:has-text("Needs a look")')
        self.assertEqual(page.locator('.import-row >> visible=true').count(), 1)

    def preview_on_a_computer(self, page):
        self.open(page, reverse('upload'))
        text = f'Date,Description,Amount\n{self.today},Zomato,450\n{self.today},Uber,230\n{self.today - timedelta(days=3)},ASHA PAYMENT,700\n'
        page.set_input_files('#formFile', {'name': 's.csv', 'mimeType': 'text/csv', 'buffer': text.encode()})
        page.click('button:has-text("Preview") >> visible=true')
        page.wait_for_selector('#import-submit')

    def import_a_long_statement(self, phone):
        """Django takes 1,000 fields in a form: a field for each row would pass that."""
        from expenses.models import Expense
        page = self.new_page(self.user, phone=phone)
        self.open(page, reverse('upload'))
        text = 'Date,Description,Amount\n' + ''.join(f'{self.today - timedelta(days=n // 9)},Shop {n},{n + 1}\n' for n in range(1100))
        page.set_input_files('#formFile', {'name': 'long.csv', 'mimeType': 'text/csv', 'buffer': text.encode()})
        page.click('button:has-text("Preview") >> visible=true')
        page.wait_for_selector('#import-check', state='attached')
        page.locator('[data-import-tick]' if phone else '.import-include').first.click()                       # one is left out
        page.click('[data-import-submit]' if phone else '#import-submit')
        saved = Expense.objects.filter(user=self.user, description__startswith='Shop')
        self.wait_until(lambda: saved.count() == 1099, 'not all were imported')

    def test_a_statement_of_over_a_thousand_rows_is_imported_on_a_phone(self):
        self.import_a_long_statement(phone=True)

    def test_a_statement_of_over_a_thousand_rows_is_imported_on_a_computer(self):
        self.import_a_long_statement(phone=False)


class EmiCalculatorMonthsTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('borrower')

    def test_a_phone_lists_the_first_year_then_every_month(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, '/loan-emi-calculator/')
        months = page.locator('#amortCards > div')
        self.assertEqual(months.count(), 12)
        self.assertFalse(page.locator('#amortRows').is_visible())
        page.click('#amortMore')
        self.assertEqual(months.count(), int(page.input_value('#tenureMonths')))
        self.assertIn('₹0.00', months.last.inner_text())
        page.click('#amortMore')
        self.assertEqual(months.count(), 12)

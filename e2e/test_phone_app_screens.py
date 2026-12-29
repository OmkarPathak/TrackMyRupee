"""Phone screens that used to look like a web page: Currency and Language, the Budget, Investments and Analytics headers, what has been
paid on loans, Reconcile and Import. A computer keeps the pages it had."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, AccountReconciliation, Category, Expense, Loan, UserProfile

from .base import E2ETestCase, make_account, make_user


class PhoneAppScreensTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user()
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)
        self.bank = make_account(self.user, 'Axis Bank')
        self.today = timezone.localdate()
        for name, limit in (('Food', 6000), ('Travel', 100), ('Bills', None)):
            Category.objects.update_or_create(user=self.user, name=name, defaults={'limit': limit})
            Expense.objects.create(user=self.user, date=self.today, amount=500, description=f'{name} today', category=name, account=self.bank)

    def phone(self, name, *args):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse(name, args=args))
        return page

    def profile(self):
        return UserProfile.objects.get(user=self.user)

    # ── Currency and Language ───────────────────────────────────────
    def test_currency_is_chosen_from_a_list_and_asks_first(self):
        page = self.phone('currency-settings')
        self.assertFalse(page.locator('#currencyForm').is_visible())
        self.assertEqual(page.locator('[data-currency][aria-checked="true"]').get_attribute('data-currency'), '₹')
        page.click('[data-currency="$"]')
        page.wait_for_selector('#currencySheet.show')
        self.assertIn('US Dollar', page.locator('#currencySheetTitle').inner_text())
        self.assertEqual(page.locator('#currencySheet [data-keep]').inner_text(), 'Keep Indian Rupee')
        page.locator('#currencySheet [data-keep]').click()
        page.wait_for_selector('#currencySheet:not(.show)', state='attached')
        self.assertEqual(self.profile().currency, '₹')

        page.click('[data-currency="$"]')
        page.wait_for_selector('#currencySheet.show')
        with page.expect_navigation():
            page.click('[data-currency-confirm]')
        self.assertEqual(self.profile().currency, '$')
        self.assertEqual(page.locator('[data-currency][aria-checked="true"]').get_attribute('data-currency'), '$')

    def test_the_currency_in_use_asks_nothing(self):
        page = self.phone('currency-settings')
        page.click('[data-currency="₹"]')
        page.wait_for_timeout(400)
        self.assertFalse(page.locator('#currencySheet').is_visible())

    def test_language_changes_with_one_tap(self):
        page = self.phone('language-settings')
        with page.expect_navigation():
            page.click('button[name="language"][value="hi"]')
        self.assertEqual(self.profile().language, 'hi')
        self.assertEqual(page.locator('html').get_attribute('lang'), 'hi')
        self.assertEqual(page.locator('button[name="language"][aria-checked="true"]').get_attribute('value'), 'hi')

    def test_a_computer_keeps_its_forms(self):
        page = self.new_page(self.user)
        self.open(page, reverse('currency-settings'))
        self.assertTrue(page.locator('#submitBtn').is_visible())
        self.assertFalse(page.locator('.pick-list').is_visible())
        self.open(page, reverse('budget'))
        self.assertTrue(page.locator('.page-sub').is_visible())
        self.assertTrue(page.locator('.tmr-search-input').is_visible())
        self.assertFalse(page.locator('main [data-tx-filter]').is_visible())
        self.open(page, reverse('upload'))
        self.assertTrue(page.locator('#formFile').bounding_box()['width'] > 200)
        self.assertTrue(page.locator('.tmr-tabs', has_text='History').is_visible())

    # ── Search, filter and period from the header ───────────────────
    def rows(self, page):
        return [t for t in ('Food', 'Travel', 'Bills') if page.locator('.bdx-body', has_text=t).count()]

    def test_budget_search_filter_and_month(self):
        page = self.phone('budget')
        self.assertFalse(page.locator('.tmr-search-input').is_visible())
        page.click('main [data-tx-search]')
        page.wait_for_function("document.activeElement.classList.contains('tmr-search-input')")
        page.keyboard.type('Trav')
        page.wait_for_url('**search=Trav**')
        page.wait_for_function("!document.querySelector('.bdx-body').innerText.includes('Food')")
        self.assertEqual(self.rows(page), ['Travel'])
        self.assertFalse(page.locator('.bdx-hero').is_visible())      # what was found is not below the keyboard
        page.click('.tx-search-cancel')
        page.wait_for_function("document.querySelector('.bdx-body').innerText.includes('Food')")

        page.click('main [data-tx-filter]')
        page.wait_for_selector('.tmr-filter-sheet')
        page.locator('.tmr-sheet-sort', has_text='Name, A to Z').click()
        page.locator('.tmr-sheet-head', has_text='Status').click()
        page.locator('.tmr-sheet-chip', has_text='Over budget').click()
        page.click('.tmr-sheet-apply')
        page.wait_for_function("!document.querySelector('.bdx-body').innerText.includes('Food')")
        self.assertIn('sort=name', page.url)
        self.assertEqual(page.locator('main [data-tx-filter] .badge').inner_text(), '2')

        page.click('main [data-tx-period]')
        page.locator('.tmr-time-popover >> text=Last month').click()
        page.wait_for_url('**time_period=last_month**')
        page.wait_for_function("document.querySelector('main [data-tx-period]').textContent.includes('Last month')")

    def test_budget_add_button(self):
        page = self.phone('budget')
        page.click('main .bdx-header [data-bdx-new]:visible')
        page.wait_for_selector('.modal.show')

    def test_analytics_period_and_filter(self):
        page = self.phone('analytics')
        self.assertEqual(page.locator('main [data-tx-search]').count(), 0)
        page.click('main [data-tx-filter]')
        page.locator('.tmr-sheet-chip', has_text='Food').click()
        page.click('.tmr-sheet-apply')
        page.wait_for_url('**category=**')
        page.wait_for_selector('main [data-tx-filter] .badge')
        page.click('main [data-tx-period]')
        page.locator('.tmr-time-popover >> text=Last month').first.click()
        page.wait_for_url('**time_period=last_month**')

    def test_investments_filter_counts_and_sorts_the_open_tab(self):
        for name, amount in (('Alpha deposit', 100000), ('Beta deposit', 200000)):
            Account.objects.create(user=self.user, name=name, account_type='FD', balance=amount, currency='₹', deposit_principal=amount, deposit_rate=Decimal('7'),
                                   deposit_start_date=self.today - timedelta(days=100), deposit_maturity_date=self.today + timedelta(days=265))
        page = self.phone('holding-list')
        self.assertFalse(page.locator('main [data-iv-filter-count]').is_visible())
        page.click('#iv-tab-deposits')
        page.click('main [data-tx-filter]')
        page.wait_for_selector('.tmr-filter-sheet')
        page.locator('.tmr-sheet-sort', has_text='Name, Z to A').click()
        page.click('.tmr-sheet-apply')
        page.wait_for_url('**sort=deposits.**')
        page.wait_for_selector('main [data-iv-filter-count]:not(.d-none)')
        self.assertEqual(page.locator('main [data-iv-filter-count]').inner_text(), '1')
        page.click('main [data-tx-filter]')
        page.wait_for_selector('.tmr-filter-sheet')
        self.assertEqual(page.locator('.tmr-sheet-sort[aria-pressed="true"]').inner_text(), 'Name, Z to A')
        page.click('.tmr-sheet-clear')
        page.wait_for_selector('main [data-iv-filter-count].d-none', state='attached')

    def test_the_header_fits_a_narrow_phone_in_every_language(self):
        for language in ('en', 'hi', 'mr'):
            UserProfile.objects.filter(user=self.user).update(language=language)
            page = self.new_page(self.user, phone=True)
            page.set_viewport_size({'width': 320, 'height': 640})
            for name in ('budget', 'analytics', 'holding-list', 'loan-list', 'currency-settings', 'language-settings', 'upload'):
                with self.subTest(f'{language} {name}'):
                    self.open(page, reverse(name))
                    self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 320)

    # ── Loans ───────────────────────────────────────────────────────
    def test_loans_say_what_was_paid_in_plain_lines(self):
        Loan.objects.create(user=self.user, name='Car loan', loan_type='CAR', initial_principal=Decimal('100000'), duration_months=12, start_date=self.today, currency='₹')
        page = self.phone('loan-list')
        self.assertIn('Still to repay', page.locator('#loans-paid-phone').inner_text())
        self.assertIn('1,00,000', page.locator('#loans-paid-phone').inner_text())
        self.assertFalse(page.locator('#portfolioBreakdownChart').is_visible())

    # ── Reconcile and Import are full-screen forms ──────────────────
    def test_reconcile(self):
        page = self.phone('account-reconcile', self.bank.uuid)
        self.assertFalse(page.locator('.mobile-bottom-nav').is_visible())
        button = page.locator('.phone-form-actions button').bounding_box()
        self.assertGreater(button['y'] + button['height'], page.viewport_size['height'] - 40)
        page.fill('[name="statement_date"]', self.today.isoformat())
        page.fill('[name="statement_balance"]', '1')
        with page.expect_navigation():
            page.locator('.phone-form-actions button').click()
        page.get_by_role('button', name='Leave it open').click()
        page.wait_for_url(lambda url: 'reconcile/confirm' not in url)
        self.wait_until(lambda: AccountReconciliation.objects.filter(account=self.bank).exists() or page.wait_for_timeout(50), 'the check is saved')

    def test_closing_reconcile_goes_back_to_the_account(self):
        page = self.phone('account-reconcile', self.bank.uuid)
        page.locator('.phone-form-close').click()
        page.wait_for_url('**' + reverse('account-detail', args=[self.bank.uuid]))

    def test_import_from_choosing_the_statement_to_the_saved_rows(self):
        page = self.phone('upload')
        self.assertFalse(page.locator('.mobile-bottom-nav').is_visible())
        with page.expect_file_chooser() as chooser:
            page.locator('label.import-file').click()
        rows = f'Date,Description,Amount\n{self.today.isoformat()},Tea stall,40\n{self.today.isoformat()},Bus pass,60\n'
        chooser.value.set_files({'name': 'december.csv', 'mimeType': 'text/csv', 'buffer': rows.encode()})
        self.assertEqual(page.locator('[data-import-file]').inner_text(), 'december.csv')
        page.evaluate("""id => { const s = document.getElementById('account'); s.value = id; s.dispatchEvent(new Event('change', { bubbles: true })); }""", str(self.bank.pk))
        page.locator('.phone-form-actions .btn-action-primary').click()
        page.wait_for_selector('.import-bar')
        bar = page.locator('.import-bar').bounding_box()
        self.assertGreater(bar['y'] + bar['height'], page.viewport_size['height'] - 40)
        with page.expect_navigation():
            page.locator('.import-bar [data-import-submit]').click()
        self.assertEqual(Expense.objects.filter(user=self.user, description__in=['Tea stall', 'Bus pass']).count(), 2)
        page.locator('.phone-form-link').click()
        page.wait_for_url('**' + reverse('import-history'))

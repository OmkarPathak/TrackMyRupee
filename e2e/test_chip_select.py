"""Chips over the hidden selects: tapping one sets the real select, and the page's own scripts react as they did to the dropdown."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user


class ChipTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('chipper-e2e')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 50000)

    def test_income_source_chips_set_the_select_and_show_the_refund_box(self):
        page = self.new_page(self.user)
        self.open(page, reverse('income-create'))
        page.click('[data-chip-value="Freelance / Consulting"]')
        self.assertEqual(page.input_value('#id_source_type'), 'Freelance / Consulting')
        self.assertTrue(page.locator('[data-chip-value="Freelance / Consulting"].active').is_visible())
        self.assertFalse(page.locator('#refund-for-container').is_visible())
        page.click('[data-chip-value="Refund / Reimbursement"]')
        self.assertEqual(page.input_value('#id_source_type'), 'Refund / Reimbursement')
        self.assertTrue(page.locator('#refund-for-container').is_visible())          # (the page's own script heard the change)

    def test_an_income_is_saved_from_the_chips(self):
        from expenses.models import Income
        page = self.new_page(self.user)
        self.open(page, reverse('income-create'))
        page.fill('#id_amount', '1200')
        page.click('[data-chip-value="Rental Income"]')
        page.locator('form button[type="submit"]:visible').first.click()
        self.wait_until(lambda: Income.objects.filter(user=self.user, source_type='Rental Income').exists(), 'the income was not saved')

    def test_recurring_chips_drive_the_page(self):
        page = self.new_page(self.user)
        self.open(page, reverse('recurring-create'))
        page.click('[data-chip-value="INCOME"]')
        self.assertEqual(page.input_value('#id_transaction_type'), 'INCOME')
        self.assertEqual(page.evaluate("document.getElementById('sourceGroup').style.display"), 'block')   # (toggleFields ran; the group is on a later step)
        page.click('[data-chip-value="EXPENSE"]')
        self.assertEqual(page.evaluate("document.getElementById('sourceGroup').style.display"), 'none')
        page.evaluate("document.getElementById('step1Content').classList.add('d-none'); document.getElementById('step2Content').classList.remove('d-none')")   # (the frequency is on step 2)
        page.click('[data-chip-more]')
        page.click('[data-chip-value="BIWEEKLY"]')
        self.assertEqual(page.input_value('#id_frequency'), 'BIWEEKLY')
        page.click('[data-chip-value="MONTHLY"]')
        self.assertEqual(page.evaluate("document.getElementById('monthlyOptionsGroup').style.display"), 'block')   # (toggleMonthlyOptions ran)
        page.focus('[data-chip-value="MONTHLY"]')
        page.keyboard.press('ArrowRight')
        self.assertEqual(page.input_value('#id_frequency'), 'QUARTERLY')

    def test_loan_type_chips(self):
        page = self.new_page(self.user)
        self.open(page, reverse('loan-create'))
        page.click('[data-chip-value="CAR"]')
        self.assertEqual(page.input_value('#id_loan_type'), 'CAR')

    def test_phone_layout(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('income-create'))
        page.locator('.tmr-chip-select').first.scroll_into_view_if_needed()
        self.assertEqual(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), True)

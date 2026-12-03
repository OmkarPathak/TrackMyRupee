"""The FD form: typing a tenure in days or months fills in the maturity date."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_user


class DepositTenureHelperTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('tenureuser')

    def open_fd_form(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-create') + '?type=FD')
        page.fill('#id_name', 'Tenure FD')
        page.click('#nextBtn')                                    # step 2: the deposit terms
        page.fill('#id_deposit_start_date', '2026-01-10')
        return page

    def test_181_days_fills_in_the_maturity_date(self):
        page = self.open_fd_form()
        page.fill('#deposit-tenure-days', '181')
        self.assertEqual(page.input_value('#id_deposit_maturity_date'), '2026-07-10')

    def test_a_length_chip_lands_on_the_same_day_or_the_last_day_of_a_short_month(self):
        page = self.open_fd_form()
        page.click('button[data-tenure-months="12"]')
        self.assertEqual(page.input_value('#id_deposit_maturity_date'), '2027-01-10')
        page.fill('#id_deposit_start_date', '2026-08-31')
        page.click('button[data-tenure-months="6"]')
        self.assertEqual(page.input_value('#id_deposit_maturity_date'), '2027-02-28')
        page.click('button[data-tenure-months="60"]')
        self.assertEqual(page.input_value('#id_deposit_maturity_date'), '2031-08-31')

    def test_the_tenure_box_is_not_part_of_what_is_saved(self):
        page = self.open_fd_form()
        sent = page.evaluate("Array.from(new FormData(document.querySelector('#id_deposit_maturity_date').form).keys())")
        self.assertIn('deposit_maturity_date', sent)
        self.assertFalse([k for k in sent if 'tenure' in k], sent)

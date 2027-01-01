"""The pills of the chosen filters: the value alone, its field named only where the value does not say it, shaped like the inputs."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user


class FilterPillTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('piller')
        self.bank = make_account(self.user, 'Everyday Bank', 'SAVINGS_ACCOUNT', 90000)
        self.other = make_account(self.user, 'Rainy Day', 'SAVINGS_ACCOUNT', 5000)

    def pill(self, page, key):
        return page.locator(f'.tmr-chip[data-filter-key="{key}"]')

    def words(self, page, key):
        return ' '.join(self.pill(page, key).inner_text().split())

    def test_a_pill_shows_its_value_and_still_names_its_field_to_a_screen_reader(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('all-transactions') + '?type=ACCOUNT_TRANSFER')
        self.assertEqual(self.words(page, 'type'), 'Account transfers')
        self.assertEqual(self.pill(page, 'type').locator('.tmr-chip-value-btn').get_attribute('aria-label'), 'Transaction Type: Account transfers')
        self.assertEqual(self.pill(page, 'type').locator('.tmr-chip-remove-btn').get_attribute('aria-label'), 'Remove: Transaction Type')

    def test_a_value_that_does_not_say_what_it_filters_keeps_the_name(self):
        page = self.new_page(self.user)
        self.open(page, reverse('transfer-list') + f'?from_account={self.bank.id}&to_account={self.other.id}&amount_range=500 to 2,000')
        self.wait_until(lambda: self.words(page, 'from_account') == 'From Account Everyday Bank', 'the sending account is not named')
        self.wait_until(lambda: self.words(page, 'to_account') == 'To Account Rainy Day', 'the receiving account is not named')
        self.assertEqual(self.words(page, 'amount_range'), 'Amount 500 to 2,000')

    def test_a_pill_has_the_corners_of_the_search_box(self):
        page = self.new_page(self.user)
        self.open(page, reverse('expense-list') + '?payment_method=UPI')
        corner = 'e => getComputedStyle(e).borderTopLeftRadius'
        self.assertEqual(self.pill(page, 'payment_method').evaluate(corner), page.locator('.tmr-search-box input').first.evaluate(corner))

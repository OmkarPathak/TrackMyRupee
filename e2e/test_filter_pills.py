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

    def three(self):
        return reverse('transfer-list') + f'?from_account={self.bank.id}&to_account={self.other.id}&amount_range=500 to 2,000'

    def test_three_filters_are_one_line_on_a_phone_and_open_to_the_pills(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, self.three())
        summary, clear, less = page.locator('.tmr-chip-summary'), page.get_by_role('button', name='Clear all'), page.locator('.tmr-chips-less')
        self.wait_until(lambda: ' '.join(summary.inner_text().split()) == '3 filters Everyday Bank, Rainy Day, 500 to 2,000', 'the values are not named')
        self.assertEqual(summary.locator('button').get_attribute('aria-label'),
                         '3 filters. From Account: Everyday Bank, To Account: Rainy Day, Amount: 500 to 2,000')
        self.assertFalse(self.pill(page, 'to_account').is_visible())
        a, b = summary.bounding_box(), clear.bounding_box()
        self.assertLess(abs(a['y'] + a['height'] / 2 - b['y'] - b['height'] / 2), 4)           # one line, all of it on the screen
        self.assertLessEqual(b['x'] + b['width'], page.viewport_size['width'])

        summary.locator('button').tap()
        self.assertTrue(self.pill(page, 'to_account').is_visible())
        self.assertFalse(summary.is_visible())
        less.tap()
        self.assertTrue(summary.is_visible())
        self.assertFalse(less.is_visible())

    def test_opened_pills_stay_open_while_filters_are_taken_off(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, self.three())
        page.locator('.tmr-chip-summary button').tap()
        self.open(page, self.three())
        self.assertTrue(self.pill(page, 'to_account').is_visible())
        self.pill(page, 'amount_range').locator('.tmr-chip-remove-btn').tap()
        self.wait_until(lambda: 'amount_range' not in page.url and self.pill(page, 'amount_range').count() == 0, 'the filter was not taken off')
        self.assertTrue(self.pill(page, 'to_account').is_visible())
        self.assertEqual(page.locator('.tmr-chip-summary').count(), 0)                         # two filters: nothing to fold
        self.open(page, self.three())
        self.assertTrue(page.locator('.tmr-chip-summary').is_visible())

    def test_a_computer_shows_every_pill(self):
        page = self.new_page(self.user)
        self.open(page, self.three())
        for key in ('from_account', 'to_account', 'amount_range'):
            self.assertTrue(self.pill(page, key).is_visible(), key)
        self.assertFalse(page.locator('.tmr-chip-summary').is_visible())
        self.assertFalse(page.locator('.tmr-chips-less').is_visible())

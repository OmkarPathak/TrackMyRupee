"""On a phone, Search in the bar at the top opens where it was tapped: the page under it does not move."""
from django.urls import reverse
from django.utils import timezone

from expenses.models import Expense, UserProfile

from .base import E2ETestCase, make_account, make_user


class SearchInTheBarTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('searcher')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)
        account = make_account(self.user, 'Axis Bank')
        for n in range(24):
            Expense.objects.create(user=self.user, account=account, date=timezone.localdate(), amount=100 + n, currency='₹',
                                   base_amount=100 + n, category='Food', description=f'Petrol {n}' if n % 12 == 0 else f'Lunch {n}')
        self.page = self.new_page(self.user, phone=True)

    def y(self):
        return self.page.evaluate('Math.round(scrollY)')

    def scroll_down(self, name):
        self.open(self.page, reverse(name))
        self.page.evaluate('window.scrollTo({top: 500, behavior: "instant"})')
        self.page.wait_for_selector('.phone-bar.is-on [data-tx-search]')
        self.page.evaluate("window.moves = []; addEventListener('scroll', () => window.moves.push(scrollY))")

    def test_it_opens_in_place_and_cancel_leaves_the_page_where_it_was(self):
        for name in ('all-transactions', 'expense-list'):
            with self.subTest(page=name):
                self.scroll_down(name)
                self.page.tap('.phone-bar [data-tx-search]')
                self.page.wait_for_function("document.activeElement.matches('.tmr-search-input')")
                self.page.wait_for_timeout(300)
                box = self.page.locator('.tmr-search-input').bounding_box()
                self.assertAlmostEqual(box['y'] + box['height'] / 2, 26, delta=2)              # in the middle of the bar
                self.page.tap('.tx-search-cancel')
                self.page.wait_for_selector('.phone-bar.is-on [data-tx-search]')
                self.assertEqual((self.page.evaluate('window.moves'), self.y()), ([], 500))

    def test_what_is_found_is_shown_from_the_top_and_cancel_goes_back(self):
        self.scroll_down('all-transactions')
        self.page.tap('.phone-bar [data-tx-search]')
        self.page.keyboard.type('Petrol')
        self.page.wait_for_function("document.querySelectorAll('main .tx-row').length === 2 && scrollY === 0 && document.activeElement.matches('.tmr-search-input') && !document.documentElement.matches('.tx-search-pinned')")
        title, box = self.page.locator('main h1:visible').bounding_box(), self.page.locator('.tmr-search-input').bounding_box()
        self.assertGreaterEqual(box['y'], title['y'] + title['height'])                 # its usual place, under the title
        self.page.tap('.tx-search-cancel')
        self.page.wait_for_function("document.querySelectorAll('main .tx-row').length > 2 && Math.round(scrollY) === 500")

    def test_at_the_top_of_the_page_it_opens_under_the_title(self):
        self.open(self.page, reverse('all-transactions'))
        self.page.tap('main [data-tx-search]')
        self.page.wait_for_function("document.activeElement.matches('.tmr-search-input')")
        title, box = self.page.locator('main h1:visible').bounding_box(), self.page.locator('.tmr-search-input').bounding_box()
        self.assertGreaterEqual(box['y'], title['y'] + title['height'])
        self.assertEqual(self.y(), 0)

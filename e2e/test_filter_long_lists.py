"""A filter with many values opens with the 7 used last and a search box; "Show more" brings the rest."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Expense

NAMES = ['Cab', 'Clothing', 'Food', 'Fuel', 'Gadgets', 'Groceries', 'Insurance', 'Medicines', 'Shopping', 'Travel', 'Vacation', 'Watch']
RECENT = ['Watch', 'Vacation', 'Travel', 'Shopping', 'Medicines', 'Insurance', 'Groceries']


class LongFilterListTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('sifter')
        bank = make_account(self.user, 'Everyday Bank', 'SAVINGS_ACCOUNT', 90000)
        today = timezone.localdate()
        for i, name in enumerate(NAMES):      # Watch was used last, Cab longest ago
            Expense.objects.create(user=self.user, date=today - timedelta(days=len(NAMES) - i), amount=100, description=f'{name} bill',
                                   category=name, account=bank)

    def sheet(self, query='?time_period=all'):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('expense-list') + query)
        page.click('[data-tx-filter]:visible')
        page.wait_for_selector('.tmr-filter-sheet .tmr-sheet-body')
        self.group = page.locator('.tmr-sheet-group', has=page.locator('.tmr-sheet-label', has_text='Category'))
        head = self.group.locator('.tmr-sheet-head')
        if head.get_attribute('aria-expanded') != 'true':
            head.click()
        self.group.locator('.tmr-sheet-search').wait_for(state='visible')
        return page

    def pills(self):
        return self.group.locator('.tmr-sheet-chip:not([hidden])').all_inner_texts()

    def test_a_phone_shows_the_seven_used_last_and_the_rest_on_request(self):
        page = self.sheet()
        self.assertEqual(self.pills(), RECENT)
        self.group.locator('.tmr-sheet-more').click()
        self.assertEqual(self.pills(), RECENT + ['Bills', 'Cab', 'Clothing', 'Food', 'Fuel', 'Gadgets'])
        self.group.locator('.tmr-sheet-chip', has_text='Fuel').click()
        self.group.locator('.tmr-sheet-more').click()               # Show less keeps the one just chosen in view
        self.assertEqual(self.pills(), RECENT + ['Fuel'])
        page.wait_for_selector('.tmr-sheet-apply:has-text("1 result")')
        page.click('.tmr-sheet-apply')
        page.wait_for_url('**category=Fuel**')

    def test_a_phone_searches_every_value_and_goes_back_to_seven(self):
        self.sheet()
        search, more = self.group.locator('.tmr-sheet-search'), self.group.locator('.tmr-sheet-more')
        search.fill('ga')
        self.assertEqual(self.pills(), ['Gadgets'])
        self.assertFalse(more.is_visible())
        search.fill('')
        self.assertEqual(self.pills(), RECENT)
        self.assertTrue(more.is_visible())

    def test_a_chosen_value_is_among_the_first_even_when_it_is_old(self):
        self.sheet('?time_period=all&category=Cab')
        self.assertEqual(self.pills(), ['Cab'] + RECENT[:6])

    def test_a_tapped_pill_keeps_its_shape(self):
        page = self.sheet()
        pill = self.group.locator('.tmr-sheet-chip', has_text='Travel')
        look = "e => { const s = getComputedStyle(e); return [s.backgroundColor, s.borderTopColor, s.color]; }"
        before = pill.evaluate(look)
        pill.click()
        pill.click()                                               # chosen and let go; the last place tapped still counts as hover
        pill.hover()
        page.wait_for_timeout(300)
        self.assertEqual(pill.evaluate(look), before)

    def test_the_menu_on_a_computer_does_the_same(self):
        page = self.new_page(self.user)
        self.open(page, reverse('expense-list') + '?time_period=all&category=Cab')
        page.click('.tmr-chip .tmr-chip-value-btn')
        items = page.locator('.tmr-popover-list .tmr-popover-item')
        page.wait_for_selector('.tmr-popover-more')
        self.assertEqual([t.strip() for t in items.all_inner_texts()], ['Cab'] + RECENT[:6])
        page.click('.tmr-popover-more')
        self.assertEqual(items.count(), len(NAMES) + 1)          # (and Bills, which every account starts with)
        page.fill('.tmr-popover-search', 'fu')
        self.wait_until(lambda: [t.strip() for t in items.all_inner_texts()] == ['Fuel'], 'the search did not narrow the list')
        items.first.click()
        page.wait_for_url('**category=Fuel**')
        self.assertIn('category=Cab', page.url)

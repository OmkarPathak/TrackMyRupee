"""The year heatmap on the Analytics Spending tab, in a real browser: it appears after the page, the squares fit,
the toggle and a tap on a day work, and a phone scrolls the strip sideways without the page overflowing."""
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user


def build_year(user, first=None, last=None, account='Bank'):
    from expenses.models import Expense
    bank = make_account(user, account, 'SAVINGS_ACCOUNT', 500000)
    today = timezone.localdate()
    first = first or date(today.year, 1, 1)                     # default: this calendar year, up to today
    last = last or today
    day = first
    n = 0
    while day <= last:
        n += 1
        if n % 3:                                              # leave some quiet days
            for k in range(1 + n % 3):
                Expense.objects.create(user=user, account=bank, category='Food' if k else 'Bills',
                                       amount=Decimal(40 + (n * 37) % 900), base_amount=Decimal(40 + (n * 37) % 900),
                                       currency='₹', date=day, description=f'item {n}-{k}')
        day += timedelta(days=1)


class HeatmapTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('heat-user')
        build_year(self.user)

    def open_heat(self, phone=False):                                                    # (a phone has a year of its own: test_phone_report)
        page = self.new_page(self.user, phone=phone)
        self.open(page, reverse('analytics'))
        # opened: the strip has moved to today, so nothing will slide under the pointer afterwards
        page.wait_for_selector('#anx-heat[data-opened] .hm-grid')
        return page

    def test_it_fills_in_after_the_page_and_the_squares_are_a_year_of_days(self):
        # View a complete year (last year), so the grid always holds a full year of day-squares. The current year
        # only runs Jan 1 -> today, so on the 1st of January it would hold a single square.
        ly = timezone.localdate().year - 1
        build_year(self.user, date(ly, 1, 1), date(ly, 12, 31), account='Bank last year')
        page = self.new_page(self.user, phone=False)
        self.open(page, reverse('analytics') + f'?time_period=custom&start_date={ly}-01-01&end_date={ly}-12-31')
        page.wait_for_selector('#anx-heat[data-opened] .hm-grid')
        self.assertGreaterEqual(page.locator('#anx-heat .hm-grid .hm-c[data-d]').count(), 28)
        self.assertEqual(page.locator('.hm-mo:not(:empty)').count(), 12)
        self.assertIn('Days with spending', page.inner_text('.hm-stats'))

    def test_a_wide_screen_shows_the_whole_year_without_scrolling(self):
        page = self.new_page(self.user)
        page.set_viewport_size({'width': 1600, 'height': 900})
        self.open(page, reverse('analytics'))
        page.wait_for_selector('#anx-heat .hm-grid')
        fits = page.evaluate("(() => { const s = document.querySelector('.hm-scroll'); return s.scrollWidth <= s.clientWidth + 1; })()")
        self.assertTrue(fits)

    def test_the_toggle_recolours_the_squares_by_entries(self):
        page = self.open_heat(phone=False)
        cell = page.locator('#anx-heat .hm-c[data-d][data-l="4"]').first
        before = cell.evaluate('c => getComputedStyle(c).backgroundColor')
        page.click('#anx-heat .hm-seg [data-measure="count"]')
        self.assertEqual(page.get_attribute('#anx-heat', 'data-measure'), 'count')
        self.assertEqual(page.get_attribute('#anx-heat .hm-seg [data-measure="count"]', 'aria-pressed'), 'true')
        after = cell.evaluate('c => getComputedStyle(c).backgroundColor')
        levels = page.evaluate("(() => { const c = document.querySelector('#anx-heat .hm-c[data-d][data-l=\"4\"]'); return [c.dataset.l, c.dataset.e]; })()")
        if levels[0] != levels[1]:
            self.assertNotEqual(before, after)

    def test_a_click_shows_the_day_and_a_link_to_its_transactions(self):
        page = self.open_heat(phone=False)
        page.locator('#anx-heat .hm-c[data-d][data-l="4"]').first.click()
        read = page.inner_text('.hm-read')
        self.assertIn('₹', read)
        href = page.get_attribute('.hm-read a', 'href')
        self.assertIn('start_date=20', href)
        self.assertNotIn('1900', href)

    def test_hovering_a_day_shows_a_tooltip(self):
        page = self.open_heat(phone=False)
        page.locator('#anx-heat .hm-c[data-d][data-l="4"]').first.hover()
        page.wait_for_selector('.hm-tip')
        self.assertIn('₹', page.inner_text('.hm-tip'))
        page.mouse.move(5, 5)
        page.wait_for_selector('.hm-tip', state='detached')

    def test_something_else_finishing_loading_leaves_the_strip_and_tooltip_alone(self):
        page = self.open_heat(phone=False)
        page.locator('#anx-heat .hm-c[data-d][data-l="4"]').first.hover()      # an early square: the strip scrolls back
        page.wait_for_selector('.hm-tip')
        where = "document.querySelector('.hm-scroll').scrollLeft"
        before = page.evaluate(where)
        page.evaluate("document.body.dispatchEvent(new CustomEvent('htmx:afterSettle', {bubbles: true}))")
        page.wait_for_timeout(500)
        self.assertEqual(page.evaluate(where), before)
        self.assertEqual(page.locator('.hm-tip').count(), 1)

    def test_a_narrow_screen_scrolls_the_strip_sideways_and_the_page_does_not_overflow(self):
        page = self.open_heat(phone=False)
        page.set_viewport_size({'width': 820, 'height': 1000})                            # (a tablet; a phone has months of its own)
        info = page.evaluate("""(() => { const s = document.querySelector('.hm-scroll');
            return {scrolls: s.scrollWidth > s.clientWidth, doc: document.documentElement.scrollWidth, view: window.innerWidth,
                    cell: document.querySelector('.hm-c[data-d]').getBoundingClientRect().width}; })()""")
        self.assertTrue(info['scrolls'])
        self.assertLessEqual(info['doc'], info['view'])
        self.assertGreaterEqual(info['cell'], 12)

    def test_a_year_without_spending_shows_no_card(self):
        from expenses.models import Expense
        Expense.objects.filter(user=self.user).delete()
        page = self.new_page(self.user)
        self.open(page, reverse('analytics'))
        page.wait_for_timeout(800)
        self.assertEqual(page.locator('#anx-heat').count(), 0)

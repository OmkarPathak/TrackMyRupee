"""The Calendar on a phone: the tapped day shows under the grid without moving the page, a swipe turns the month, each day is a
tick or its amounts, and a search lists what it found."""
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from expenses.models import Expense, Income

from .base import E2ETestCase, make_account, make_user


class CalendarOnAPhoneTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('month-reader')
        self.bank = make_account(self.user, 'Axis Bank')
        # last month, so that every day is in the past whatever the date
        first = timezone.localdate().replace(day=1)
        self.month = (first - timedelta(days=1)).replace(day=1)
        self.before = (self.month - timedelta(days=1)).replace(day=1)
        type(self.user).objects.filter(pk=self.user.pk).update(date_joined=timezone.now() - timedelta(days=120))
        for day, amount, name in ((3, 1551, 'Petrol'), (9, 21141, 'School fees'), (20, 214, 'Petrol')):
            Expense.objects.create(user=self.user, account=self.bank, date=self.month.replace(day=day), amount=Decimal(amount),
                                   base_amount=Decimal(amount), currency='₹', category='Travel', description=name)
        self.page = self.new_page(self.user, phone=True)
        self.open(self.page, self.url(self.month))

    def url(self, month):
        return reverse('calendar-month', args=[month.year, month.month])

    def day(self, n):
        return f'.cal-cell[data-date="{self.month.replace(day=n).isoformat()}"]'

    def month_is(self, month: date):
        self.page.wait_for_function('path => location.pathname === path && document.querySelector(`.cal-cell[data-date^="${path.split("/")[2]}-${path.split("/")[3].padStart(2, "0")}"]`)', arg=self.url(month))

    def swipe(self, start, end, y=320):
        touch = self.page.context.new_cdp_session(self.page)
        touch.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': start, 'y': y}]})
        for step in range(1, 7):
            touch.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [{'x': start + (end - start) * step / 6, 'y': y}]})
        touch.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})

    def test_a_tapped_day_shows_under_the_grid_and_the_page_stays(self):
        self.page.evaluate("window.moves = 0; addEventListener('scroll', () => window.moves++)")
        self.page.tap(self.day(9))
        self.page.wait_for_selector('#cal-day-panel .cal-row:has-text("School fees")')
        self.page.wait_for_timeout(400)
        self.assertEqual(self.page.evaluate('window.moves'), 0)
        row = self.page.locator('#cal-day-panel .cal-row').bounding_box()
        self.assertLess(row['y'], self.page.locator('#global-fab').bounding_box()['y'])      # seen without scrolling

    def test_a_swipe_turns_the_month_and_a_short_one_does_not(self):
        self.swipe(200, 170)
        self.page.wait_for_timeout(300)
        self.month_is(self.month)
        self.swipe(100, 300)
        self.month_is(self.before)
        self.swipe(300, 100)
        self.month_is(self.month)

    def test_a_swipe_the_moment_a_month_arrives_still_turns_it(self):
        """The arrows are wired up a moment after the month is drawn. A swipe in between was lost, and no later one worked either."""
        self.page.evaluate("""() => {
            const swipe = (from, to) => {
                const month = document.querySelector('.cal-month');
                const at = x => [new Touch({ identifier: 1, target: month, clientX: x, clientY: 320 })];
                const send = (name, touches) => month.dispatchEvent(new TouchEvent(name, { bubbles: true, touches }));
                send('touchstart', at(from)); send('touchmove', at(to)); send('touchend', []);
            };
            const old = document.getElementById('calendar-shell');
            new MutationObserver((_, watch) => {
                const now = document.getElementById('calendar-shell');
                if (!now || now === old) return;
                watch.disconnect();
                window.swipedBack = true;
                swipe(300, 100);
            }).observe(document.body, { childList: true, subtree: true });
            swipe(100, 300);
        }""")
        self.page.wait_for_function('window.swipedBack')
        self.month_is(self.month)
        self.swipe(100, 300)
        self.month_is(self.before)

    def test_a_month_takes_a_touch_the_moment_it_arrives(self):
        """The list being replaced is marked busy, which ignores touches; the new one started with that mark, and a swipe went past it."""
        self.page.evaluate("""() => {
            const old = document.getElementById('calendar-shell');
            new MutationObserver((_, watch) => {
                const now = document.getElementById('calendar-shell');
                if (!now || now === old) return;
                watch.disconnect();
                window.touched = Boolean(document.elementFromPoint(300, 320).closest('.cal-month'));
            }).observe(document.body, { childList: true, subtree: true });
        }""")
        self.swipe(100, 300)
        self.page.wait_for_function('window.touched !== undefined')
        self.assertTrue(self.page.evaluate('window.touched'))

    def test_ticks_or_amounts_is_remembered(self):
        tick, amount = f'{self.day(9)} .cal-coin', f'{self.day(9)} .cal-amts'
        self.assertEqual((self.page.is_visible(tick), self.page.is_visible(amount)), (True, False))
        self.page.tap('[data-show-as="amounts"]')
        self.assertEqual((self.page.is_visible(tick), self.page.inner_text(amount).strip()), (False, '21.1K'))
        self.open(self.page, self.url(self.month))
        self.assertTrue(self.page.is_visible(amount))
        self.assertEqual(self.page.get_attribute('[data-show-as="amounts"]', 'aria-pressed'), 'true')
        self.page.tap('[data-show-as="ticks"]')
        self.assertTrue(self.page.is_visible(tick))

    def test_a_search_lists_what_it_found_and_a_day_narrows_it(self):
        self.page.tap('main [data-tx-search]')
        self.page.keyboard.type('petrol')
        self.page.wait_for_function("document.querySelectorAll('.cal-found .cal-row').length === 2")
        self.page.tap(self.day(20))
        self.page.wait_for_selector('#cal-day-panel .cal-row')
        self.assertFalse(self.page.is_visible('.cal-found'))
        self.page.tap(self.day(20))
        self.page.wait_for_selector('.cal-found .cal-row')
        self.page.tap('.tx-search-cancel')
        self.page.wait_for_function("!document.querySelector('.cal-found') && document.querySelector('.cal-sum').getClientRects().length")

    def test_a_payday_shows_its_star_and_no_tick(self):
        Income.objects.create(user=self.user, account=self.bank, date=self.month.replace(day=5), amount=Decimal(90000),
                              base_amount=Decimal(90000), currency='₹', source='Salary', source_type='Salary')
        self.open(self.page, self.url(self.month))
        self.assertTrue(self.page.locator(f'{self.day(5)} .cal-star').is_visible())
        self.assertFalse(self.page.locator(f'{self.day(5)} .cal-coin').is_visible())
        self.assertFalse(self.page.locator(f'{self.day(5)} .cal-dots').is_visible())

    def test_a_large_screen_has_one_number_a_day_and_does_not_stretch(self):
        Income.objects.create(user=self.user, account=self.bank, date=self.month.replace(day=9), amount=Decimal(500),
                              base_amount=Decimal(500), currency='₹', source='Refund', source_type='Other')
        page = self.new_page(self.user)
        page.set_viewport_size({'width': 1920, 'height': 1080})
        self.open(page, self.url(self.month))
        day = page.locator(self.day(9))
        self.assertEqual(day.locator('.cal-lines').inner_text().strip(), '₹21,141')      # the money in is a dot
        self.assertTrue(day.locator('.cal-dots').is_visible())
        self.assertFalse(day.locator('.cal-coin').is_visible())
        self.assertTrue(page.locator(f'{self.day(15)} .cal-coin.is-blank').is_visible())
        self.assertLess(page.locator('.cal-month').bounding_box()['width'], 800)
        page.locator(self.day(20)).click()
        page.wait_for_selector('#cal-day-panel >> text=₹214')

    def test_what_the_signs_mean(self):
        self.page.tap('.cal-days-key')
        self.page.wait_for_selector('#calKeySheet.show :text("Tap the day to fill it in")')

    def test_a_blank_day_can_be_filled_after_the_add_income_sheet_was_opened(self):
        """That sheet's script used to take the place of the one that writes amounts, and the page could not be drawn again."""
        self.page.tap('#global-fab')
        self.page.tap('#addActionsSheet.show [data-money-sheet="income"], #addActionsSheet.show [data-day-drawer="income"], #addActionsSheet.show a:has-text("Income")')
        self.page.wait_for_selector('#tmr-money-sheet.show')
        self.assertEqual(self.page.evaluate("[typeof TMRMoney.open, TMRMoney.format('21141', '₹')]"), ['function', '21,141'])

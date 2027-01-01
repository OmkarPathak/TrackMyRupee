"""Home and Analytics on a phone: what each shows first, and the screens behind "Look closer"."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user

SHELL = '#analytics-shell'
LAST = '?time_period=last_month'


class Base(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.models import Expense, Income
        self.user = make_user('phone-report')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 300000)
        end = timezone.localdate().replace(day=1) - timedelta(days=1)                     # the last day of last month
        before = end.replace(day=1) - timedelta(days=1)
        for category, amount, when in (('Rent', 18000, end.replace(day=5)), ('Food', 6000, end.replace(day=12)), ('Food', 900, end.replace(day=20)),
                                       ('Travel', 3000, end.replace(day=21)), ('Fuel', 800, end.replace(day=22)), ('Books', 500, end.replace(day=23)),
                                       ('Gifts', 300, end.replace(day=24)), ('Rent', 30000, before)):
            Expense.objects.create(user=self.user, account=self.bank, amount=Decimal(amount), description=category, category=category, date=when, currency='₹')
        Income.objects.create(user=self.user, account=self.bank, amount=Decimal(90000), source='Salary', source_type='Salary', date=end.replace(day=1), currency='₹')

    def phone(self, path, **kwargs):
        page = self.new_page(self.user, phone=True)
        self.open(page, path)
        return page

    def ready(self, page, key):
        page.wait_for_selector(f'[data-card="{key}"][aria-busy="false"] .ps-figure')

    def fits(self, page):
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth - window.innerWidth'), 1)


class AnalyticsTests(Base):
    def test_the_figure_the_bars_and_five_categories_come_first(self):
        page = self.phone(reverse('analytics') + LAST)
        self.assertEqual(page.inner_text('.pr-overview .pr-figure'), '₹29,500')
        self.assertEqual(page.locator('.pr-overview .pr-bar').count(), 6)
        self.assertEqual(page.locator('.pr-overview .pr-share').count(), 5)
        self.assertEqual(page.locator('.anx-card:visible').count(), 0)                    # a computer's cards wait behind "Look closer"
        self.fits(page)

    def test_a_bar_moves_the_page_to_its_month(self):
        page = self.phone(reverse('analytics') + LAST)
        page.locator('.pr-overview .pr-bar').nth(3).click()
        page.wait_for_function("document.querySelector('.pr-overview .pr-figure').textContent.includes('30,000')")
        page.locator('.pr-overview .pr-bar').nth(4).click()
        page.wait_for_function("document.querySelector('.pr-overview .pr-figure').textContent.includes('29,500')")

    def test_look_closer_opens_a_screen_and_back_closes_it_where_they_were(self):
        page = self.phone(reverse('analytics') + LAST)
        row = page.locator('[data-screen-open="weekdays"]')
        row.scroll_into_view_if_needed()
        was = page.evaluate('scrollY')
        self.assertGreater(was, 100)
        self.assertEqual(page.locator('[data-card="weekdays"]').count(), 0)               # nothing of it is there until it is asked for
        row.click()
        self.ready(page, 'weekdays')
        self.assertGreater(page.locator('[data-card="weekdays"]').bounding_box()['width'], 300)
        self.assertEqual(page.inner_text('[data-screen-name]'), 'Days of the week')
        self.assertFalse(page.is_visible('.pr-overview'))
        self.assertEqual(page.evaluate('scrollY'), 0)
        page.go_back()
        page.wait_for_selector('.pr-overview')
        self.assertFalse(page.is_visible('[data-card="weekdays"]'))
        self.assertAlmostEqual(page.evaluate('scrollY'), was, delta=2)

    def test_the_back_button_on_the_screen_does_the_same(self):
        page = self.phone(reverse('analytics') + LAST)
        page.locator('[data-screen-open="payment"]').click()
        page.click('[data-screen-close]')
        page.wait_for_selector('.pr-overview')
        self.assertNotIn('#', page.url)

    def test_a_link_to_a_screen_opens_it_and_its_back_button_shows_the_page(self):
        page = self.phone(reverse('analytics') + LAST + '#categories')
        self.ready(page, 'categories')
        self.assertEqual(page.locator('[data-card="categories"] .pr-share').count(), 6)
        page.click('[data-screen-close]')
        self.assertTrue(page.is_visible('.pr-overview .pr-figure'))

    def test_every_look_closer_row_shows_something_on_every_tab(self):
        for name in ('analytics', 'analytics-cashflow', 'analytics-networth'):
            page = self.phone(reverse(name) + '?time_period=last_6_months')
            keys = page.evaluate("[...document.querySelectorAll('[data-screen-open]')].map(a => a.dataset.screenOpen)")
            self.assertTrue(keys, name)
            for key in keys:
                page.locator(f'[data-screen-open="{key}"]').click()
                self.ready(page, key)
                box = page.locator(f'[data-card="{key}"]').bounding_box()
                self.assertTrue(box['width'] > 250 and box['height'] > 150, (name, key, box))
                self.fits(page)
                page.go_back()
                page.wait_for_selector('.pr-overview')
            page.close()

    def test_a_category_opens_its_sheet(self):
        page = self.phone(reverse('analytics') + LAST)
        page.locator('.pr-overview .pr-share', has_text='Food').locator('[data-tx-open]').click()
        page.wait_for_selector('#txSheet.show')
        sheet = page.inner_text('#txSheet')
        for text in ('₹6,900', '₹6,000', '₹900', 'Set a limit', 'See all 2'):
            self.assertIn(text, sheet)
        page.click('#txSheet a:has-text("See all 2")')
        page.wait_for_url('**/transactions/**')
        self.assertIn('Food', page.inner_text('main'))

    def test_the_other_tabs_swap_in_with_their_own_figure(self):
        page = self.phone(reverse('analytics') + LAST)
        page.click('.tmr-tab[href*="cashflow"]')
        page.wait_for_selector(SHELL + '[data-tab="cashflow"] .pr-figure')
        self.assertEqual(page.inner_text('.pr-overview .pr-figure'), '₹60,500')
        page.click('.tmr-tab[href*="net-worth"]')
        page.wait_for_selector(SHELL + '[data-tab="networth"] .pr-own')
        self.fits(page)


class PagesTests(Base):
    """The pages behind "Look closer": each fetched when it is opened, and then used with a finger or a keyboard."""

    def asked(self, page):
        found = []
        page.on('request', lambda r: '/analytics/page/' in r.url and found.append(r.url))
        return found

    def test_a_page_is_asked_for_once_and_only_when_it_is_opened(self):
        page = self.new_page(self.user, phone=True)
        asked = self.asked(page)
        self.open(page, reverse('analytics') + LAST)
        page.wait_for_timeout(600)
        self.assertEqual(asked, [])
        for _again in range(2):
            page.locator('[data-screen-open="payment"]').click()
            self.ready(page, 'payment')
            page.click('[data-screen-close]')
        self.assertEqual(len(asked), 1)
        self.assertIn('/spend/payment/?time_period=last_month', asked[0])

    def test_a_page_that_does_not_arrive_can_be_asked_for_again(self):
        page = self.phone(reverse('analytics') + LAST)
        page.route('**/analytics/page/**', lambda route: route.fulfill(status=500, body='no'))
        page.locator('[data-screen-open="payment"]').click()
        page.wait_for_selector('[data-screen-retry]:visible')
        page.unroute('**/analytics/page/**')
        page.click('[data-screen-retry]')
        self.ready(page, 'payment')
        self.assertTrue(all('500' in e and '/analytics/page/spend/payment/' in e for e in self.server_errors), self.server_errors)
        self.server_errors.clear()                                                        # (the failure was this test's own)

    def test_a_bar_says_what_is_in_it(self):
        page = self.phone(reverse('analytics') + LAST + '#weekdays')
        self.ready(page, 'weekdays')
        bars, head = page.locator('[data-card="weekdays"] [data-pick]'), page.locator('[data-card="weekdays"] .ps-read__head:visible')
        said = set()
        for i in range(bars.count()):
            bars.nth(i).click()
            self.assertEqual(bars.nth(i).get_attribute('aria-pressed'), 'true')
            self.assertEqual(head.count(), 1)
            said.add(head.inner_text())
        self.assertEqual(len(said), 7)

    def test_a_finger_and_the_arrow_keys_move_along_the_line(self):
        page = self.phone(reverse('analytics-networth') + '?time_period=last_3_months#worth')
        self.ready(page, 'worth')
        line = page.locator('[data-card="worth"] [data-pick-line]')
        head = page.locator('[data-card="worth"] .ps-read__head:visible')
        line.focus()
        page.keyboard.press('Home')
        first = head.inner_text()
        page.keyboard.press('End')
        last = head.inner_text()
        self.assertNotEqual(first, last)
        box = line.bounding_box()
        page.mouse.move(box['x'] + box['width'] - 2, box['y'] + 40)
        page.mouse.down()
        page.mouse.move(box['x'] + 1, box['y'] + 40, steps=6)
        page.mouse.up()
        self.assertEqual(head.inner_text(), first)

    def test_the_year_opens_a_month_and_a_day_and_leads_to_its_entries(self):
        page = self.new_page(self.user, phone=True)
        heat = []
        page.on('request', lambda r: 'heatmap' in r.url and '/static/' not in r.url and heat.append(r.url))
        day = timezone.localdate().replace(day=1) - timedelta(days=1)
        day = day.replace(day=5)
        self.open(page, reverse('analytics') + LAST + '#year')
        self.ready(page, 'year')
        self.assertEqual(heat, [])                                                        # the computer's year is not fetched as well
        page.locator(f'[data-year-month="{day.month - 1}"]').click()
        page.locator(f'[data-day="{day.isoformat()}"]').click()
        self.assertIn('₹18,000', page.inner_text('[data-year-read]'))
        page.locator('[data-year-read] a').click()
        page.wait_for_url('**/transactions/**')
        self.assertIn('Rent', page.inner_text('main'))

    def test_other_dates_keep_the_page_open(self):
        page = self.phone(reverse('analytics') + LAST + '#categories')
        self.ready(page, 'categories')
        page.locator('[data-card="categories"] [data-tx-period]').click()
        page.locator('.tmr-time-popover >> text=Last 3 months').first.click()
        page.wait_for_url('**last_3_months**')
        page.wait_for_function("document.querySelector('[data-card=\"categories\"] .ps-figure')?.textContent.includes('59,500')")
        self.assertTrue(page.is_visible('[data-card="categories"]'))

    def test_what_looks_like_a_bill_can_be_added(self):
        from expenses.models import Expense
        end = timezone.localdate().replace(day=1)
        for _month in range(4):
            end = (end - timedelta(days=1)).replace(day=1)
            Expense.objects.create(user=self.user, account=self.bank, amount=Decimal(649), description='Gym', category='Health', date=end.replace(day=3), currency='₹')
        page = self.phone(reverse('analytics') + LAST + '#planned')
        self.ready(page, 'planned')
        page.locator('[data-card="planned"] .ps-add').first.click()
        page.wait_for_url('**recurring**')
        self.assertEqual(page.input_value('form [name="description"]'), 'Gym')
        self.assertIn('649', page.input_value('form [name="amount"]'))

    def test_every_page_fits_a_small_phone_in_every_language(self):
        keys = {'analytics': 'categories changes weekdays over-time payment planned budget year next', 'analytics-cashflow': 'income map compare',
                'analytics-networth': 'worth idle', 'home': 'pace'}
        for language in ('en', 'hi', 'mr'):
            self.user.profile.language = language
            self.user.profile.save()
            page = self.new_page(self.user, phone=True)
            page.set_viewport_size({'width': 320, 'height': 640})
            for name, all_keys in keys.items():
                self.open(page, reverse(name) + LAST)
                there = page.evaluate("[...document.querySelectorAll('[data-screen-open]')].map(a => a.dataset.screenOpen)")
                for key in (k for k in all_keys.split() if k in there):
                    page.evaluate('k => { location.hash = k; }', key)
                    self.ready(page, key)
                    self.fits(page)
            page.close()


class HomeTests(Base):
    def test_what_was_spent_comes_first_and_the_old_cards_do_not_show(self):
        page = self.phone(reverse('home') + LAST)
        self.assertEqual(page.inner_text('#home-phone-spent'), '₹29,500')
        self.assertIn('₹500', page.inner_text('#home-phone .pr-line'))                    # 29,500 against 30,000
        self.assertTrue(page.is_visible('#home-phone .pr-plot svg'))
        self.assertEqual(page.locator('.bento-metric-card:visible').count(), 0)
        self.assertEqual(page.locator('main h1:visible').inner_text(), 'Home')
        self.fits(page)

    def test_the_arrows_move_a_month(self):
        page = self.phone(reverse('home') + LAST)
        for arrow, shown in ((0, '30,000'), (1, '29,500')):
            page.click(f'.pr-steps a >> nth={arrow}')
            page.wait_for_function("text => document.querySelector('#home-phone-spent')?.textContent.includes(text)", arg=shown)
            page.wait_for_load_state('load')
            page.wait_for_timeout(700)                                                    # (the filter kept from before once took the page back to its month)
            self.assertIn(shown, page.inner_text('#home-phone-spent'))

    def test_the_arrows_move_a_month_on_a_computer_and_a_filter_added_there_stays_in_it(self):
        page = self.new_page(self.user)
        self.open(page, reverse('home') + LAST)
        page.click('.dashboard-nav-btn >> nth=0')
        page.wait_for_url('**month=**')
        page.wait_for_load_state('load')
        page.wait_for_timeout(700)
        month = page.url.split('?')[1]
        self.assertIn('month=', month)
        self.assertNotIn('This month', page.inner_text('.tmr-time-btn'))
        with page.expect_navigation(url='**category=Rent**', wait_until='load'):        # (the address changes first, then the page is asked for)
            page.evaluate("() => { const f = Object.values(window.__tmrFilterInstances)[0]; f.state.filters.category = ['Rent']; f.onStateChanged(); }")
        self.assertIn(month, page.url)
        page.wait_for_selector('.dashboard-nav-btn >> nth=1')
        self.open(page, reverse('home'))                                                  # back later: as it was left
        page.wait_for_url('**' + month + '**category=Rent**')

    def test_the_period_and_the_filter_open_from_the_header(self):
        page = self.phone(reverse('home'))
        page.click('#home-phone [data-tx-period]')
        page.locator('text=Last month').locator('visible=true').first.click()
        page.wait_for_function("document.querySelector('#home-phone-spent')?.textContent.includes('29,500')")
        page.wait_for_load_state('load')           # (Home is opened afresh for another period: its scripts come last)
        page.click('.pr-home-head [data-tx-filter]')
        page.wait_for_selector('.tmr-filter-sheet')

    def test_the_bell_opens_the_notifications(self):
        page = self.phone(reverse('home'))
        page.click('#simple-bell')
        page.wait_for_selector('#notificationsSheet.show')

    def test_see_all_opens_the_categories_in_analytics(self):
        page = self.phone(reverse('home') + LAST)
        page.click('.pr-head a:has-text("See all")')
        page.wait_for_url('**/analytics/**')
        self.ready(page, 'categories')

    def test_net_worth_arrives_and_pace_has_its_own_screen(self):
        page = self.phone(reverse('home') + LAST)
        page.wait_for_selector('#home-phone-networth a strong')
        page.click('[data-screen-open="pace"]')
        self.ready(page, 'pace')
        self.assertFalse(page.is_visible('#pace-panel'))                                  # a computer's card
        self.assertFalse(page.is_visible('#home-phone'))
        page.go_back()
        page.wait_for_selector('#home-phone')

    def test_it_fits_a_small_phone_in_every_language(self):
        for language in ('en', 'hi', 'mr'):
            self.user.profile.language = language
            self.user.profile.save()
            page = self.new_page(self.user, phone=True)
            page.set_viewport_size({'width': 320, 'height': 640})
            for path in (reverse('home'), reverse('analytics'), reverse('analytics-cashflow'), reverse('analytics-networth')):
                self.open(page, path + LAST)
                self.fits(page)
            page.close()


class ComputerTests(Base):
    def test_a_computer_sees_none_of_it(self):
        page = self.new_page(self.user)
        for path in (reverse('home'), reverse('analytics'), reverse('analytics-cashflow'), reverse('analytics-networth')):
            self.open(page, path + LAST + '#weekdays')
            self.assertEqual(page.locator('.pr-overview:visible, .pr-screen:visible, .pr-back:visible, .pr-home-head:visible').count(), 0, path)
            self.assertGreater(page.locator('.card:visible').count(), 3, path)


class FilterTests(Base):
    """Filtering as a person does it: the header's button, the sheet, the chips under the header, the period line."""

    def setUp(self):
        super().setUp()
        from expenses.models import Expense
        self.card = make_account(self.user, 'ICICI Card', 'CREDIT_CARD', 0)
        end = timezone.localdate().replace(day=1) - timedelta(days=1)
        Expense.objects.create(user=self.user, account=self.card, amount=Decimal(1100), description='Petrol', category='Fuel', payment_method='Credit Card',
                               date=end.replace(day=25), currency='₹')                    # last month: 30,600 in all, Fuel 1,900

    def choose(self, page, group, *values):
        page.click('main [data-tx-filter]:visible')
        page.wait_for_selector('.tmr-filter-sheet')
        page.wait_for_timeout(400)                                  # (the first group opens by itself)
        box = page.locator('.tmr-sheet-group', has=page.locator('.tmr-sheet-head', has_text=group))
        if box.locator('.tmr-sheet-head').get_attribute('aria-expanded') != 'true':
            box.locator('.tmr-sheet-head').click()
        for value in values:
            box.locator('.tmr-sheet-chip', has_text=value).first.click()
        page.click('.tmr-sheet-apply')

    def figure(self, page, text):
        page.wait_for_function("t => document.querySelector('.pr-overview .pr-figure')?.textContent.includes(t)", arg=text)
        # (Home is opened afresh, Analytics has its answer put in: either way the buttons work a moment after the figure shows)
        page.wait_for_load_state('load')
        page.wait_for_function("!document.querySelector('.htmx-request, .htmx-swapping, .htmx-settling')")

    def check(self, name):
        page = self.phone(reverse(name) + LAST)
        self.figure(page, '30,600')
        # one category, and the number on the button
        self.choose(page, 'Category', 'Fuel')
        self.figure(page, '1,900')
        self.assertEqual(page.locator('main [data-tx-filter]:visible .badge').inner_text(), '1')
        page.wait_for_selector('.tmr-chip-row .tmr-chip:has-text("Fuel")')
        self.assertEqual(page.locator('.pr-overview .pr-share').count(), 1)
        self.fits(page)
        # a second one beside it
        self.choose(page, 'Category', 'Food')
        self.figure(page, '8,800')
        # the period, with the filter kept
        page.click('main [data-tx-period]:visible')
        page.locator('.tmr-time-popover >> text=Last 3 months').first.click()
        page.wait_for_url('**time_period=last_3_months**')
        page.wait_for_selector('main [data-tx-period]:visible:has-text("Last 3 months")')
        self.figure(page, '8,800')
        # an account on top
        self.choose(page, 'Account', 'ICICI Card')
        self.figure(page, '1,100')
        # everything cleared
        page.click('main [data-tx-filter]:visible')
        page.click('.tmr-sheet-clear')
        if page.locator('.tmr-sheet-apply:visible').count():
            page.click('.tmr-sheet-apply')
        self.figure(page, '60,600')
        self.assertEqual(page.locator('main [data-tx-filter]:visible .badge').count(), 0)
        return page

    def test_home(self):
        self.check('home')

    def test_analytics(self):
        self.check('analytics')

    def test_a_chip_takes_its_filter_away(self):
        for name in ('home', 'analytics'):
            page = self.phone(reverse(name) + LAST + '&category=Fuel')
            self.figure(page, '1,900')
            page.click('.tmr-chip-row .tmr-chip-remove-btn')
            self.figure(page, '30,600')
            page.close()

    def test_home_by_payment_method_shows_the_figure_without_a_comparison(self):
        page = self.phone(reverse('home') + LAST)
        self.choose(page, 'Payment', 'Credit Card')
        self.figure(page, '1,100')
        self.assertEqual(page.locator('.pr-plot').count(), 0)

    def test_the_month_arrows_keep_the_filter(self):
        page = self.phone(reverse('home') + LAST + '&category=Rent')
        self.figure(page, '18,000')
        page.click('.pr-steps a >> nth=0')
        self.figure(page, '30,000')
        self.assertEqual(page.locator('main [data-tx-filter]:visible .badge').inner_text(), '1')

    def test_a_filter_goes_along_to_the_screens_and_the_bars(self):
        page = self.phone(reverse('analytics') + LAST + '&category=Rent')
        page.locator('[data-screen-open="weekdays"]').click()
        self.ready(page, 'weekdays')
        self.assertNotIn('Food', page.inner_text('[data-card="weekdays"]'))
        page.click('[data-screen-close]')
        page.locator('.pr-overview .pr-bar').nth(3).click()
        self.figure(page, '30,000')
        self.assertIn('category=Rent', page.url)

    def test_a_filter_that_finds_nothing_says_so_and_can_be_cleared(self):
        for name in ('home', 'analytics'):
            page = self.phone(reverse(name) + LAST + '&category=Nothing')
            self.assertTrue(page.locator('main [data-tx-filter]:visible').count())
            self.fits(page)
            page.click('main [data-tx-filter]:visible')
            page.click('.tmr-sheet-clear')
            if page.locator('.tmr-sheet-apply:visible').count():
                page.click('.tmr-sheet-apply')
            self.figure(page, '30,600')
            page.close()

    def test_searching_transactions_narrows_the_spent_figure(self):
        page = self.phone(reverse('all-transactions') + LAST)
        self.assertIn('30,600', page.inner_text('.tx-figure__amount'))
        page.click('main [data-tx-search]')
        page.keyboard.type('Petrol')
        page.wait_for_url('**search=Petrol**')
        page.wait_for_function("document.querySelector('.tmr-tx-summary').textContent.includes('1,100')")
        self.assertNotIn('Travel', page.inner_text('main'))
        page.click('.tx-search-cancel')
        page.wait_for_function("document.querySelector('.tx-figure__amount').textContent.includes('30,600')")

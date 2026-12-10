"""The Investments page: the tiles, allocation bar and market holdings, the print report link, and the phone layout."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user

D = Decimal


class Base(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.models import Holding, RecurringTransaction, Valuation
        self.user = make_user('investor')
        today = timezone.localdate()
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 100000)
        self.funds = make_account(self.user, 'Mutual Funds', 'MUTUAL_FUND', 0)
        holding = Holding.objects.create(account=self.funds, instrument_name='Winner Fund', units=D('100'), avg_cost=D('100'),
                                         instrument_type='MF', currency='₹')
        Valuation.objects.create(holding=holding, value=D('12000'), unit_nav=D('120'), as_of_date=today)
        make_account(self.user, 'Bank FD', 'FD', 100000, deposit_principal=D('100000'), deposit_rate=D('7'),
                     deposit_start_date=today - timedelta(days=100), deposit_maturity_date=today + timedelta(days=265))
        RecurringTransaction.objects.create(user=self.user, transaction_type='TRANSFER', amount=D('5000'), currency='₹',
                                            base_amount=D('5000'), description='SIP', frequency='MONTHLY', start_date=today,
                                            from_account=self.bank, to_account=self.funds)

    def open_page(self, phone=False):
        page = self.new_page(self.user, phone=phone)
        self.open(page, reverse('holding-list'))
        page.wait_for_selector('#investments-overview', state='attached')
        return page


class DesktopTests(Base):
    def test_the_page_has_its_title_and_four_tiles(self):
        page = self.open_page()
        self.assertEqual(page.inner_text('h1').strip(), 'Investments')
        self.assertEqual(page.locator('#investments-overview [data-iv]').count(), 4)
        self.assertEqual(page.inner_text('[data-iv=sip]').strip(), '₹5,000')
        self.assertFalse(page.is_visible('#investments-overview-phone'))

    def test_the_tiles_match_the_printed_report(self):
        page = self.open_page()
        figures = [page.inner_text(f'[data-iv={key}]').strip() for key in ('invested', 'sip')]
        gain = page.inner_text('[data-iv=gain]').strip()
        page.click('#investments-print-report')
        page.wait_for_selector('#portfolio-summary')
        report = page.inner_text('#portfolio-summary')
        for figure in figures + [gain.lstrip('+')]:
            self.assertIn(figure, report)

    def test_the_allocation_bar_lists_its_groups(self):
        page = self.open_page()
        text = page.inner_text('#investments-allocation')
        self.assertIn('Where it is', text)
        self.assertGreaterEqual(page.locator('#investments-allocation .iv-bar span').count(), 2)

    def test_the_market_holdings_are_still_listed(self):
        page = self.open_page()
        self.assertIn('Winner Fund', page.inner_text('body'))

    def test_the_sidebar_says_investments(self):
        page = self.open_page()
        self.assertGreaterEqual(page.locator('.nav-text', has_text='Investments').count(), 1)
        self.assertEqual(page.locator('.nav-text', has_text='Holdings').count(), 0)


class PhoneTests(Base):
    def test_the_summary_is_four_compact_tiles_two_to_a_row(self):
        page = self.open_page(phone=True)
        self.assertFalse(page.is_visible('#investments-overview'))
        tiles = page.locator('#investments-overview-phone .tmr-stat-card')
        self.assertEqual(tiles.count(), 4)
        boxes = [tiles.nth(i).bounding_box() for i in range(4)]
        self.assertAlmostEqual(boxes[0]['y'], boxes[1]['y'], delta=2)         # two to a row
        self.assertAlmostEqual(boxes[2]['y'], boxes[3]['y'], delta=2)
        self.assertLess(boxes[3]['y'] + boxes[3]['height'] - boxes[0]['y'], 260)      # the whole block stays short

    def test_coming_up_keeps_every_amount_inside_the_card_and_right_aligned(self):
        make_account(self.user, 'A very long deposit account name for the house down payment', 'FD', 412700,
                     deposit_maturity_date=timezone.localdate() + timedelta(days=40))
        page = self.open_page(phone=True)
        card = page.locator('#investments-upcoming').bounding_box()
        amounts = page.locator('#investments-upcoming .iv-up-amt')
        self.assertGreaterEqual(amounts.count(), 2)
        rights = []
        for i in range(amounts.count()):
            box = amounts.nth(i).bounding_box()
            self.assertLessEqual(box['x'] + box['width'], card['x'] + card['width'] + 1)
            rights.append(round(box['x'] + box['width']))
        self.assertEqual(len(set(rights)), 1)         # one right edge for all of them

    def test_the_page_fits_a_phone_without_sideways_scroll(self):
        page = self.open_page(phone=True)
        self.assertEqual(page.inner_text('h1').strip(), 'Investments')
        self.assertEqual(page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), True)

    def test_the_more_menu_says_investments(self):
        page = self.open_page(phone=True)
        page.click('.mobile-nav-item-more')
        page.wait_for_selector('#moreMenuSheet .mmt-label', state='visible')
        self.assertIn('Investments', page.inner_text('#moreMenuSheet'))
        self.assertNotIn('Holdings', page.inner_text('#moreMenuSheet'))


class TabsTests(Base):
    def setUp(self):
        super().setUp()
        today = timezone.localdate()
        make_account(self.user, 'PPF', 'PPF', 50000)
        make_account(self.user, 'Post Office RD', 'RD', 20000, deposit_rate=D('6.7'), deposit_maturity_date=today + timedelta(days=30))

    def go(self, page, tab):
        page.click(f'#iv-tab-{tab}')
        page.wait_for_selector(f'#iv-pane-{tab}.active.show')

    def test_the_market_tab_is_open_first(self):
        page = self.open_page()
        self.assertTrue(page.is_visible('#iv-pane-market'))
        self.assertFalse(page.is_visible('#iv-pane-deposits'))

    def test_the_deposits_tab_shows_the_deposits(self):
        page = self.open_page()
        self.go(page, 'deposits')
        text = page.inner_text('#iv-pane-deposits')
        self.assertIn('Bank FD', text)
        self.assertIn('Post Office RD', text)
        self.assertIn('7%', text)
        self.assertNotIn('PPF', text)

    def test_the_schemes_tab_shows_the_schemes(self):
        page = self.open_page()
        self.go(page, 'schemes')
        text = page.inner_text('#iv-pane-schemes')
        self.assertIn('PPF', text)
        self.assertNotIn('Bank FD', text)

    def test_the_open_tab_is_kept_in_the_address_and_comes_back_on_reload(self):
        page = self.open_page()
        self.go(page, 'deposits')
        self.assertTrue(page.url.endswith('#deposits'))
        page.reload()
        page.wait_for_selector('#iv-pane-deposits.active.show')

    def test_an_address_with_a_tab_opens_that_tab(self):
        page = self.new_page(self.user)
        self.open(page, reverse('holding-list') + '#schemes')
        page.wait_for_selector('#iv-pane-schemes.active.show')

    def test_a_deposit_row_opens_its_account(self):
        page = self.open_page()
        self.go(page, 'deposits')
        page.click('#iv-deposits-table >> text=Bank FD')
        page.wait_for_url('**/accounts/**')

    def test_coming_up_lists_the_next_maturities(self):
        page = self.open_page()
        text = page.inner_text('#investments-upcoming')
        self.assertIn('Matures', text)
        self.assertLess(text.index('Post Office RD'), text.index('Bank FD'))

    def test_an_empty_tab_invites_adding_one(self):
        from expenses.models import Account
        Account.objects.filter(user=self.user, account_type__in=['FD', 'RD']).delete()
        page = self.open_page()
        self.go(page, 'deposits')
        self.assertTrue(page.is_visible('#iv-deposits-empty'))


class PhoneTabsTests(Base):
    def test_deposits_are_shown_as_cards_on_a_phone(self):
        page = self.open_page(phone=True)
        page.click('#iv-tab-deposits')
        page.wait_for_selector('#iv-pane-deposits.active.show')
        self.assertTrue(page.is_visible('#iv-deposits-cards'))
        self.assertFalse(page.is_visible('#iv-deposits-table'))
        self.assertIn('Bank FD', page.inner_text('#iv-deposits-cards'))
        self.assertEqual(page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), True)


class SipBase(Base):
    def setUp(self):
        super().setUp()
        from expenses.models import RecurringTransaction
        today = timezone.localdate()
        RecurringTransaction.objects.filter(user=self.user).update(next_due_date=today + timedelta(days=4), description='Flexi cap SIP')
        weekly = RecurringTransaction.objects.create(
            user=self.user, transaction_type='TRANSFER', amount=D('1000'), currency='₹', base_amount=D('1000'),
            description='Weekly SIP', frequency='WEEKLY', start_date=today, from_account=self.bank, to_account=self.funds)
        RecurringTransaction.objects.filter(pk=weekly.pk).update(next_due_date=today + timedelta(days=2))

    def go(self, page, tab):
        page.click(f'#iv-tab-{tab}')
        page.wait_for_selector(f'#iv-pane-{tab}.active.show')


class SipsTests(SipBase):
    def test_the_sips_tab_lists_each_schedule_with_its_next_date(self):
        page = self.open_page()
        self.go(page, 'sips')
        text = page.inner_text('#iv-sips-table')
        self.assertIn('Flexi cap SIP', text)
        self.assertIn('Weekly SIP', text)
        self.assertLess(text.index('Weekly SIP'), text.index('Flexi cap SIP'))       # the sooner one first
        self.assertIn('a month', text)

    def test_the_monthly_total_matches_the_tile(self):
        page = self.open_page()
        tile = page.inner_text('[data-iv=sip]').strip()
        self.go(page, 'sips')
        self.assertIn(tile.replace('₹', ''), page.inner_text('#iv-pane-sips'))

    def test_the_tab_is_kept_in_the_address(self):
        page = self.open_page()
        self.go(page, 'sips')
        self.assertTrue(page.url.endswith('#sips'))
        page.reload()
        page.wait_for_selector('#iv-pane-sips.active.show')

    def test_coming_up_lists_the_sips_due_soon_among_the_maturities(self):
        page = self.open_page()
        text = page.inner_text('#investments-upcoming')
        self.assertIn('Weekly SIP', text)
        self.assertIn('Bank FD', text)
        self.assertLess(text.index('Weekly SIP'), text.index('Bank FD'))

    def test_a_schedule_row_opens_its_account(self):
        page = self.open_page()
        self.go(page, 'sips')
        page.click('#iv-sips-table >> text=Mutual Funds >> nth=0')
        page.wait_for_url('**/accounts/**')

    def test_an_empty_tab_invites_setting_one_up(self):
        from expenses.models import RecurringTransaction
        RecurringTransaction.objects.filter(user=self.user).delete()
        page = self.open_page()
        self.go(page, 'sips')
        self.assertTrue(page.is_visible('#iv-sips-empty'))


class PhoneSipsTests(SipBase):
    def test_the_sips_are_cards_on_a_phone(self):
        page = self.open_page(phone=True)
        page.click('#iv-tab-sips')
        page.wait_for_selector('#iv-pane-sips.active.show')
        self.assertTrue(page.is_visible('#iv-sips-cards'))
        self.assertFalse(page.is_visible('#iv-sips-table'))
        self.assertIn('Weekly SIP', page.inner_text('#iv-sips-cards'))
        self.assertEqual(page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), True)


class AnalyticsTests(Base):
    """Opening a tab and opening the report are counted, but only after analytics was accepted."""
    FAKE = "window.__events = []; window.posthog = {capture: function (name, props) { window.__events.push([name, props]); }};"

    def open_with(self, consent):
        page = self.new_page(self.user)
        page.add_init_script(f"try {{ localStorage.setItem('cookieConsent', '{consent}'); }} catch (e) {{}}")
        self.open(page, reverse('holding-list'))
        page.wait_for_selector('#investments-overview')
        page.evaluate(self.FAKE)
        return page

    def events(self, page):
        return [e for e in page.evaluate('window.__events') if e[0].startswith('investments_')]

    def test_a_tab_opened_is_counted_with_its_name(self):
        page = self.open_with('accepted')
        for tab in ('deposits', 'schemes', 'sips'):
            page.click(f'#iv-tab-{tab}')
            page.wait_for_selector(f'#iv-pane-{tab}.active.show')
        self.assertEqual(self.events(page), [['investments_tab_viewed', {'tab': t}] for t in ('deposits', 'schemes', 'sips')])

    def test_nothing_is_counted_without_consent(self):
        page = self.open_with('declined')
        page.click('#iv-tab-deposits')
        page.wait_for_selector('#iv-pane-deposits.active.show')
        self.assertEqual(self.events(page), [])

    def test_opening_the_report_is_counted(self):
        page = self.open_with('accepted')
        page.evaluate("document.getElementById('investments-print-report').addEventListener('click', e => e.preventDefault(), true)")
        page.click('#investments-print-report')
        self.assertIn(['investments_report_opened', {}], self.events(page))


class FilterTests(Base):
    """The Investment type filter, used as a person does: choose a kind, the whole page follows, clear it."""

    def choose(self, page, label):
        page.click('#tmr-toolbar-investments .tmr-toolbar-btn:has-text("Filter")')
        page.click('text=Investment type')
        page.click(f'li:has-text("{label}")')
        page.wait_for_selector('#tmr-toolbar-investments .tmr-chip, #tmr-toolbar-investments :text("Investment type")')

    def test_choosing_a_kind_narrows_the_figures_and_the_tabs(self):
        page = self.open_page()
        self.assertIn('Winner Fund', page.inner_text('body'))
        everything = page.inner_text('[data-iv=value]').strip()
        self.choose(page, 'Fixed Deposit')
        page.wait_for_function("!document.body.innerText.includes('Winner Fund')")
        self.assertNotEqual(page.inner_text('[data-iv=value]').strip(), everything)
        self.assertIn('type=FD', page.url)
        page.click('#iv-tab-deposits')
        self.assertIn('Bank FD', page.inner_text('#iv-pane-deposits'))

    def test_clearing_it_brings_everything_back(self):
        page = self.new_page(self.user)
        self.open(page, reverse('holding-list') + '?type=FD')
        page.wait_for_selector('#investments-overview', state='attached')
        self.assertNotIn('Winner Fund', page.inner_text('body'))
        page.click('#tmr-toolbar-investments .tmr-clear-all-btn')
        page.wait_for_function("document.body.innerText.includes('Winner Fund')")

    def test_the_open_tab_stays_open_when_the_filter_changes(self):
        page = self.new_page(self.user)
        self.open(page, reverse('holding-list') + '#deposits')
        page.wait_for_selector('#iv-pane-deposits.active.show')
        self.choose(page, 'Fixed Deposit')
        page.wait_for_function("location.search.includes('type=FD') && !document.body.innerText.includes('Winner Fund')")   # (reloaded)
        page.wait_for_function("document.querySelector('#iv-tab-deposits').classList.contains('active')")
        page.wait_for_function("location.hash === '#deposits'")

    def test_a_tab_with_nothing_in_it_says_the_filter_is_why(self):
        page = self.new_page(self.user)
        self.open(page, reverse('holding-list') + '?type=FD')
        page.wait_for_selector('#investments-overview', state='attached')
        self.assertIn('Nothing matches this filter', page.inner_text('#iv-pane-market'))
        page.click('#iv-pane-market button:has-text("Clear the filter")')
        page.wait_for_function("document.body.innerText.includes('Winner Fund')")


class TabTotalsTests(Base):
    """The totals at the top of each tab: invested, current value and gain (and the SIPs' monthly total)."""

    def strip(self, page, pane):
        page.click(f'#iv-tab-{pane}')
        page.wait_for_selector(f'#iv-pane-{pane}.active.show')
        return page.inner_text(f'#iv-totals-{pane}').replace('\n', ' ').lower()      # (the labels are drawn in capitals)

    def test_the_market_tab_totals_what_was_put_in_and_what_it_is_worth(self):
        page = self.open_page()
        text = page.inner_text('#iv-totals-market').replace('\n', ' ')
        self.assertIn('₹10,000', text)               # the fund cost 100 x 100
        self.assertIn('₹12,000', text)               # and is valued at 12,000
        self.assertIn('+₹2,000', text)
        self.assertIn('20.0%', text)

    def test_the_deposits_tab_has_its_totals(self):
        page = self.open_page()
        text = self.strip(page, 'deposits')
        self.assertIn('invested', text)
        self.assertIn('₹1,00,000', text)
        self.assertIn('current value', text)

    def test_the_sips_tab_has_the_monthly_total_and_the_count(self):
        page = self.open_page()
        text = self.strip(page, 'sips')
        self.assertIn('₹5,000', text)
        self.assertIn('schedules 1', text)

    def test_a_tab_without_anything_shows_no_totals(self):
        page = self.open_page()
        self.assertEqual(page.locator('#iv-totals-schemes').count(), 0)

    def test_on_a_phone_the_totals_fit_the_screen(self):
        page = self.open_page(phone=True)
        box = page.locator('#iv-totals-market').bounding_box()
        self.assertLessEqual(box['x'] + box['width'], 391)
        self.assertEqual(page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), True)

    def test_on_a_phone_every_amount_in_the_totals_is_on_one_line_and_rounded(self):
        page = self.open_page(phone=True)
        for selector in ('#iv-totals-market [data-iv-total=invested]', '#iv-totals-market [data-iv-total=value]',
                         '#iv-totals-market [data-iv-total=gain] > span:visible'):
            height = page.locator(selector).first.evaluate('e => e.getBoundingClientRect().height')
            line = page.locator(selector).first.evaluate('e => parseFloat(getComputedStyle(e).lineHeight) || e.getBoundingClientRect().height')
            self.assertLessEqual(height, line * 1.6, selector)                      # (one line, not two)
        self.assertFalse(page.locator('#iv-totals-market .iv-amt-full').first.is_visible())
        self.assertTrue(page.locator('#iv-totals-market .iv-amt-short').first.is_visible())

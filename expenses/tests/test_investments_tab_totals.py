"""The totals at the top of each Investments tab: what was put in, what it is worth now and the gain (Market, Deposits and Schemes),
and the monthly total and the number of schedules (SIPs). They follow the type filter."""
import re
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.investments_overview import _tab_totals, build_investments_overview
from expenses.templatetags.digit_filters import short_money
from expenses.models import Account, Holding, RecurringTransaction, UserProfile, Valuation

D = Decimal


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('totals', 'totals@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True, consent_granted=True, tier='PRO', currency='₹')
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='HDFC Savings', account_type='SAVINGS_ACCOUNT', balance=D('100000'), currency='₹')
        self.funds = Account.objects.create(user=self.user, name='My Funds', account_type='MUTUAL_FUND', balance=D('0'), currency='₹')

    def fund(self, name, units, cost, value):
        holding = Holding.objects.create(account=self.funds, instrument_name=name, units=D(units), avg_cost=D(cost), instrument_type='MF', currency='₹')
        Valuation.objects.create(holding=holding, value=D(value), unit_nav=D(value) / D(units), as_of_date=self.today)
        return holding

    def deposit(self, name, kind, balance, **extra):
        data = dict(user=self.user, name=name, account_type=kind, balance=D(balance), currency='₹', deposit_rate=D('7'),
                    deposit_start_date=self.today - timedelta(days=100))
        if kind != 'RD':
            data['deposit_principal'] = D(balance)
        if kind in ('FD', 'RD'):
            data['deposit_maturity_date'] = self.today + timedelta(days=265)
        data.update(extra)
        return Account.objects.create(**data)

    def overview(self):
        return build_investments_overview(self.user)

    def sip(self, amount='5000', frequency='MONTHLY'):
        return RecurringTransaction.objects.create(user=self.user, transaction_type='TRANSFER', amount=D(amount), currency='₹', base_amount=D(amount),
                                                   description='SIP', frequency=frequency, start_date=self.today, next_due_date=self.today,
                                                   from_account=self.bank, to_account=self.funds)

    def strip(self, html, pane):
        match = re.search(rf'id="iv-totals-{pane}".*?(?=<table|<div class="table-responsive|<div class="d-md-none|<a |$)', html, re.S)
        self.assertIsNotNone(match, pane)
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', match.group(0))).strip()


class OverviewTests(Base):
    def test_the_market_total_is_cost_value_and_gain_of_the_holdings(self):
        self.fund('One', 100, 100, 12000)         # cost 10,000
        self.fund('Two', 50, 200, 9000)           # cost 10,000
        totals = self.overview()['market_totals']
        self.assertEqual((totals['invested'], totals['value'], totals['gain']), (D('20000.00'), D('21000.00'), D('1000.00')))
        self.assertEqual(totals['gain_pct'], D('5.0'))

    def test_a_loss_is_negative(self):
        self.fund('One', 100, 100, 8000)
        totals = self.overview()['market_totals']
        self.assertEqual((totals['gain'], totals['gain_pct']), (D('-2000.00'), D('-20.0')))

    def test_the_deposits_total_covers_fixed_and_recurring_deposits_only(self):
        self.deposit('Bank FD', 'FD', 100000)
        self.deposit('Monthly RD', 'RD', 20000)
        self.deposit('My PPF', 'PPF', 50000, deposit_principal=None)
        totals = self.overview()['deposit_totals']
        self.assertEqual(totals['count'], 2)
        self.assertGreaterEqual(totals['value'], D('120000'))
        self.assertLess(totals['value'], D('130000'))

    def test_the_schemes_total_is_the_schemes_only(self):
        self.deposit('Bank FD', 'FD', 100000)
        self.deposit('My PPF', 'PPF', 50000)
        totals = self.overview()['scheme_totals']
        self.assertEqual(totals['count'], 1)
        self.assertGreaterEqual(totals['value'], D('50000'))
        self.assertLess(totals['value'], D('60000'))

    def test_the_sip_total_is_the_month_and_the_number_of_schedules(self):
        self.sip('5000')
        self.sip('1200', 'WEEKLY')
        totals = self.overview()['sip_totals']
        self.assertEqual(totals['count'], 2)
        self.assertGreater(totals['monthly'], D('5000') + D('1200') * 4)         # a weekly SIP counts as about 4.3 a month

    def test_the_totals_of_nothing_are_zero_and_empty(self):
        overview = self.overview()
        self.assertEqual(overview['market_totals']['value'], D('0.00'))
        self.assertEqual(overview['deposit_totals']['count'], 0)
        self.assertEqual(overview['sip_totals'], {'count': 0, 'monthly': D('0.00')})

    def test_the_headline_still_agrees_with_the_tabs(self):
        self.fund('One', 100, 100, 12000)
        self.deposit('Bank FD', 'FD', 100000)
        overview = self.overview()
        tabs = overview['market_totals']['invested'] + overview['deposit_totals']['invested']
        self.assertEqual(overview['invested'], tabs)


class TabTotalsFunctionTests(SimpleTestCase):
    def row(self, value, invested):
        return {'value': D(value), 'invested': None if invested is None else D(invested)}

    def test_value_gain_and_percent(self):
        totals = _tab_totals([self.row(110, 100), self.row(220, 200)])
        self.assertEqual((totals['invested'], totals['value'], totals['gain'], totals['gain_pct']), (D(300), D(330), D(30), D('10.0')))
        self.assertFalse(totals['partial'])

    def test_a_row_without_a_starting_amount_counts_in_the_value_but_is_flagged(self):
        totals = _tab_totals([self.row(110, 100), self.row(500, None)])
        self.assertEqual((totals['invested'], totals['value'], totals['gain']), (D(100), D(610), D(10)))
        self.assertTrue(totals['partial'])

    def test_no_starting_amount_at_all_gives_no_gain(self):
        totals = _tab_totals([self.row(500, None)])
        self.assertEqual((totals['invested'], totals['gain'], totals['gain_pct']), (None, None, None))
        self.assertTrue(totals['partial'])

    def test_no_rows(self):
        totals = _tab_totals([])
        self.assertEqual((totals['count'], totals['value'], totals['partial']), (0, D(0), False))


class ShortMoneyTests(SimpleTestCase):
    def test_lakhs_and_crores_as_elsewhere(self):
        self.assertEqual(short_money(175953, '₹'), '₹1.76L')
        self.assertEqual(short_money(12345678, '₹'), '₹1.23Cr')

    def test_thousands_are_rounded_too(self):
        self.assertEqual(short_money(19178, '₹'), '₹19.2K')
        self.assertEqual(short_money(20000, '₹'), '₹20K')
        self.assertEqual(short_money(1500, '₹'), '₹1.5K')
        self.assertEqual(short_money(19178, '$'), '$19.2k')

    def test_under_a_thousand_is_whole(self):
        self.assertEqual(short_money(999, '₹'), '₹999')
        self.assertEqual(short_money(0, '₹'), '₹0')

    def test_a_negative_amount_keeps_its_sign_in_front_of_the_symbol(self):
        self.assertEqual(short_money(-19178, '₹'), '-₹19.2K')

    def test_not_a_number_comes_back_as_it_was(self):
        self.assertEqual(short_money('n/a', '₹'), 'n/a')

    def test_the_template_filter_adds_the_exact_amount_for_a_tap(self):
        from expenses.templatetags.digit_filters import short_money_tip
        shown = str(short_money_tip(19178, '₹'))
        self.assertIn('data-exact="₹19,178"', shown)
        self.assertIn('₹19.2K', shown)
        self.assertEqual(short_money_tip(842, '₹'), '₹842')           # a whole amount is plain text


class PageTests(Base):
    def html(self, **params):
        return self.client.get(reverse('holding-list'), params).content.decode()

    def test_each_tab_with_something_in_it_has_its_strip(self):
        self.fund('One', 100, 100, 12000)
        self.deposit('Bank FD', 'FD', 100000)
        self.deposit('My PPF', 'PPF', 50000)
        self.sip()
        html = self.html()
        for pane in ('market', 'deposits', 'schemes', 'sips'):
            self.assertIn(f'id="iv-totals-{pane}"', html, pane)

    def test_a_tab_with_nothing_has_no_strip(self):
        html = self.html()
        for pane in ('market', 'deposits', 'schemes', 'sips'):
            self.assertNotIn(f'id="iv-totals-{pane}"', html, pane)

    def test_the_market_strip_reads_invested_value_and_gain(self):
        self.fund('One', 100, 100, 12000)
        html = self.html()
        self.assertIn('data-iv-total="invested"><span class="iv-amt-full">₹10,000</span>', html)
        self.assertIn('data-iv-total="value"><span class="iv-amt-full">₹12,000</span>', html)
        self.assertIn('<span class="iv-amt-full">+₹2,000</span>', html)
        self.assertIn('data-iv-total="gain-pct">20.0%</span>', html)
        text = self.strip(html, 'market')
        self.assertIn('Invested ₹10,000', text)
        self.assertIn('Current value ₹12,000', text)

    def test_a_loss_is_shown_in_red_with_its_sign(self):
        self.fund('One', 100, 100, 8000)
        html = self.html()
        self.assertRegex(html, r'text-danger" data-iv-total="gain">-?₹?')
        self.assertIn('-₹2,000', self.strip(html, 'market').replace('₹-', '-₹'))

    def test_the_sip_strip_reads_the_month_and_the_count(self):
        self.sip('5000')
        text = self.strip(self.html(), 'sips')
        self.assertIn('Every month ₹5,000', text)
        self.assertIn('Schedules 1', text)

    def test_the_strips_follow_the_type_filter(self):
        self.fund('One', 100, 100, 12000)
        self.deposit('Bank FD', 'FD', 100000)
        html = self.html(type='FD')
        self.assertNotIn('id="iv-totals-market"', html)
        self.assertIn('id="iv-totals-deposits"', html)

    def test_the_strip_is_inside_the_part_a_filter_reloads(self):
        self.deposit('Bank FD', 'FD', 100000)
        html = self.client.get(reverse('holding-list'), {'type': 'FD'}, HTTP_HX_REQUEST='true').content.decode()
        self.assertIn('id="iv-totals-deposits"', html)

    def test_the_strip_is_one_summary_row_not_nested_cards(self):
        self.fund('One', 100, 100, 12000)
        html = self.html()
        strip = html[html.index('id="iv-totals-market"'):]
        strip = strip[:strip.index('<div class="table-responsive')]
        self.assertEqual(strip.count('class="iv-total"'), 3)
        self.assertNotIn('class="card', strip)                      # no card inside the table's card
        self.assertIn('.iv-total { padding: 0 2rem; border-left: 1px solid var(--bs-border-color)', html)
        self.assertIn('.iv-totals { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.4fr);', html)      # (the gain column is the widest: amount and chip side by side)

    def test_the_gain_is_a_chip_beside_the_amount_and_a_loss_is_red(self):
        self.fund('One', 100, 100, 8000)
        self.assertRegex(self.html(), r'iv-total-pct iv-pct-down" data-iv-total="gain-pct">-20\.0%')
        self.fund('Two', 100, 100, 30000)
        self.assertIn('iv-pct-up', self.html())

    def test_the_table_has_no_curved_frame_of_its_own_under_the_summary(self):
        html = self.html()
        self.assertIn('.hld-outer .tab-pane .table-responsive { border: 0 !important; border-radius: 0;', html)
        self.assertIn('.hld-outer { overflow: hidden; }', html)

    def test_each_amount_is_one_piece_so_the_symbol_stays_beside_the_number(self):
        self.fund('One', 100, 100, 12000)
        html = self.html()
        self.assertRegex(html, r'data-iv-total="invested"><span class="iv-amt-full">₹10,000</span>')
        self.assertRegex(html, r'data-iv-total="value"><span class="iv-amt-full">₹12,000</span>')

    def test_a_big_amount_is_also_written_rounded_for_a_phone(self):
        self.fund('Big', 1000, 100, 175953)            # cost 1,00,000, worth 1,75,953
        html = self.html()
        self.assertRegex(html, r'data-iv-total="value"><span class="iv-amt-full">₹1,75,953</span><span class="iv-amt-short"><span class="tmr-amt"[^>]*>₹1\.76L</span></span>')
        self.assertRegex(html, r'data-iv-total="invested"><span class="iv-amt-full">₹1,00,000</span><span class="iv-amt-short"><span class="tmr-amt"[^>]*>₹1L</span></span>')

    def test_thousands_are_rounded_for_a_phone_as_well(self):
        self.fund('Small', 100, 100, 29178)            # cost 10,000, worth 29,178: a gain of 19,178
        html = self.html()
        self.assertRegex(html, r'<span class="iv-amt-full">\+₹19,178</span><span class="iv-amt-short">\+<span class="tmr-amt"[^>]*>₹19\.2K</span></span>')
        self.assertRegex(html, r'data-iv-total="invested"><span class="iv-amt-full">₹10,000</span><span class="iv-amt-short"><span class="tmr-amt"[^>]*>₹10K</span></span>')

    def test_a_phone_shows_the_rounded_amounts_and_never_splits_one_over_two_lines(self):
        html = self.html()
        self.assertIn('.iv-amt-short { display: none; }', html)
        self.assertIn('.iv-amt-full { display: none; }', html)
        self.assertIn('.iv-amt-short { display: inline; white-space: nowrap; }', html)
        self.assertIn('.iv-total-num { font-size: clamp(.92rem, 4.2vw, 1.1rem); flex-wrap: nowrap; gap: .35rem; }', html)      # the chip stays beside the gain

    def test_the_sip_total_is_rounded_for_a_phone_too(self):
        self.sip('250000')
        html = self.html()
        self.assertRegex(html, r'data-iv-total="monthly"><span class="iv-amt-full">₹2,50,000</span><span class="iv-amt-short"><span class="tmr-amt"[^>]*>₹2\.5L</span></span>')

    def test_the_card_frame_follows_the_theme_so_it_shows_on_a_dark_page(self):
        html = self.html()
        self.assertIn('[data-bs-theme="dark"] .hld-outer { --hld-outer-border: rgba(255, 255, 255, .1); }', html)
        self.assertIn('@media (max-width: 767.98px) { [data-bs-theme="dark"] .hld-outer { --hld-outer-border: transparent; } }', html)


class TabBarStyleTests(SimpleTestCase):
    def test_the_bar_keeps_the_open_tabs_underline_inside_it(self):
        """The bar scrolls sideways, so it clips what hangs below its padding edge: without its 1px of bottom padding the open
        tab's 2px underline was cut to a sliver (or lost) on some screens."""
        import pathlib
        css = pathlib.Path('static/style.css').read_text()
        rule = next(line for line in css.split('\n') if line.startswith('.tmr-tabs {'))
        self.assertIn('padding: 0 0 1px', rule)
        self.assertIn('.tmr-tabs .tmr-tab.active, .tmr-tabs .tmr-tab.is-active { color: var(--bs-body-color); border-bottom-color: var(--color-secondary', css)

    def test_the_gain_uses_the_apps_own_success_colour_not_a_forced_one(self):
        """The strip's gain must be the same green as the table's gains (the app's text-success, which follows the theme); forcing
        Bootstrap's own green made it darker than they are on a dark page."""
        import pathlib
        page = pathlib.Path('templates/expenses/holding_list.html').read_text()
        self.assertNotIn('.iv-total-num.text-success', page)
        self.assertNotIn('.iv-total-num.text-danger', page)
        component = pathlib.Path('templates/components/investments_tab_totals.html').read_text()
        self.assertIn('text-success', component)

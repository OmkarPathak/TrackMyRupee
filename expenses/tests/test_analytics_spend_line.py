"""The one-sentence summary at the top of the Spending tab, and the new cards under it."""
import datetime
import re

from django.urls import reverse
from django.utils import translation

from expenses.analytics import spending
from expenses.tests.test_analytics_module import month_start, today
from expenses.tests.test_analytics_page import LAST_YEAR, LAST_YEAR_RANGE, PageCase


class SpendLineTests(PageCase):
    def line(self, **params):
        return spending.build(self.page('spend', **params))['spend_line']

    def test_it_says_what_was_spent_and_which_category_is_the_biggest(self):
        self.income(100000)
        self.expense(30000, category='Food')
        self.expense(10000, category='Rent')
        text = self.line()
        self.assertIn('You spent ₹40,000 in this period', text)
        self.assertTrue(text.endswith('Food is the biggest part, at ₹30,000.'), text)

    def test_it_agrees_with_the_spending_tile(self):
        self.expense(12345, category='Food')
        self.expense(5000, category='Travel')
        data = spending.build(self.page('spend'))
        tile = next(t for t in data['tiles'] if t['key'] == 'spending')
        self.assertIn(tile['value'], data['spend_line'])

    def test_with_less_spending_than_the_comparison_it_says_so(self):
        self.expense(80000, when=month_start(1), category='Food')
        self.expense(40000, when=month_start(0), category='Food')
        text = self.line(time_period='this_month')
        self.assertIn('50% less than the same days last month', text)

    def test_with_more_spending_than_the_comparison_it_says_so(self):
        self.expense(40000, when=month_start(1), category='Food')
        self.expense(60000, when=month_start(0), category='Food')
        self.assertIn('50% more than the same days last month', self.line(time_period='this_month'))

    def test_a_huge_jump_is_put_in_words_not_as_a_four_digit_percentage(self):
        self.expense(1000, when=month_start(1), category='Food')
        self.expense(40000, when=month_start(0), category='Food')
        text = self.line(time_period='this_month')
        self.assertIn('far more than the same days last month', text)
        self.assertNotRegex(text, r'\d{4}%')

    def test_a_big_but_ordinary_rise_still_gets_its_percentage(self):
        self.expense(10000, when=month_start(1), category='Food')
        self.expense(40000, when=month_start(0), category='Food')
        self.assertIn('300% more than the same days last month', self.line(time_period='this_month'))

    def test_with_about_the_same_spending_it_says_about_the_same(self):
        self.expense(40000, when=month_start(1), category='Food')
        self.expense(40000, when=month_start(0), category='Food')
        self.assertIn('about the same as the same days last month', self.line(time_period='this_month'))

    def test_with_nothing_to_compare_it_just_says_what_was_spent(self):
        self.expense(7000, category='Food')
        text = self.line()
        self.assertTrue(text.startswith('You spent ₹7,000 in this period'), text)
        self.assertNotIn('than', text)

    def test_one_category_alone_is_not_called_the_biggest_part(self):
        self.expense(7000, category='Food')
        self.assertNotIn('biggest part', self.line())

    def test_with_no_spending_there_is_no_sentence(self):
        self.income(50000)
        self.assertEqual(self.line(), '')
        response = self.tab()
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'anx-line-text')

    def test_the_sentence_is_on_the_page_above_the_tiles(self):
        self.expense(30000, category='Food')
        self.expense(10000, category='Rent')
        html = self.tab().content.decode()
        self.assertIn('anx-line-text', html)
        self.assertLess(html.index('anx-line-text'), html.index('anx-tile'))

    def test_the_other_tabs_do_not_get_it(self):
        self.expense(30000, category='Food')
        self.assertNotContains(self.tab('analytics-cashflow'), 'anx-line-text')
        self.assertNotContains(self.tab('analytics-networth'), 'anx-line-text')

    def test_it_reads_in_hindi_and_marathi_without_leaving_placeholders(self):
        self.expense(30000, when=month_start(1), category='Food')
        self.expense(20000, when=month_start(0), category='Food')
        self.expense(5000, when=month_start(0), category='Rent')
        english = self.line()
        for lang in ('hi', 'mr'):
            with translation.override(lang):
                text = self.line()
            self.assertNotEqual(text, english, lang)
            self.assertTrue(re.search('[ऀ-ॿ]', text), (lang, text))
            self.assertNotIn('%(', text, lang)


class InsightsMenuTests(PageCase):
    def page_html(self):
        response = self.client.get(reverse('settings-home'))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_analytics_sits_under_insights_not_overview(self):
        html = self.page_html()
        sidebar = html[html.index('id="sidebar"'):]
        overview = sidebar.index('>Overview<')
        cash_flow = sidebar.index('>Cash Flow<')
        insights = sidebar.index('>Insights<')
        link = sidebar.index(reverse('analytics'))
        self.assertFalse(overview < link < cash_flow, 'Analytics is still listed under Overview')
        self.assertLess(insights, link)
        self.assertLess(link, sidebar.index('>Settings<'))

    def test_on_the_phone_analytics_is_one_of_the_everyday_places(self):
        html = self.page_html()
        sheet = html[html.index('id="moreMenuSheet"'):]
        everyday = sheet.index('Everyday')
        money = sheet.index('Money & plans')
        self.assertLess(everyday, sheet.index(reverse('analytics')))
        self.assertLess(sheet.index(reverse('analytics')), money)


class SpendingCardsTests(PageCase):
    """The verdict chip, "what changed" and "when you spend" on the Spending tab."""

    def build(self, **params):
        return spending.build(self.page('spend', **params))

    def test_the_verdict_uses_the_same_rule_as_the_dashboards_financial_health(self):
        from expenses.savings import status_for_rate
        self.assertEqual([status_for_rate(r) for r in (35, 20, 5, 0, -10)],
                         ['excellent', 'excellent', 'good', 'needs_attention', 'needs_attention'])
        self.income(100000)
        self.expense(50000, category='Food')
        self.assertEqual(self.build()['headline']['status'], 'excellent')
        self.assertEqual(self.build()['headline']['label'], 'Excellent')

    def test_a_period_with_nothing_in_it_has_no_verdict(self):
        self.assertEqual(self.build()['headline'], {})

    def test_what_changed_lists_the_categories_that_grew_and_shrank_most(self):
        self.expense(10000, when=month_start(1), category='Food')
        self.expense(30000, when=month_start(1), category='Travel')
        self.expense(25000, when=month_start(0), category='Food')
        self.expense(5000, when=month_start(0), category='Travel')
        changes = self.build(time_period='this_month')['changes']
        self.assertEqual([r['name'] for r in changes['grew']], ['Food'])
        self.assertEqual(changes['grew'][0]['amount'], '₹15,000')
        self.assertEqual([r['name'] for r in changes['shrank']], ['Travel'])
        self.assertEqual(changes['shrank'][0]['amount'], '₹25,000')

    def test_what_changed_needs_a_comparison_period(self):
        self.expense(10000, category='Food')
        self.assertIsNone(self.build(time_period='all')['changes'])

    def test_when_you_spend_names_the_busiest_weekday_from_the_period_itself(self):
        first = datetime.date(LAST_YEAR, 1, 1)
        saturday = first + datetime.timedelta(days=(5 - first.weekday()) % 7)
        for week in range(8):
            self.expense(9000, when=saturday + datetime.timedelta(days=7 * week), category='Food')
        data = self.build(**LAST_YEAR_RANGE)['weekdays']
        peak = [d for d in data['days'] if d['peak']]
        self.assertEqual(len(data['days']), 7)
        self.assertEqual(len(peak), 1)
        self.assertEqual(peak[0]['full'], saturday.strftime('%A'))
        self.assertIn(peak[0]['full'], data['sentence'])

    def test_a_short_period_has_no_weekday_card(self):
        self.expense(1000, when=datetime.date(LAST_YEAR, 3, 3), category='Food')
        short = {'time_period': 'custom', 'start_date': f'{LAST_YEAR}-03-01', 'end_date': f'{LAST_YEAR}-03-10'}
        self.assertIsNone(self.build(**short)['weekdays'])

    def test_the_page_shows_the_new_cards(self):
        self.income(100000)
        self.expense(10000, when=month_start(1), category='Food')
        self.expense(25000, when=month_start(0), category='Food')
        html = self.tab().content.decode()
        self.assertIn('This period at a glance', html)
        self.assertIn('metric_card.css', html)

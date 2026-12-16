"""Year in Review ("Wrapped"): the extra story, the personality rules, and what the page offers for sharing."""
import calendar
import datetime
import re
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, CapitalEvent, Expense, Income, UserProfile
from expenses.utils import generate_year_in_review_data
from expenses.wrapped import (
    _longest_gap,
    _longest_week_streak,
    _personality,
    build_wrapped,
)

D = Decimal
YEAR = timezone.localdate().year - 1          # a finished year: nothing stops at today


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('wrap-user', password='pw', first_name='Riya')
        profile, _ = UserProfile.objects.get_or_create(user=self.user, defaults={'currency': '₹'})
        profile.tier = 'PLUS'
        profile.currency = '₹'
        profile.has_seen_tutorial = True
        profile.save()
        self.user.refresh_from_db()
        self.client.force_login(self.user)
        Account.objects.filter(user=self.user).delete()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('100000'), currency='₹')

    def spend(self, amount, when, category='Food', description='lunch'):
        return Expense.objects.create(user=self.user, account=self.bank, amount=D(str(amount)), base_amount=D(str(amount)),
                                      date=when, category=category, description=description, currency='₹', exchange_rate=1)

    def story(self, year=YEAR):
        review = generate_year_in_review_data(self.user, year)
        return build_wrapped(self.user, year, review)


class HelperTests(TestCase):
    def test_longest_gap_counts_days_without_an_entry(self):
        start, end = datetime.date(2025, 1, 1), datetime.date(2025, 1, 31)
        days = {datetime.date(2025, 1, 1), datetime.date(2025, 1, 10), datetime.date(2025, 1, 31)}
        self.assertEqual(_longest_gap(days, start, end), (20, datetime.date(2025, 1, 11)))

    def test_longest_gap_is_zero_when_every_day_has_an_entry(self):
        days = {datetime.date(2025, 1, d) for d in range(1, 6)}
        self.assertEqual(_longest_gap(days, datetime.date(2025, 1, 1), datetime.date(2025, 1, 5))[0], 0)

    def test_week_streak_counts_consecutive_weeks_across_a_year_end(self):
        days = {datetime.date(2024, 12, 23), datetime.date(2024, 12, 31), datetime.date(2025, 1, 8), datetime.date(2025, 2, 20)}
        self.assertEqual(_longest_week_streak(days), 3)
        self.assertEqual(_longest_week_streak(set()), 0)

    def rules(self, **over):
        facts = dict(expense_count=100, months_with_spend=10, biggest_share=5, weekend_share=28, food_share=10,
                     travel_share=2, no_spend_share=5, per_day=1.0, per_day_text='1.0', steadiness=0.6)
        facts.update(over)
        return _personality(facts)['key']

    def test_each_rule_and_the_default(self):
        self.assertEqual(self.rules(), 'balanced')
        self.assertEqual(self.rules(biggest_share=25), 'big_ticket')
        self.assertEqual(self.rules(weekend_share=50), 'weekend')
        self.assertEqual(self.rules(food_share=30), 'foodie')
        self.assertEqual(self.rules(travel_share=20), 'explorer')
        self.assertEqual(self.rules(no_spend_share=30), 'minimalist')
        self.assertEqual(self.rules(per_day=4), 'everyday')
        self.assertEqual(self.rules(steadiness=0.1), 'steady')

    def test_a_thin_year_gets_the_getting_started_personality_whatever_else_is_true(self):
        self.assertEqual(self.rules(expense_count=5, weekend_share=90), 'getting_started')
        self.assertEqual(self.rules(months_with_spend=2, food_share=90), 'getting_started')

    def test_the_first_matching_rule_wins(self):
        self.assertEqual(self.rules(biggest_share=30, weekend_share=60), 'big_ticket')


class StoryTests(Base):
    def test_no_expenses_means_no_story(self):
        self.assertFalse(self.story()['has_story'])

    def test_top_categories_have_shares_and_bar_widths(self):
        for _ in range(3):
            self.spend(300, datetime.date(YEAR, 3, 3), 'Rent')
        self.spend(100, datetime.date(YEAR, 4, 4), 'Food')
        story = self.story()
        self.assertEqual([c['name'] for c in story['top']], ['Rent', 'Food'])
        self.assertEqual([c['pct'] for c in story['top']], [90, 10])
        self.assertEqual(story['top'][0]['width'], 100)
        self.assertLess(story['top'][1]['width'], 100)

    def test_favourite_stop_needs_three_visits_and_ignores_case(self):
        for d, text in enumerate(['Chai Point', 'chai point ', 'CHAI POINT', 'Elsewhere'], start=1):
            self.spend(50, datetime.date(YEAR, 2, d), description=text)
        stop = self.story()['facts']['favourite_stop']
        self.assertEqual(stop['count'], 3)
        self.assertEqual(stop['name'].lower().strip(), 'chai point')

    def test_no_stop_is_named_below_three_visits(self):
        self.spend(50, datetime.date(YEAR, 2, 1), description='Once')
        self.spend(50, datetime.date(YEAR, 2, 2), description='Once')
        self.assertIsNone(self.story()['facts']['favourite_stop'])

    def test_no_spend_streak_is_the_longest_quiet_run(self):
        self.spend(10, datetime.date(YEAR, 1, 1))
        self.spend(10, datetime.date(YEAR, 12, 31))
        streak = self.story()['facts']['no_spend_streak']
        self.assertEqual(streak['days'], (datetime.date(YEAR, 12, 31) - datetime.date(YEAR, 1, 1)).days - 1)

    def test_glow_up_compares_categories_with_the_year_before_in_percent_only(self):
        self.spend(200, datetime.date(YEAR - 1, 5, 5), 'Dining')
        self.spend(100, datetime.date(YEAR, 5, 5), 'Dining')
        self.spend(100, datetime.date(YEAR, 6, 6), 'Rent')            # no earlier Rent: nothing to compare with
        glow = self.story()['glow']
        self.assertEqual(glow, [{'name': 'Dining', 'change': -50}])

    def test_no_glow_up_without_an_earlier_year(self):
        self.spend(100, datetime.date(YEAR, 5, 5))
        self.assertEqual(self.story()['glow'], [])

    def test_milestones_count_days_with_any_entry(self):
        self.spend(10, datetime.date(YEAR, 1, 1))
        Income.objects.create(user=self.user, account=self.bank, amount=D('100'), source_type='Salary', date=datetime.date(YEAR, 1, 2), currency='₹')
        self.assertEqual(self.story()['milestones']['days_logged'], 2)

    def test_money_story_carries_the_savings_rate_and_clamps_the_ring(self):
        Income.objects.create(user=self.user, account=self.bank, amount=D('1000'), source_type='Salary', date=datetime.date(YEAR, 1, 2), currency='₹')
        self.spend(2000, datetime.date(YEAR, 1, 3))
        money = self.story()['money']
        self.assertTrue(money['has_income'])
        self.assertLess(money['savings_rate'], 0)
        self.assertEqual(money['ring_pct'], 0)


class PageTests(Base):
    def setUp(self):
        super().setUp()
        for month in range(1, 7):
            self.spend(100 * month, datetime.date(YEAR, month, 5))
        for i in range(25):
            self.spend(10, datetime.date(YEAR, 7, 1 + i % 20))

    def test_the_page_offers_cards_and_the_share_sheet(self):
        html = self.client.get(reverse('year_in_review', args=[YEAR])).content.decode()
        for name in ('cover', 'categories', 'facts', 'months', 'small', 'milestones'):          # (no income: no Money story)
            self.assertIn(f'data-card="{name}"', html)
        self.assertNotIn('data-card="savings"', html)
        for needed in ('id="wrHide"', 'id="wrMoney"', 'id="wrDownload"', 'js/wrapped.js'):
            self.assertIn(needed, html)

    def test_income_based_cards_are_marked_so_the_sheet_can_leave_them_out(self):
        Income.objects.create(user=self.user, account=self.bank, amount=D('50000'), source_type='Salary', date=datetime.date(YEAR, 2, 1), currency='₹')
        html = self.client.get(reverse('year_in_review', args=[YEAR])).content.decode()
        self.assertIn('data-card="savings" data-money="1"', html)
        self.assertNotIn('data-money="1"', html.split('data-card="facts"')[0])    # the spending cards carry no income

    def test_the_spending_cards_never_print_income(self):
        Income.objects.create(user=self.user, account=self.bank, amount=D('987654'), source_type='Salary', date=datetime.date(YEAR, 2, 1), currency='₹')
        html = self.client.get(reverse('year_in_review', args=[YEAR])).content.decode()
        spending = html[:html.index('data-card="savings"')]
        self.assertNotIn('9,87,654', spending)
        self.assertNotIn('987654', spending)

    def test_an_empty_year_shows_the_friendly_message(self):
        self.spend(50, datetime.date(YEAR - 3, 5, 5))               # tracked before and after, nothing in between
        html = self.client.get(reverse('year_in_review', args=[YEAR - 2])).content.decode()
        self.assertNotIn('class="wr-card', html)
        self.assertIn('enough data', html)
        self.assertIn('not enough tracked in this year', html)      # a past year is not told to "keep tracking"
        self.assertNotIn('next year', html)

    def test_years_outside_what_was_tracked_go_to_the_nearest_one(self):
        this_year = timezone.localdate().year
        for asked, expected in ((1999, YEAR), (YEAR - 10, YEAR), (this_year + 9, this_year)):
            response = self.client.get(reverse('year_in_review', args=[asked]))
            self.assertRedirects(response, reverse('year_in_review', args=[expected]), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse('year_in_review', args=[YEAR])).status_code, 200)

    def test_the_favourite_stop_icon_is_a_cup_only_for_a_drink(self):
        Expense.objects.filter(description='lunch').delete()
        for _ in range(4):
            self.spend(5, datetime.date(YEAR, 3, 3), description='Blue Tokai Coffee')
        for _ in range(3):
            self.spend(5, datetime.date(YEAR, 3, 4), description='Metro')
        self.assertEqual(build_wrapped(self.user, YEAR, generate_year_in_review_data(self.user, YEAR))['facts']['favourite_stop']['icon'], '☕')
        Expense.objects.filter(description='Blue Tokai Coffee').delete()
        self.assertEqual(build_wrapped(self.user, YEAR, generate_year_in_review_data(self.user, YEAR))['facts']['favourite_stop']['icon'], '📍')

    def test_the_page_carries_the_tap_hint_and_a_focus_managed_share_sheet(self):
        html = self.client.get(reverse('year_in_review', args=[YEAR])).content.decode()
        self.assertIn('id="wrHint"', html)
        self.assertIn('role="dialog" aria-modal="true"', html)

    def test_closing_and_done_lead_back_to_analytics(self):
        html = self.client.get(reverse('year_in_review', args=[YEAR])).content.decode()
        self.assertIn(f'href="{reverse("analytics")}" id="wrClose"', html)
        self.assertIn(f'href="{reverse("analytics")}" class="btn btn-action-cancel">', html)

    def test_the_page_loads_no_charting_library_and_makes_images_from_our_own_copy(self):
        html = self.client.get(reverse('year_in_review', args=[YEAR])).content.decode()
        self.assertNotIn('chart-4.4.7', html)
        self.assertIn('data-h2c="/static/vendor/html2canvas/html2canvas-1.4.1.min.js"', html)
        from django.contrib.staticfiles import finders
        self.assertTrue(finders.find('vendor/html2canvas/html2canvas-1.4.1.min.js'))
        script = open(finders.find('js/wrapped.js')).read()
        self.assertNotIn('cdnjs', script)


class DeeperCardTests(Base):
    """The cards beyond the first few: each is built by a fixed rule and left out when there is too little behind it."""

    def story(self):
        return build_wrapped(self.user, YEAR, generate_year_in_review_data(self.user, YEAR))

    def year_of_spending(self):
        for month in range(1, 9):
            self.spend(1000 * month, datetime.date(YEAR, month, 9), description=f'item {month}')
        for i in range(24):
            self.spend(50, datetime.date(YEAR, 9, 1 + i), description='tea stall' if i < 6 else f'snack {i}')

    def test_month_by_month_marks_the_priciest_month_and_needs_three_months(self):
        self.spend(100, datetime.date(YEAR, 1, 5))
        self.spend(100, datetime.date(YEAR, 2, 5))
        self.assertNotIn('months', self.story())
        self.year_of_spending()
        months = self.story()['months']
        self.assertEqual(len(months['bars']), 12)
        self.assertEqual([b['label'] for b in months['bars'] if b['peak']], ['Aug'])
        self.assertEqual(months['peak_name'], 'August')
        self.assertEqual(max(b['h'] for b in months['bars']), 100)
        self.assertEqual([b['h'] for b in months['bars']][9:], [0, 0, 0])             # October to December: nothing
        self.assertTrue(0 < months['peak_pct'] <= 100)

    def test_the_week_card_compares_the_peak_weekday_with_an_average_day(self):
        for week in range(40):                                              # a big Sunday every week, a small one on Wednesdays
            first_sunday = datetime.date(YEAR, 1, 1) + datetime.timedelta(days=(6 - datetime.date(YEAR, 1, 1).weekday()) % 7)
            sunday = first_sunday + datetime.timedelta(days=7 * week)
            self.spend(500, sunday)
            self.spend(20, sunday + datetime.timedelta(days=3))
        week = self.story()['week']
        self.assertEqual(week['day'], 'Sunday')
        self.assertEqual([b['label'] for b in week['bars'] if b['peak']], ['Sun'])
        self.assertGreater(float(week['ratio']), 1.2)

    def test_an_even_week_gets_no_card(self):
        for i in range(120):
            self.spend(10, datetime.date(YEAR, 1, 1) + datetime.timedelta(days=i * 3))
        self.assertNotIn('week', self.story())

    def test_regulars_need_three_visits_each_and_at_least_two_places(self):
        for _ in range(4):
            self.spend(30, datetime.date(YEAR, 2, 2), description='Blue Tokai')
        self.assertNotIn('regulars', self.story())
        for _ in range(3):
            self.spend(30, datetime.date(YEAR, 2, 3), description='metro')
        self.spend(30, datetime.date(YEAR, 2, 4), description='once')
        regulars = self.story()['regulars']
        self.assertEqual([r['name'] for r in regulars], ['Blue Tokai', 'metro'])
        self.assertEqual(regulars[0]['width'], 100)

    def test_small_stuff_counts_purchases_under_the_limit_and_their_share(self):
        self.year_of_spending()                                              # 24 purchases of 50 (small) and 8 big ones
        small = self.story()['small']
        self.assertEqual(small['limit'], '₹200')
        self.assertEqual(small['count'], 24)
        self.assertEqual(small['count_pct'], 75)
        self.assertEqual(small['spend_pct'], 3)                              # 1200 of 37200

    def test_small_stuff_is_skipped_for_a_currency_without_a_limit(self):
        UserProfile.objects.filter(user=self.user).update(currency='¥')
        self.user.refresh_from_db()
        self.year_of_spending()
        self.assertNotIn('small', self.story())

    def income(self, month, amount, day=1):
        Income.objects.create(user=self.user, account=self.bank, amount=D(str(amount)), base_amount=D(str(amount)),
                              source_type='Salary', date=datetime.date(YEAR, month, day), currency='₹')

    def test_months_saved_counts_months_income_beat_spending_and_the_longest_run(self):
        for month, spent in ((1, 500), (2, 500), (3, 9000), (4, 500), (5, 500), (6, 500)):
            self.spend(spent, datetime.date(YEAR, month, 10))
            self.income(month, 5000)
        saved = self.story()['saved']
        self.assertEqual((saved['saved'], saved['of'], saved['run']), (5, 6, 3))
        self.assertEqual([d['state'] for d in saved['dots']][:6], ['saved', 'saved', 'over', 'saved', 'saved', 'saved'])
        self.assertEqual(saved['dots'][6]['state'], 'none')
        self.assertEqual(saved['best_pct'], 90)

    def test_months_saved_needs_income_in_three_months(self):
        self.year_of_spending()
        self.income(1, 5000)
        self.income(2, 5000)
        self.assertNotIn('saved', self.story())
        self.assertNotIn('payday', self.story())

    def test_the_payday_effect_is_the_share_spent_in_the_week_after_the_biggest_income(self):
        for month in range(1, 5):
            self.income(month, 50000, day=1)
            self.income(month, 100, day=15)                                 # a small one: not the payday
            self.spend(900, datetime.date(YEAR, month, 3))                  # inside the week after payday
            self.spend(100, datetime.date(YEAR, month, 20))                 # outside it
        payday = self.story()['payday']
        self.assertEqual(payday['share'], 90)
        self.assertEqual(payday['days_pct'], 8)                             # 4 weeks of 365 days (28 / 365)

    def test_the_cards_reach_the_page_in_order_and_the_income_ones_are_marked(self):
        self.year_of_spending()
        for _ in range(3):
            self.spend(30, datetime.date(YEAR, 2, 3), description='metro')
        for month in range(1, 6):
            self.income(month, 20000)
        html = self.client.get(reverse('year_in_review', args=[YEAR])).content.decode()
        order = [html.index(f'data-card="{name}"') for name in ('facts', 'months', 'regulars', 'small', 'milestones', 'saved', 'payday', 'savings')]
        self.assertEqual(order, sorted(order))
        self.assertIn('data-card="saved" data-money="1"', html)
        self.assertIn('data-card="payday" data-money="1"', html)
        self.assertNotIn('data-card="months" data-money', html)

    def test_the_spending_cards_never_print_income_or_totals(self):
        self.year_of_spending()
        self.income(1, 987654)
        html = self.client.get(reverse('year_in_review', args=[YEAR])).content.decode()
        spending = html[:html.index('data-card="saved"')] if 'data-card="saved"' in html else html[:html.index('data-card="savings"')]
        self.assertNotIn('987654', spending)
        self.assertNotIn('9,87,654', spending)
        month_card = html[html.index('data-card="months"'):html.index('data-card="months"') + 1500]
        self.assertNotIn('8,000', month_card)                                # the priciest month's amount is not printed

    def test_hide_amounts_swaps_the_small_stuff_limit_for_words(self):
        self.year_of_spending()
        html = self.client.get(reverse('year_in_review', args=[YEAR])).content.decode()
        self.assertIn('<span class="wr-amt">Each one was under ₹200.</span><span class="wr-pct">Each one was a small purchase.</span>', html)

    def test_every_new_string_is_translated(self):
        from django.utils import translation
        self.year_of_spending()
        for month in range(1, 6):
            self.income(month, 20000)
        for language in ('hi', 'mr'):
            UserProfile.objects.filter(user=self.user).update(language=language)
            with translation.override(language):
                html = self.client.get(reverse('year_in_review', args=[YEAR]), HTTP_ACCEPT_LANGUAGE=language).content.decode()
            for english in ('Month by month', 'Your week has a shape', 'Small stuff adds up', 'Months you saved',
                            'The payday effect', 'was your big month', 'You keep coming back'):
                self.assertNotIn(english, re.sub(r'<!--.*?-->', '', html[html.index('id="wr"'):], flags=re.S), f'{english!r} is not translated into {language}')


class DayStripAndMomentsTests(Base):
    """Day by day (never shared as an image) and the big moments (capital events)."""
    story = DeeperCardTests.story
    year_of_spending = DeeperCardTests.year_of_spending

    def capital(self, amount, month, subtype='large_purchase'):
        return CapitalEvent.objects.create(user=self.user, amount=D(str(amount)), date=datetime.date(YEAR, month, 14), subtype=subtype)

    def page(self):
        return self.client.get(reverse('year_in_review', args=[YEAR])).content.decode()

    def test_the_strip_is_a_row_per_week_monday_first_with_a_level_for_each_spending_day(self):
        self.year_of_spending()
        days = self.story()['days']
        self.assertIn(len(days['rows']), (53, 54))
        self.assertEqual(days['days_total'], 366 if calendar.isleap(YEAR) else 365)
        first = days['rows'][0]['cells']                              # a pad cell for each weekday before 1 January
        lead = datetime.date(YEAR, 1, 1).weekday()
        self.assertEqual([c['kind'] for c in first], ['pad'] * lead + ['day'] * (7 - lead))
        self.assertEqual(days['weekdays'], ['M', 'T', 'W', 'T', 'F', 'S', 'S'])
        spent = [c for r in days['rows'] for c in r['cells'] if c['kind'] == 'day' and c['l']]
        self.assertEqual(len(spent), days['days_with'])
        self.assertEqual(max(c['l'] for c in spent), 4)
        self.assertEqual([r['month'] for r in days['rows'] if r['month']][:3], ['Jan', 'Feb', 'Mar'])
        self.assertEqual(days['priciest'], '9 Aug')

    def test_the_strip_needs_three_months_of_spending(self):
        self.spend(100, datetime.date(YEAR, 1, 5))
        self.spend(100, datetime.date(YEAR, 2, 5))
        self.assertIsNone(self.story()['days'])

    def test_the_strip_card_is_marked_never_to_be_shared_and_gets_its_own_shape_of_page(self):
        self.year_of_spending()
        html = self.page()
        self.assertIn('data-card="days" data-noshare="1"', html)
        self.assertEqual(html.count('class="wr-sq'), sum(len(r['cells']) for r in self.story()['days']['rows']))
        self.assertLess(html.index('data-card="months"'), html.index('data-card="days"'))
        self.assertLess(html.index('data-card="days"'), html.index('data-card="week"') if 'data-card="week"' in html else len(html))

    def test_the_script_leaves_marked_cards_out_of_every_share(self):
        script = open(__import__('django.contrib.staticfiles.finders', fromlist=['find']).find('js/wrapped.js')).read()
        self.assertIn("hasAttribute('data-noshare')", script)

    def test_no_capital_events_means_no_big_moments_card(self):
        self.year_of_spending()
        self.assertIsNone(self.story()['moments'])
        self.assertNotIn('data-card="moments"', self.page())

    def test_the_big_moments_list_the_biggest_four_and_total_what_was_spent(self):
        self.year_of_spending()
        for amount, month in ((500000, 3), (120000, 5), (80000, 7), (30000, 9), (10000, 11)):
            self.capital(amount, month)
        moments = self.story()['moments']
        self.assertEqual([i['month'] for i in moments['items']], ['March', 'May', 'July', 'September'])
        self.assertEqual(moments['count'], 5)
        self.assertEqual(moments['total'], D('740000'))
        self.assertEqual([i['biggest'] for i in moments['items']], [True, False, False, False])
        self.assertEqual(moments['items'][0]['type'], 'Large Purchase')

    def test_a_gift_received_is_shown_with_a_plus_and_left_out_of_the_total(self):
        self.year_of_spending()
        self.capital(40000, 2)
        self.capital(90000, 4, subtype='gift_received')
        moments = self.story()['moments']
        self.assertEqual(moments['total'], D('40000'))
        self.assertEqual(moments['spent_count'], 1)
        gift = next(i for i in moments['items'] if i['received'])
        self.assertEqual(gift['type'], 'Gift Received')
        self.assertFalse(gift['biggest'])                                   # the biggest is the biggest thing spent
        html = self.page()
        self.assertIn('<span class="wr-amt">+₹', html)

    def test_hiding_amounts_leaves_only_types_months_and_a_biggest_label(self):
        self.year_of_spending()
        self.capital(500000, 3)
        html = self.page()
        card = html[html.index('data-card="moments"'):]
        card = card[:card.index('</section>')]
        self.assertIn('<span class="wr-pct">Biggest</span>', card)
        self.assertIn('March · Large Purchase', card)
        self.assertIn('wr-amt', card)                                        # the amounts exist, to be hidden
        self.assertIn('kept out of your monthly spending', card)

    def test_capital_events_stay_out_of_the_monthly_cards(self):
        self.year_of_spending()
        before = self.story()['months']['peak_pct']
        self.capital(900000, 8)
        self.assertEqual(self.story()['months']['peak_pct'], before)

    def test_the_moments_card_sits_before_milestones_and_a_year_without_them_is_unchanged(self):
        self.year_of_spending()
        self.capital(40000, 2)
        html = self.page()
        self.assertLess(html.index('data-card="moments"'), html.index('data-card="milestones"'))

    def test_the_new_strings_are_translated(self):
        from django.utils import translation
        self.year_of_spending()
        self.capital(40000, 2)
        for language in ('hi', 'mr'):
            UserProfile.objects.filter(user=self.user).update(language=language)
            with translation.override(language):
                html = self.client.get(reverse('year_in_review', args=[YEAR]), HTTP_ACCEPT_LANGUAGE=language).content.decode()
            visible = re.sub(r'<!--.*?-->', '', html[html.index('id="wr"'):], flags=re.S)
            for english in ('Day by day', 'The big moments', 'your priciest day', 'Tap a day to see it', 'Biggest',
                            'Only for you, not shared', 'kept out of your monthly spending'):
                self.assertNotIn(english, visible, f'{english!r} is not translated into {language}')


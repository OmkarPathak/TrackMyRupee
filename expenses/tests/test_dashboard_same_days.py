"""The computer's detailed Home holds a month still running against the same days of the one before, as the phone does, and
someone with no expense yet gets one card to start from instead of a row of empty ones."""
import re
from datetime import date, datetime, time, timezone
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from expenses import home_phone
from expenses.models import Account, CapitalEvent, Category, Expense, Income, RecurringTransaction, Transfer, UserProfile
from expenses.tests.detailed import setUpModule, tearDownModule  # noqa: F401

JAN, DEC = (date(2026, 1, 1), date(2026, 1, 31)), (date(2025, 12, 1), date(2025, 12, 31))


class ComparedUntilTests(SimpleTestCase):
    def test_as_many_days_as_have_gone(self):
        self.assertEqual(home_phone.compared_until(DEC, *JAN, 0), date(2025, 12, 1))
        self.assertEqual(home_phone.compared_until(DEC, *JAN, 17), date(2025, 12, 18))

    def test_all_of_it_once_the_period_is_over_and_for_one_not_begun(self):
        self.assertIsNone(home_phone.compared_until(DEC, *JAN, 30))
        self.assertIsNone(home_phone.compared_until(DEC, *JAN, 400))
        self.assertIsNone(home_phone.compared_until(DEC, *JAN, -3))

    def test_never_past_the_end_of_a_shorter_month(self):
        feb, march = (date(2026, 2, 1), date(2026, 2, 28)), (date(2026, 3, 1), date(2026, 3, 31))
        self.assertEqual(home_phone.compared_until(feb, *march, 29), date(2026, 2, 28))


class Base(TestCase):
    TODAY = date(2026, 1, 18)

    def setUp(self):
        cache.clear()
        clock = mock.patch('django.utils.timezone.now', return_value=datetime.combine(self.TODAY, time(6, 30), tzinfo=timezone.utc))
        clock.start()
        self.addCleanup(clock.stop)
        self.user = User.objects.create_user('same-days', password='pass12345!')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', currency='₹', has_seen_tutorial=True, consent_granted=True)
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D(500000), currency='₹')
        self.fund = Account.objects.create(user=self.user, name='Fund', account_type='MUTUAL_FUND', balance=D(0), currency='₹')
        self.client.force_login(self.user)

    def spend(self, amount, when, category='Food'):
        return Expense.objects.create(user=self.user, account=self.bank, amount=D(amount), date=when, category=category, description=category)

    def earn(self, amount, when):
        Income.objects.create(user=self.user, account=self.bank, amount=D(amount), date=when, source='Salary')

    def home(self, query='?time_period=month&year=2026&month=1'):
        response = self.client.get(reverse('home') + query)
        self.assertEqual(response.status_code, 200)
        self.html = response.content.decode()
        return response.context

    def has(self, *ids):
        return [i for i in ids if f'id="{i}"' in self.html]


class SameDaysTests(Base):
    def setUp(self):
        super().setUp()
        for amount, day in ((4000, 3), (1000, 18), (9000, 19), (16000, 31)):
            self.spend(amount, date(2025, 12, day))
        self.spend(6000, date(2026, 1, 5))
        self.earn(50000, date(2025, 12, 1))
        self.earn(20000, date(2025, 12, 28))
        self.earn(50000, date(2026, 1, 1))
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.fund, amount=D(7000), converted_amount=D(7000), date=date(2025, 12, 25))

    def test_the_days_after_today_do_not_count(self):
        ctx = self.home('?year=2026&month=1')
        before = ctx['prev_month_data']
        self.assertEqual((before['expense'], before['income'], before['investments']), (D(5000), D(50000), D(0)))
        self.assertEqual(before['expense_diff_amount'], D(1000))
        self.assertEqual(str(ctx['comparison_label']), 'vs same days last month')

    def test_a_computer_and_a_phone_say_the_same(self):
        ctx = self.home('?year=2026&month=1')
        then = ctx['phone_facts']['then']
        before = ctx['prev_month_data']
        self.assertEqual((then['spent'], then['income'], then['invested']), (before['expense'], before['income'], before['investments']))
        self.assertEqual(ctx['phone_home']['delta']['strong'], '₹1,000')

    def test_a_computer_and_a_phone_agree_when_something_is_dated_ahead(self):
        self.spend(500, date(2026, 1, 20))
        ctx = self.home('?year=2026&month=1')
        self.assertEqual(ctx['prev_month_data']['expense'], D(14000))               # up to 20 December
        self.assertEqual(ctx['phone_facts']['then']['spent'], D(14000))

    def test_categories_are_held_against_the_same_days(self):
        ctx = self.home('?year=2026&month=1')
        food = next(c for c in ctx['category_limits'] if c['name'] == 'Food')
        self.assertEqual((food['trend_dir'], food['trend_pct']), ('up', 20))

    def test_what_is_spent_a_day_is_still_held_against_the_whole_month(self):
        ctx = self.home('?year=2026&month=1')
        self.assertAlmostEqual(ctx['prev_month_data']['daily_burn'], 30000 / 31)
        self.assertEqual(str(ctx['rate_comparison_label']), 'vs last month')

    def test_a_month_that_is_over_is_held_against_a_whole_one(self):
        self.spend(700, date(2025, 11, 30))
        ctx = self.home('?year=2025&month=12')
        self.assertEqual(ctx['prev_month_data']['expense'], D(700))
        self.assertEqual(str(ctx['comparison_label']), 'vs last month')

    def test_a_filter_is_kept(self):
        self.spend(300, date(2025, 12, 2), 'Travel')
        ctx = self.home('?year=2026&month=1&category=Travel')
        self.assertEqual(ctx['prev_month_data']['expense'], D(300))

    def test_the_tabs_open_on_what_was_always_there(self):
        self.home('?year=2026&month=1')
        self.assertRegex(self.html, r'class="spending-pace-tab-btn active" id="trend-days-tab-btn"')
        self.assertRegex(self.html, r'class="spending-pace-tab-btn" id="trend-total-tab-btn"')
        self.assertRegex(self.html, r'class="spending-pace-tab-btn active" id="pace-tab-btn"')
        self.assertEqual(self.has('biggest-panel', 'trend-total-panel', 'starting-card'), ['biggest-panel', 'trend-total-panel'])

    def test_what_can_be_spent_a_day(self):
        Category.objects.update_or_create(user=self.user, name='Food', defaults={'limit': D(19000)})
        self.home('?year=2026&month=1')
        line = re.sub(r'<[^>]+>', '', self.html[self.html.index('id="pace-a-day">') + 16:][:260])
        self.assertTrue(line.startswith('₹1,000 a day keeps you inside your budget for the next 13 days.'), line)

    def test_no_such_line_once_the_budget_is_spent(self):
        Category.objects.update_or_create(user=self.user, name='Food', defaults={'limit': D(5000)})
        self.home('?year=2026&month=1')
        self.assertNotIn('pace-a-day', self.html)

    def test_what_is_coming_up(self):
        self.home('?year=2026&month=1')
        self.assertEqual(self.has('recurringTabs'), [])
        RecurringTransaction.objects.create(user=self.user, transaction_type='EXPENSE', description='Netflix', amount=D(649), category='Fun', account=self.bank,
                                            frequency='MONTHLY', start_date=date(2025, 9, 20), last_processed_date=date(2025, 12, 20), is_active=True)
        cache.clear()
        ctx = self.home('?year=2026&month=1')
        self.assertEqual(self.has('recurringTabs', 'coming-panel', 'all-recurring-panel'), ['recurringTabs', 'coming-panel', 'all-recurring-panel'])
        self.assertEqual([(c['name'], c['date'], c['when']) for c in ctx['phone_home']['coming']], [('Netflix', '20 Jan', 'in 2 days')])

    def test_how_far_ahead_in_words(self):
        for day, words in ((18, 'Today'), (19, 'Tomorrow'), (20, 'in 2 days')):
            self.assertEqual(home_phone._when(date(2026, 1, day), self.TODAY), words)

    def test_in_hindi_and_marathi(self):
        for language, words in (('hi', 'पिछले महीने के इन्हीं दिनों'), ('mr', 'मागच्या महिन्यातील याच दिवसांच्या')):
            UserProfile.objects.filter(user=self.user).update(language=language)
            self.user.refresh_from_db()
            cache.clear()
            self.home('?year=2026&month=1')
            self.assertIn(words, self.html)
            self.assertNotIn('vs same days', self.html)


class StartingCardTests(Base):
    EMPTY = ('spendingPaceTabs', 'topCategoriesCard', 'trendChart', 'categoryChart', 'paymentChart')

    def page(self):
        cache.clear()
        ctx = self.home('?year=2026&month=1')
        self.assertEqual(self.html.count('<div') - self.html.count('</div>'), 0)
        return ctx

    def test_one_card_with_one_button_in_place_of_the_empty_ones(self):
        ctx = self.page()
        self.assertEqual(ctx['starting']['width'], 8)
        self.assertEqual(self.has('starting-card', *self.EMPTY), ['starting-card'])
        for title in ('Recent Activity', 'Payment Method', 'Category Distribution', 'Spending Analysis'):
            self.assertNotRegex(self.html, rf'>\s*{title}\s*<|</span> {title}')
        for title in ('Recurring Commitments', 'Expense Projection', 'Asset Allocation'):
            self.assertIn(title, self.html)

    def test_an_income_keeps_its_cards(self):
        self.earn(50000, date(2026, 1, 3))
        ctx = self.page()
        self.assertEqual((ctx['starting']['width'], ctx['starting']['health'], ctx['starting']['recent']), (4, True, True))
        self.assertIn('starting-card', self.html)
        self.assertIn('Recent Activity', self.html)
        self.assertIn('Savings progress', self.html)

    def test_a_budget_alone_has_nothing_to_show_yet(self):
        Category.objects.update_or_create(user=self.user, name='Food', defaults={'limit': D(9000)})
        self.page()
        self.assertEqual(self.has('starting-card', *self.EMPTY), ['starting-card'])

    def test_spending_that_is_not_an_expense_keeps_the_pace(self):
        CapitalEvent.objects.create(user=self.user, account=self.bank, subtype='other', currency='₹', amount=D(30000),
                                    date=date(2026, 1, 4), exclude_from_averages=False)
        ctx = self.page()
        self.assertEqual((ctx['starting']['pace'], ctx['starting']['width']), (True, 12))
        self.assertEqual(self.has('starting-card', 'spendingPaceTabs'), ['starting-card', 'spendingPaceTabs'])

    def test_gone_with_the_first_expense_and_for_good(self):
        first = self.spend(100, date(2026, 1, 2))
        ctx = self.page()
        self.assertNotIn('starting', ctx)
        first.date = date(2025, 10, 2)                      # nothing this month, but not someone new
        first.save()
        ctx = self.page()
        self.assertNotIn('starting', ctx)
        self.assertIn('data-scene="receipt"', self.html)
        self.assertEqual(self.has('starting-card', 'topCategoriesCard'), ['topCategoriesCard'])

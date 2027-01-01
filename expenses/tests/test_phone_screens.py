"""The pages behind "Look closer" on a phone: what each says, and that each is only its owner's."""
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse

from expenses.analytics import blocks
from expenses.analytics.screens import SCREENS
from expenses.analytics.spendlog import Entry, add_months, looks_like_bills, plain
from expenses.budgets import normalize_category
from expenses.models import Account, BudgetLimitVersion, CapitalEvent, Category, Expense, Income, LoanRepayment, RecurringTransaction, Transfer
from expenses.tests.detailed import setUpModule, tearDownModule  # noqa: F401
from expenses.tests.test_phone_report import Base

D = Decimal


def entry(text, amount, day, category='Bills'):
    return Entry(uuid4(), day, text, category, D(amount), 'UPI')


class LooksLikeABillTests(SimpleTestCase):
    def monthly(self, text, *amounts, day=5):
        return [entry(text, a, add_months(date(2025, 8, 1), i).replace(day=day)) for i, a in enumerate(amounts)]

    def test_three_months_in_a_row_about_the_same_is_a_bill(self):
        bill, = looks_like_bills(self.monthly('Broadband', 1179, 1179, 1250))
        self.assertEqual((bill.name, bill.amount, bill.months), ('Broadband', D(1250), 3))

    def test_the_month_in_its_name_does_not_make_it_another_payment(self):
        rows = [entry(f'Rent {d:%b %Y}', 18000, d) for d in (date(2025, 10, 5), date(2025, 11, 5), date(2025, 12, 5))]
        self.assertEqual(len(looks_like_bills(rows)), 1)
        self.assertEqual(plain('Rent Dec 2025 (recurring)'), 'rent')

    def test_what_is_not_a_bill(self):
        weekly = [entry('Dinner out', 800, date(2025, 10, 4) + timedelta(days=7 * i)) for i in range(12)]
        self.assertEqual(looks_like_bills(weekly), [])
        self.assertEqual(looks_like_bills(self.monthly('Gym', 900, 900)), [])                       # twice
        self.assertEqual(looks_like_bills(self.monthly('Shopping', 500, 2500, 900)), [])            # never the same
        self.assertEqual(looks_like_bills(self.monthly('Refunded', 0, 0, 0)), [])

    def test_a_month_added_to_the_31st_stays_in_the_next_month(self):
        self.assertEqual(add_months(date(2026, 1, 1), 13), date(2027, 2, 1))
        self.assertEqual(add_months(date(2026, 1, 1), -1), date(2025, 12, 1))


class BlockTests(SimpleTestCase):
    def test_a_name_someone_typed_is_never_read_as_html(self):
        text = blocks.say('%(name)s rose.', name=blocks.strong('<script>x</script>'))
        self.assertNotIn('<script>', text)
        self.assertIn('&lt;script&gt;', text)
        self.assertNotIn('<b', blocks.say('%(name)s rose.', name='<b onclick=1>'))

    def test_bars_without_a_rule(self):
        self.assertEqual(blocks.bars('x', [{'label': 'Mon', 'text': '5', 'full': '5', 'parts': [blocks.part(5)]}], 'Days')['kind'], 'bars')
        self.assertIsNone(blocks.bars('x', [{'label': 'Mon', 'text': '0', 'full': '0', 'parts': [blocks.part(0)]}], 'Days'))


class ScreenBase(Base):
    def page(self, tab, key, **params):
        cache.clear()
        response = self.client.get(reverse('analytics-page', args=[tab, key]), {'time_period': 'last_month', **params})
        self.assertEqual(response.status_code, 200)
        return response

    def screen(self, tab, key, **params):
        return self.page(tab, key, **params).context['s']

    def limit(self, name, amount):
        category = Category.objects.get_or_create(user=self.user, name=name)[0]
        BudgetLimitVersion.objects.create(user=self.user, category=category, category_name=normalize_category(name), amount=D(amount), effective_from=date(2025, 11, 1))

    def rows(self, screen, kind='rows'):
        return [r for b in screen['blocks'] if b['kind'] == kind for r in b['items']]


class DoorTests(ScreenBase):
    def test_a_page_that_does_not_exist(self):
        for tab, key in (('spend', 'nothing'), ('nothing', 'categories'), ('spend', 'income')):
            self.assertEqual(self.client.get(reverse('analytics-page', args=[tab, key])).status_code, 404)

    def test_signed_out(self):
        self.client.logout()
        response = self.client.get(reverse('analytics-page', args=['spend', 'categories']))
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response['Location'])

    def test_it_is_only_about_the_person_signed_in(self):
        self.page('spend', 'categories')
        other = User.objects.create_user('someone-else', password='pw')
        other.profile.has_seen_tutorial = other.profile.consent_granted = True
        other.profile.save()
        self.client.force_login(other)
        for tab, keys in SCREENS.items():
            for key in [*keys, *(['year'] if tab == 'spend' else [])]:
                with self.subTest(page=key):
                    # (the first person's copy is still in the cache)
                    html = self.client.get(reverse('analytics-page', args=[tab, key]), {'time_period': 'last_month'}).content.decode()
                    for theirs in ('Rent', 'Salary', 'Car', '6,000', '50,000'):
                        self.assertNotIn(theirs, html)

    def test_every_page_opens_for_every_period_with_and_without_filters(self):
        for tab, keys in SCREENS.items():
            for key in [*keys, *(['year'] if tab == 'spend' else [])]:
                for params in ({'time_period': 'today'}, {'time_period': 'all'}, {'time_period': 'this_year'}, {'time_period': 'last_6_months'},
                               {'category': 'Food'}, {'category': 'No such thing'},
                               {'time_period': 'custom', 'start_date': '2025-12-05', 'end_date': '2025-12-05'},
                               {'time_period': 'custom', 'start_date': '2018-01-01', 'end_date': '2026-01-15'}):
                    with self.subTest(page=key, **params):
                        self.page(tab, key, **params)

    def test_a_name_with_html_in_it_is_shown_as_it_was_typed(self):
        nasty = '<img src=x onerror=alert(1)>'
        for month in (10, 11, 12):
            self.spend(nasty[:50], 2000, date(2025, month, 8))
        for tab, keys in SCREENS.items():
            for key in [*keys, *(['year'] if tab == 'spend' else [])]:
                with self.subTest(page=key):
                    self.assertNotIn('<img src=x', self.page(tab, key).content.decode())


class SpendingPagesTests(ScreenBase):
    def test_a_payment_that_looks_like_a_bill_can_be_added_and_then_is_one(self):
        for month in (10, 11, 12):
            self.spend('Gym', 900, date(2025, month, 8))
        screen = self.screen('spend', 'planned')
        row = next(r for r in self.rows(screen) if 'Gym' in str(r['title']))
        self.assertIn(f"from_expense={Expense.objects.get(description='Gym', date=date(2025, 12, 8)).uuid}", row['add'])
        self.assertEqual(str(row['title']), 'Gym, ₹900')
        self.assertContains(self.client.get(row['add']), 'Gym')
        RecurringTransaction.objects.create(user=self.user, description='Gym', amount=D(900), transaction_type='EXPENSE', category='Gym', frequency='MONTHLY',
                                            start_date=date(2026, 1, 8), account=self.bank)
        screen = self.screen('spend', 'planned')
        self.assertEqual((screen['figure'], screen['unit']), ('₹900', 'planned'))
        self.assertFalse(any('Looks like a bill' == b.get('title') for b in screen['blocks']))

    def test_a_premium_due_once_a_year_is_in_the_months_ahead(self):
        RecurringTransaction.objects.create(user=self.user, description='Term plan', amount=D(18500), transaction_type='INSURANCE_PREMIUM', category='Insurance',
                                            frequency='YEARLY', start_date=date(2026, 2, 4), account=self.bank)
        screen = self.screen('spend', 'next')
        self.assertIn('Term plan', str(screen['lead']))
        self.assertIn('₹18,500', [r.get('amount') for r in self.rows(screen)])

    def test_rent_does_not_make_its_day_the_costliest(self):
        for month in (9, 10, 11, 12):
            self.spend('Flat', 18000, date(2025, month, 2))
        for i in range(8):
            self.spend('Dinner', 900, date(2025, 10, 4) + timedelta(days=7 * i))                      # Saturdays
        screen = self.screen('spend', 'weekdays', time_period='custom', start_date='2025-10-01', end_date='2025-11-24')
        self.assertEqual(screen['figure'], 'Saturday')

    def test_limits_crossed(self):
        self.limit('Food', 3000)
        screen = self.screen('spend', 'budget')
        self.assertEqual((screen['figure'], screen['unit']), ('1 of 1', 'limits crossed'))
        self.assertIn('₹1,000', str(screen['lead']))

    def test_the_year_counts_days_gone_and_not_those_ahead(self):
        self.spend('Food', 500, date(2026, 1, 3))
        self.spend('Booked', 9000, date(2026, 1, 28))
        html = self.page('spend', 'year', time_period='this_month').content.decode()
        self.assertIn('>14<', html.replace(' ', '').replace('\n', ''))                                # of 15 days gone
        self.assertNotIn('The costliest was 28 January', html)


class CashflowPagesTests(ScreenBase):
    def test_to_reach_twenty_percent(self):
        Expense.objects.filter(category='Food').update(amount=D(40000), base_amount=D(40000))
        for month in (8, 9, 10, 11):
            Income.objects.create(user=self.user, date=date(2025, month, 1), amount=D(50000), source='Salary', account=self.bank)
            self.spend('Living', 45000, date(2025, month, 15))
        screen = self.screen('cashflow', 'rate', time_period='custom', start_date='2025-08-01', end_date='2025-12-31')
        text = str([b for b in screen['blocks'] if b['kind'] == 'note'])
        self.assertIn('₹10,000', text)
        self.assertIn('₹40,000 or less', text.replace('</strong>', '').replace('</b>', ''))

    def test_a_rate_that_rounds_to_nothing_has_no_minus(self):
        from expenses.analytics.screens_cashflow import _rate
        self.assertEqual([_rate(D(v)) for v in ('-0.2', '0.2', '-3', '48')], ['0%', '0%', '−3%', '48%'])


    def test_rises_and_falls_are_drawn_to_one_scale(self):
        LoanRepayment.objects.all().delete()
        Expense.objects.filter(user=self.user).delete()
        for name, was, now in (('Food', 100, 1100), ('Gifts', 100, 600), ('Travel', 350, 100)):
            self.spend(name, was, date(2025, 11, 10))
            self.spend(name, now, date(2025, 12, 10))
        block = next(b for b in self.screen('spend', 'changes')['blocks'] if b['kind'] == 'moves')
        self.assertEqual((block['fell'], block['rose']), (25.0, 100.0))
        self.assertEqual([(i['up'], i['width']) for i in block['items']], [(True, 100.0), (True, 50.0), (False, 100.0)])

    def test_the_dates_it_is_held_against_are_said(self):
        self.spend('Food', 500, date(2025, 11, 10))
        self.spend('Food', 900, date(2025, 12, 10))
        self.assertEqual(self.screen('spend', 'changes')['against'], '31 Oct – 30 Nov 2025')

    def test_cashback_is_named_when_it_is_left_out(self):
        Income.objects.create(user=self.user, date=date(2025, 12, 9), amount=D(700), source='Card', source_type='Cashback & Rewards', account=self.bank)
        Income.objects.create(user=self.user, date=date(2025, 12, 1), amount=D(50000), source='Salary', source_type='Salary', account=self.bank)
        Income.objects.create(user=self.user, date=date(2025, 12, 9), amount=D(900), source='Shop', source_type='Business', account=self.bank)
        text = str(self.screen('cashflow', 'income'))
        self.assertIn('₹700 of cashback and refunds also came in', text)

    def test_more_taken_out_of_investments_than_put_in_is_said(self):
        fund = Account.objects.create(user=self.user, name='Fund', account_type='MUTUAL_FUND', balance=D(90000))
        Transfer.objects.create(user=self.user, from_account=fund, to_account=self.bank, amount=D(40000), date=date(2025, 12, 15))
        self.assertIn('You took ₹40,000 more out of investments', str(self.screen('cashflow', 'map')['lead']))


class NetWorthPagesTests(ScreenBase):
    def test_the_steps_add_up_to_the_change(self):
        CapitalEvent.objects.create(user=self.user, date=date(2025, 12, 12), amount=D(20000), category='Vehicle', subtype='vehicle_purchase', account=self.bank,
                                    exclude_from_averages=True)
        response = self.page('networth', 'bridge')
        screen = response.context['s']
        self.assertIsNotNone(screen)
        number = lambda t: D(str(t).replace('₹', '').replace(',', '').replace('−', '-').replace('+', ''))
        rows = self.rows(screen)
        self.assertAlmostEqual(sum(number(r['amount']) for r in rows[:-1]), number(rows[-1]['amount']), delta=3)
        self.assertIn('Big purchases', [str(r['title']) for r in rows])


class PaceTests(ScreenBase):
    def pace(self, **params):
        cache.clear()
        return self.home(**params)['pace']

    def test_what_is_left_over_the_days_left(self):
        self.limit('Food', 10000)
        self.spend('Food', 2000, date(2026, 1, 3))
        self.spend('Gifts', 700, date(2026, 1, 4))
        pace = self.pace()
        self.assertEqual((pace['figure'], pace['unit'], pace['when']), ('₹500', 'a day', 'January, day 15 of 31'))    # 8,000 over 16 days
        text = str(pace['blocks'])
        self.assertIn('₹700 went to categories without a limit', text)
        self.assertIn('Budget ₹10,000', text)

    def test_already_over(self):
        self.limit('Food', 1000)
        self.spend('Food', 2500, date(2026, 1, 3))
        pace = self.pace()
        self.assertEqual((pace['figure'], pace['unit']), ('₹1,500', 'over budget'))

    def test_a_month_that_is_over(self):
        self.limit('Food', 5000)
        pace = self.pace(time_period='last_month')
        self.assertEqual((pace['figure'], pace['unit']), ('₹1,000', 'under budget'))
        self.assertNotIn('Days to go', str(pace['blocks']))

    def test_without_a_budget_it_offers_one(self):
        self.spend('Food', 1500, date(2026, 1, 3))
        pace = self.pace()
        self.assertEqual((pace['figure'], pace['unit']), ('₹100', 'a day'))
        self.assertIn('₹3,100', str(pace['lead']))
        self.assertIn(reverse('budget'), str(pace['blocks']))

    def test_every_period_and_an_empty_account(self):
        for period in ('today', 'this_week', 'last_3_months', 'this_year', 'all'):
            with self.subTest(period=period):
                self.assertTrue(self.pace(time_period=period)['figure'])
        Expense.objects.all().delete()
        self.assertEqual(self.pace()['figure'], '₹0')

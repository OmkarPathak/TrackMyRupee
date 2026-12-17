"""The Cashflow tab's month-by-month cards, the health check's wording, and the verdict chip."""
import datetime

from expenses.analytics import cashflow
from expenses.tests.test_analytics_page import LAST_YEAR, LAST_YEAR_RANGE, PageCase


def month(n):
    return datetime.date(LAST_YEAR, n, 10)


class CashflowCardsTests(PageCase):
    def build(self, **params):
        return cashflow.build(self.page('cashflow', **{**LAST_YEAR_RANGE, **params}))

    def seed_months(self):
        self.income(100000, when=month(1))
        self.expense(40000, when=month(1), category='Rent')
        self.income(100000, when=month(2))
        self.expense(130000, when=month(2), category='Rent')           # a month that spent more than it earned

    def test_each_month_of_income_is_split_into_shares_that_sum_to_a_whole(self):
        self.seed_months()
        split = self.build()['income_split']
        self.assertEqual([r['label'] for r in split['rows']][:2], ['Jan', 'Feb'])
        for row in split['rows']:
            self.assertAlmostEqual(sum(s['pct'] for s in row['segments']), 100.0, places=1)
        self.assertEqual(split['rows'][0]['kept_text'], '60%')
        self.assertEqual(split['labels'][:2], ['Jan', 'Feb'])
        for i in range(len(split['labels'])):
            self.assertAlmostEqual(sum(series['values'][i] for series in split['series']), 100.0, places=1)
        self.assertFalse(split['rows'][0]['over'])

    def test_a_month_that_spent_more_than_it_earned_has_no_kept_share_and_is_marked(self):
        self.seed_months()
        feb = self.build()['income_split']['rows'][1]
        self.assertTrue(feb['over'])
        self.assertTrue(feb['kept_text'].startswith('−'))
        self.assertNotIn('kept', [s['tone'] for s in feb['segments']])

    def test_one_month_is_not_enough_for_a_month_by_month_card(self):
        self.income(100000, when=month(1))
        self.expense(10000, when=month(1))
        data = self.build()
        self.assertIsNone(data['income_split'])
        self.assertIsNone(data['rate_months'])

    def test_the_savings_rate_of_each_month_matches_the_savings_module_and_marks_big_purchases(self):
        self.seed_months()
        self.capital(20000, when=month(2))
        rate = self.build()['rate_months']
        self.assertEqual(rate['values'][0], 60.0)
        self.assertEqual(rate['flagged'], [False, True])
        self.assertTrue(rate['has_big'])
        self.assertEqual(rate['overall'], round(float(self.page('cashflow', **LAST_YEAR_RANGE).summary.rate), 1))
        self.assertEqual(len(rate['tips']), 2)

    def test_income_sources_need_two_kinds_and_share_the_total(self):
        self.income(60000, when=month(1), source_type='Salary')
        self.income(40000, when=month(2), source_type='Freelance')
        sources = self.build()['sources']
        self.assertEqual([round(r['share']) for r in sources['rows']], [60, 40])
        self.assertEqual(sources['total'], '₹1,00,000')

    def test_one_kind_of_income_has_no_sources_card_and_an_account_filter_hides_it(self):
        self.income(60000, when=month(1), source_type='Salary')
        self.assertIsNone(self.build()['sources'])
        self.income(40000, when=month(2), source_type='Freelance')
        self.assertIsNone(self.build(account=[self.bank.pk])['sources'])

    def test_the_health_check_says_what_good_looks_like_and_its_verdict_in_words(self):
        self.seed_months()
        rows = {r['label']: r for r in self.build()['health']}
        savings = rows['Savings rate']
        self.assertEqual(savings['goal'], 'Good is 20% or more.')
        self.assertIn(savings['status'], ('Good', 'Watch', 'Needs attention'))
        self.assertEqual(rows['Emergency fund']['goal'], 'Good is 6 months or more.')

    def test_the_attention_count_matches_the_rows_that_are_not_good(self):
        self.seed_months()
        data = self.build()
        self.assertEqual(data['attention'], sum(1 for r in data['health'] if r['tone'] in ('warn', 'bad')))

    def test_the_loan_row_appears_only_when_loan_payments_were_made(self):
        self.seed_months()
        self.assertNotIn('Loan payments to income', [r['label'] for r in self.build()['health']])

    def test_the_verdict_chip_is_shared_with_the_spending_tab(self):
        self.income(100000, when=month(1))
        self.expense(30000, when=month(1))
        self.assertEqual(self.build()['headline']['status'], 'excellent')

    def test_the_page_renders_the_new_cards(self):
        self.seed_months()
        html = self.tab('analytics-cashflow', **LAST_YEAR_RANGE).content.decode()
        for text in ('This period at a glance', 'Savings rate, month by month', 'anx-data-rate'):
            self.assertIn(text, html)


class SankeyFitTests(PageCase):
    def test_the_account_ribbons_never_add_up_to_more_than_the_invested_block(self):
        """Invested is net of withdrawals but each account shows what went in, so the ribbons are scaled to fit the
        block (otherwise they spill past it and look as if they leave "Kept as cash") and keep their real labels."""
        from decimal import Decimal as D

        from expenses.models import Transfer
        when = datetime.date(LAST_YEAR, 3, 10)
        self.income(100000, when=when)
        funds, other, sold = self.funds('Funds'), self.funds('Other fund'), self.funds('Sold fund')
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=funds, amount=D('50000'), date=when)
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=other, amount=D('10000'), date=when)
        # money taken out of a third fund lowers the net "Invested", but that fund has no block of its own
        Transfer.objects.create(user=self.user, from_account=sold, to_account=self.bank, amount=D('30000'), date=when)
        model = cashflow.sankey(self.page('cashflow', **LAST_YEAR_RANGE))
        nodes = {n['id']: n for n in model['nodes']}
        out = [f for f in model['links'] if f['source'] == 'invested']
        self.assertEqual(round(nodes['invested']['value']), 30000)
        self.assertEqual(round(sum(f['value'] for f in out)), 30000)
        self.assertEqual(sorted(f['value_text'] for f in out), ['₹10,000', '₹50,000'])
        big = next(n for n in model['nodes'] if n['label'] == 'Funds')
        self.assertEqual(big['value_text'], '₹50,000')
        self.assertEqual(round(big['value']), 25000)


class FlowGroupsTests(PageCase):
    def test_the_breakdown_list_groups_each_block_with_what_is_inside_it(self):
        self.income(100000, when=datetime.date(LAST_YEAR, 3, 10))
        self.expense(30000, when=datetime.date(LAST_YEAR, 3, 11), category='Rent')
        groups = cashflow.sankey(self.page('cashflow', **LAST_YEAR_RANGE))['groups']
        living = next(g for g in groups if g['node']['id'] == 'living')
        self.assertEqual([c['label'] for c in living['children']], ['Rent'])
        self.assertEqual(next(g for g in groups if g['node']['id'] == 'kept')['children'], [])


class LongPeriodLabelTests(PageCase):
    def test_the_month_cards_name_months_even_when_the_period_is_cut_into_quarters(self):
        wide = {'time_period': 'custom', 'start_date': f'{LAST_YEAR - 2}-01-01', 'end_date': f'{LAST_YEAR}-12-31'}
        for when in (datetime.date(LAST_YEAR - 1, 11, 5), datetime.date(LAST_YEAR, 2, 5), datetime.date(LAST_YEAR, 3, 5)):
            self.income(100000, when=when)
            self.expense(40000, when=when)
        page = self.page('cashflow', **wide)
        for card in (cashflow.income_split(page), cashflow.rate_by_month(page)):
            self.assertEqual(card['labels'], [f"Nov {str(LAST_YEAR - 1)[2:]}", f"Feb {str(LAST_YEAR)[2:]}", f"Mar {str(LAST_YEAR)[2:]}"])


class LoanRowTests(PageCase):
    def test_loan_interest_gets_a_row_so_the_category_rows_add_up_to_spending(self):
        from expenses.analytics import spending
        self.income(100000, when=datetime.date(LAST_YEAR, 3, 5))
        self.expense(30000, when=datetime.date(LAST_YEAR, 3, 6), category='Rent')
        page = self.page('spend', **LAST_YEAR_RANGE)
        rows = spending.category_rows(page)
        self.assertEqual([r['name'] for r in rows], ['Rent'])        # no loan, no extra row
        from decimal import Decimal as D

        from expenses.models import Loan, LoanRepayment
        loan = Loan.objects.create(user=self.user, name='L', loan_type='HOME', initial_principal=D('50000'),
                                   duration_months=12, start_date=datetime.date(LAST_YEAR, 1, 1), is_active=True)
        LoanRepayment.objects.create(loan=loan, from_account=self.bank, date=datetime.date(LAST_YEAR, 3, 7),
                                     amount=D('5000'), principal_portion=D('4000'), interest_portion=D('1000'))
        page = self.page('spend', **LAST_YEAR_RANGE)
        rows = spending.category_rows(page)
        self.assertEqual([r['name'] for r in rows], ['Rent', 'Loan interest'])
        self.assertEqual(rows[1]['amount'], '₹1,000')
        self.assertEqual(sum(float(r['share']) for r in rows), 100.0)


class SpendingTilesTests(PageCase):
    def test_the_spending_tab_has_its_own_four_figures_and_leaves_income_to_cashflow(self):
        from expenses.analytics import spending
        self.income(100000, when=datetime.date(LAST_YEAR, 3, 5))
        self.expense(30000, when=datetime.date(LAST_YEAR, 3, 6), category='Rent')
        self.expense(10000, when=datetime.date(LAST_YEAR, 3, 8), category='Food')
        tiles = {t['key']: t for t in spending.tiles(self.page('spend', **LAST_YEAR_RANGE))}
        self.assertEqual(list(tiles), ['spending', 'per_day', 'top', 'peak'])
        self.assertEqual(tiles['spending']['value'], '₹40,000')
        self.assertEqual(tiles['top']['value'], 'Rent')
        self.assertEqual(tiles['peak']['value'], '₹30,000')


class BudgetAgainstActualTests(PageCase):
    def limit(self, category, amount, month=None):
        from expenses.models import BudgetLimitVersion, Category
        Category.objects.get_or_create(user=self.user, name=category)
        BudgetLimitVersion.objects.create(user=self.user, category_name=category.lower(), amount=amount,
                                          effective_from=month or datetime.date(LAST_YEAR, 1, 1))

    def card(self, **params):
        from expenses.analytics import spending
        return spending.budget_vs_actual(self.page('spend', **{**LAST_YEAR_RANGE, **params}))

    def test_nothing_spent_means_no_card(self):
        self.assertIsNone(self.card())

    def test_spending_with_no_limits_set_points_to_the_budgets_page(self):
        self.expense(100, when=datetime.date(LAST_YEAR, 3, 5), category='Food')
        card = self.card()
        self.assertTrue(card['none_set'])
        self.assertIn('/budget/', card['href'])

    def test_limits_are_scaled_to_the_period_and_the_worst_category_comes_first(self):
        self.limit('Food', 1000)
        self.limit('Rent', 10000)
        self.expense(24000, when=datetime.date(LAST_YEAR, 3, 5), category='Food')        # a year's limit is 12 000
        self.expense(30000, when=datetime.date(LAST_YEAR, 3, 6), category='Rent')        # a year's limit is 120 000
        card = self.card()
        self.assertEqual([r['name'] for r in card['rows']], ['Food', 'Rent'])
        self.assertEqual((card['rows'][0]['status'], card['rows'][1]['status']), ('over', 'ontrack'))
        self.assertEqual(card['rows'][0]['text'], '₹24,000 of ₹12,000')
        self.assertEqual(card['rows'][0]['width'], 100.0)                                 # the bar stops at the limit
        self.assertEqual(card['over'], 1)

    def test_a_budgeted_category_with_no_spending_is_within_its_limit(self):
        self.limit('Food', 1000)
        self.expense(100, when=datetime.date(LAST_YEAR, 3, 5), category='Rent')
        card = self.card()
        self.assertEqual(card['rows'][0]['status'], 'ontrack')
        self.assertEqual(card['over'], 0)

    def test_an_account_filter_hides_it_because_limits_belong_to_categories(self):
        self.limit('Food', 1000)
        self.expense(100, when=datetime.date(LAST_YEAR, 3, 5), category='Food')
        self.assertIsNone(self.card(account=[self.bank.pk]))

    def test_a_category_filter_narrows_it_to_those_categories(self):
        self.limit('Food', 1000)
        self.limit('Rent', 1000)
        self.expense(100, when=datetime.date(LAST_YEAR, 3, 5), category='Food')
        self.expense(100, when=datetime.date(LAST_YEAR, 3, 6), category='Rent')
        self.assertEqual([r['name'] for r in self.card(category=['Food'])['rows']], ['Food'])

    def test_extra_categories_are_counted_not_listed(self):
        for i in range(8):
            self.limit(f'Cat{i}', 1000)
            self.expense(10, when=datetime.date(LAST_YEAR, 3, 5), category=f'Cat{i}')
        card = self.card()
        self.assertEqual((len(card['rows']), card['more']), (6, 2))


    def test_only_months_that_had_a_limit_count_against_it(self):
        """A limit that starts in November must not be judged against a whole year's spending."""
        self.limit('Food', 1000, month=datetime.date(LAST_YEAR, 11, 1))
        self.expense(50000, when=datetime.date(LAST_YEAR, 3, 5), category='Food')        # before the limit existed
        self.expense(800, when=datetime.date(LAST_YEAR, 11, 5), category='Food')
        row = self.card()['rows'][0]
        self.assertEqual(row['text'], '₹800 of ₹2,000')                                  # November and December only
        self.assertEqual(row['status'], 'ontrack')


class DebtChartTests(PageCase):
    def chart(self):
        from expenses.analytics import wealth
        return wealth.build(self.page('networth', time_period='last_3_months'))['debt']

    def test_no_loans_or_cards_means_no_card(self):
        from expenses.models import Account
        Account.objects.filter(user=self.user).delete()
        Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=100, currency='₹')
        self.assertIsNone(self.chart())

    def test_what_you_owe_is_one_positive_line_that_ends_at_the_current_figure(self):
        from expenses.models import Account
        Account.objects.create(user=self.user, name='Card', account_type='CREDIT_CARD', balance=-30000, currency='₹')
        chart = self.chart()
        self.assertEqual(chart['values'][-1], 30000.0)
        self.assertTrue(all(v >= 0 for v in chart['values']))
        self.assertEqual(chart['now'], '₹30,000')



class EmptyStateTests(PageCase):
    def test_a_period_with_nothing_in_it_shows_the_empty_state_and_no_rows_of_zeros(self):
        self.income(100, when=datetime.date(LAST_YEAR - 3, 3, 5))                 # data exists, just not in this period
        for name in ('analytics', 'analytics-cashflow'):
            html = self.tab(name, **LAST_YEAR_RANGE).content.decode()
            self.assertIn('Nothing to show for this period', html)
            self.assertNotIn('This period at a glance', html)

    def test_an_account_with_no_transactions_at_all_is_invited_to_add_one(self):
        from expenses.models import Expense, Income
        Expense.objects.filter(user=self.user).delete()
        Income.objects.filter(user=self.user).delete()
        for name in ('analytics', 'analytics-cashflow'):
            html = self.tab(name).content.decode()
            self.assertIn('Nothing to analyse yet', html)
            self.assertIn('Add an expense', html)

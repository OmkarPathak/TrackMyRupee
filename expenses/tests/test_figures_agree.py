"""The same figure reads the same wherever it is shown: on two pages, and on a phone and a computer."""
import datetime
import re
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from expenses import dashboard_simple as simple
from expenses.ledger_read_service import LedgerReadService
from expenses.models import Income, Loan, LoanInterestRate, LoanRepayment
from expenses.templatetags.digit_filters import ind_comma
from expenses.views.dashboard_networth import net_worth_card

from .test_analytics_cashflow_cards import LAST_YEAR, LAST_YEAR_RANGE, PageCase
from .test_budget_regression import Scenario
from .test_investments_page import Base as InvestmentsBase
from .test_transactions_phone import Base as TransactionsBase

D = Decimal


def text(html):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', html))


class TransactionsHeaderTests(TransactionsBase):
    def header(self, **query):
        html = self.client.get(reverse('all-transactions'), query).content.decode()
        return text(html[html.index('d-none d-md-block" style="font-size: 0.875rem;"'):html.index('data-bs-popper-config')])

    def test_a_type_filter_counts_only_that_type(self):
        self.expense()
        Income.objects.create(user=self.user, date=self.today, amount=D('900'), source='Pay', account=self.bank)
        everything, only = self.header(), self.header(type='INCOME')
        self.assertIn('2 transactions', everything)
        self.assertIn('1 expense ', everything)
        self.assertIn('1 transaction ', only)
        self.assertNotIn('expense', only)
        self.assertIn('₹900', only)


class NetWorthMoveTests(TransactionsBase):
    def test_accounts_and_the_dashboard_say_the_same(self):
        self.expense(date=self.today)
        cache.clear()
        card = net_worth_card(self.user, currency_symbol='₹')
        change = self.client.get(reverse('account-list')).context['net_worth_change']
        now, _ = LedgerReadService.get_net_worth(self.user)
        self.assertEqual(card['net_worth'], now)
        if card['net_worth_moved'] == 0:
            self.assertEqual(change['direction'], 'flat')
        else:
            self.assertEqual(change['amount'], abs(card['net_worth_moved']).quantize(D('0.01')))
            self.assertEqual(change['direction'], 'up' if card['net_worth_moved'] > 0 else 'down')
        self.assertIsNotNone(change)


class OverBudgetTests(SimpleTestCase):
    def figure(self, spent):
        first = datetime.date(2026, 6, 1)
        return simple.safe_to_spend(None, first + timedelta(days=9), spent=D(spent), budget=D('1000'),
                                    cycle=(first, first + timedelta(days=29)))

    def test_the_home_page_rounds_like_the_budget_page(self):
        self.assertEqual(f"{self.figure('2368.88')['over_by']:,}", ind_comma(D('1368.88')))
        self.assertEqual(f"{self.figure('100.40')['left']:,}", ind_comma(D('899.60')))

    def test_safe_to_spend_is_still_rounded_down(self):
        self.assertEqual(self.figure('100.40')['safe_today'], D('42'))       # 899.60 over 21 days is 42.84


class BudgetLimitWordsTests(Scenario):
    def test_near_a_limit_is_not_called_reached(self):
        self.assertIn('Close to the limit · ₹500 left', text(self.client.get(reverse('budget')).content.decode()))

    def test_nothing_left_is(self):
        self.spend('Food', 500)
        page = text(self.client.get(reverse('budget')).content.decode())
        self.assertIn('Limit reached', page)
        self.assertNotIn('Close to the limit', page)


class PriciestDayTests(PageCase):
    def test_the_tile_leaves_out_loan_interest_like_the_heatmap(self):
        from expenses.analytics import spending
        self.expense(3000, when=datetime.date(LAST_YEAR, 3, 6), category='Rent')
        loan = Loan.objects.create(user=self.user, name='L', loan_type='HOME', initial_principal=D('50000'),
                                   duration_months=12, start_date=datetime.date(LAST_YEAR, 1, 1), is_active=True)
        LoanRepayment.objects.create(loan=loan, from_account=self.bank, date=datetime.date(LAST_YEAR, 3, 7),
                                     amount=D('9000'), principal_portion=D('1000'), interest_portion=D('8000'))
        tile = {t['key']: t for t in spending.tiles(self.page('spend', **LAST_YEAR_RANGE))}['peak']
        self.assertEqual((tile['label'], tile['value'], tile['delta']), ('Priciest day', '₹3,000', f'6 Mar {LAST_YEAR}'))


class InvestmentFiguresTests(InvestmentsBase):
    def setUp(self):
        super().setUp()
        funds = self.account('Mutual Funds', 'MUTUAL_FUND')
        self.fund = self.holding(funds, 'Big Fund', '100', '2000', nav='1400')

    def test_the_tiles_are_whole_amounts_on_both_sizes_and_the_unit_price_has_no_padding(self):
        page = self.page().content.decode()
        for attr in ('data-iv', 'data-ivm'):
            shown = {key: text(re.search(rf'{attr}="{key}">(.*?)</div>', page, re.S).group(1)) for key in ('value', 'invested', 'gain')}
            self.assertEqual(shown, {'value': '₹1,40,000', 'invested': '₹2,00,000', 'gain': '&minus;₹60,000'})
        self.assertIn('₹1,400<', page)
        self.assertNotIn('1400.0', text(page))

    def test_the_holdings_page_writes_a_loss_with_the_sign_first(self):
        page = text(self.client.get(reverse('holding-detail', args=[self.fund.pk])).content.decode())
        self.assertIn('&minus;₹60,000', page)
        self.assertIn('NAV ₹1,400', page)
        self.assertNotIn('₹-', page)


class LoanRowTests(TransactionsBase):
    def test_what_is_left_is_whole_on_both_sizes(self):
        loan = Loan.objects.create(user=self.user, name='Car', loan_type='CAR', initial_principal=D('461234'),
                                   duration_months=60, start_date=self.today, is_active=True)
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('9'), effective_date=self.today)
        page = text(self.client.get(reverse('loan-list')).content.decode())
        self.assertGreaterEqual(page.count('₹4,61,234'), 4)            # left and total, on a phone's row and a computer's card

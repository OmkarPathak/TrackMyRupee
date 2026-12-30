"""Selling a holding: proceeds become cash, the profit or loss is recorded in the ledger, net worth stays right."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from expenses import holdings_service as hs
from expenses.account_valuation import holdings_cash_summary
from expenses.ledger_read_service import LedgerReadService
from expenses.models import (
    Account,
    CapitalEvent,
    Holding,
    HoldingTransaction,
    Income,
    Transfer,
    UserProfile,
    Valuation,
)

D = Decimal


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='seller', password='password')
        UserProfile.objects.get_or_create(user=self.user, defaults={'currency': '₹'})
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)      # (these need more than two accounts)
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT',
                                           balance=D('100000'), currency='₹')
        self.funds = Account.objects.create(user=self.user, name='Funds', account_type='MUTUAL_FUND',
                                            balance=D('0'), currency='₹')
        # 10,000 moved into the fund account and spent on 10 units at 1,000; the NAV is now 1,200
        self.transfer = Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.funds,
                                                amount=D('10000'), date=self.today - timedelta(days=30))
        self.fund = hs.create_holding(self.funds, name='Alpha Fund', units='10', price='1000', scheme_code='111',
                                      transfer=self.transfer, date=self.today - timedelta(days=30))
        Valuation.objects.create(holding=self.fund, value=D('12000'), as_of_date=self.today, unit_nav=D('1200'))

    def net_worth(self):
        return D(str(LedgerReadService.get_net_worth(self.user)[0]))

    def sell(self, **kw):
        data = dict(date=self.today, units='4', amount='4800')
        data.update(kw)
        return hs.add_sale(self.fund, **data)

    def ledger(self):
        self.funds.refresh_from_db()
        return D(str(LedgerReadService.get_account_balances([self.funds])[self.funds.id]))


class SaleMathTests(Base):
    def test_starting_point(self):
        self.assertEqual(self.net_worth(), D('102000.00'))              # 90,000 bank + 12,000 fund

    def test_a_profit_becomes_investment_returns_income_and_cash(self):
        tx = self.sell()
        self.fund.refresh_from_db()
        self.assertEqual((self.fund.units, self.fund.avg_cost, self.fund.is_active), (D('6.000000'), D('1000.000000'), True))
        tx.refresh_from_db()
        income = tx.realized_income
        self.assertEqual((income.amount, income.source_type, income.account_id, income.date),
                         (D('800.00'), 'Investment Returns', self.funds.id, self.today))
        self.assertIsNone(tx.realized_loss)
        self.assertEqual(self.ledger(), D('10800.00'))                   # 10,000 in + the 800 profit
        self.assertEqual(self.net_worth(), D('102000.00'))               # selling at the market changes nothing

    def test_a_loss_becomes_a_capital_event_and_cash(self):
        tx = self.sell(amount='3200')                                    # 4 units sold at 800 against a cost of 1,000
        tx.refresh_from_db()
        self.assertEqual((tx.realized_loss.amount, tx.realized_loss.account_id), (D('800.00'), self.funds.id))
        self.assertIsNone(tx.realized_income)
        self.assertEqual(self.ledger(), D('9200.00'))
        self.assertEqual(self.net_worth(), D('100400.00'))               # 4 units worth 4,800 fetched 3,200

    def test_a_sale_at_average_cost_records_nothing(self):
        tx = self.sell(amount='4000')
        tx.refresh_from_db()
        self.assertEqual((tx.realized_income_id, tx.realized_loss_id), (None, None))
        self.assertFalse(Income.objects.filter(account=self.funds).exists())
        self.assertFalse(CapitalEvent.objects.filter(account=self.funds).exists())

    def test_selling_everything_closes_the_holding_and_keeps_the_cash(self):
        self.sell(units='10', amount='12000')
        self.fund.refresh_from_db()
        self.assertEqual((self.fund.units, self.fund.is_active), (D('0.000000'), False))
        self.assertEqual(self.ledger(), D('12000.00'))
        self.assertEqual(self.net_worth(), D('102000.00'))

    def test_two_sales_use_the_running_average_cost(self):
        self.sell(units='5', amount='6000')                              # profit 1,000
        self.sell(units='5', amount='5500')                              # profit 500
        self.assertEqual(sorted(Income.objects.filter(account=self.funds).values_list('amount', flat=True)),
                         [D('500.00'), D('1000.00')])

    def test_a_sale_after_another_purchase_uses_the_blended_average(self):
        hs.add_purchase(self.fund, units='10', price='1400', date=self.today - timedelta(days=10))     # avg 1,200
        tx = self.sell(units='5', amount='7000')
        tx.refresh_from_db()
        self.assertEqual(tx.realized_income.amount, D('1000.00'))        # 7,000 - 5 x 1,200

    def test_price_and_amount_may_be_given_instead_of_units(self):
        tx = hs.add_sale(self.fund, date=self.today, price='1200', amount='3600')
        self.assertEqual(tx.units, D('3.000000'))

    def test_more_than_held_is_refused(self):
        with self.assertRaises(hs.HoldingError):
            self.sell(units='11', amount='13000')
        self.assertEqual(self.fund.transactions.filter(kind='SELL').count(), 0)

    def test_selling_before_buying_is_refused(self):
        with self.assertRaises(hs.HoldingError):
            self.sell(date=self.today - timedelta(days=60))

    def test_a_sale_needs_two_of_three_and_no_future_date(self):
        for kw in ({'units': '1', 'amount': None}, {'units': None, 'amount': '5'}):
            with self.assertRaises(hs.HoldingError):
                hs.add_sale(self.fund, date=self.today, **kw)
        with self.assertRaises(hs.HoldingError):
            self.sell(date=self.today + timedelta(days=1))


class EditingSalesTests(Base):
    def test_a_purchase_a_sale_depends_on_cannot_go_or_shrink(self):
        extra = hs.add_purchase(self.fund, units='5', price='1000', date=self.today - timedelta(days=10))
        self.sell(units='14', amount='16800')
        with self.assertRaises(hs.HoldingError):
            hs.delete_purchase(extra)
        with self.assertRaises(hs.HoldingError):
            hs.update_purchase(extra, units='1', price='1000', date=extra.date)
        hs.update_purchase(extra, units='5', price='1100', date=extra.date)          # cost change is fine

    def test_editing_a_sale_updates_or_flips_what_is_recorded(self):
        tx = self.sell()
        income_id = tx.realized_income_id or HoldingTransaction.objects.get(pk=tx.pk).realized_income_id
        hs.update_purchase(tx, units='4', amount='4400', date=self.today)
        tx.refresh_from_db()
        self.assertEqual(tx.realized_income_id, income_id)                         # same row, new amount
        self.assertEqual(tx.realized_income.amount, D('400.00'))
        hs.update_purchase(tx, units='4', amount='3000', date=self.today)
        tx.refresh_from_db()
        self.assertIsNone(tx.realized_income)
        self.assertEqual(tx.realized_loss.amount, D('1000.00'))
        self.assertFalse(Income.objects.filter(account=self.funds).exists())
        self.assertEqual(self.ledger(), D('9000.00'))

    def test_a_sale_cannot_be_edited_into_selling_more_than_held(self):
        tx = self.sell()
        with self.assertRaises(hs.HoldingError):
            hs.update_purchase(tx, units='11', amount='13200', date=self.today)

    def test_editing_a_sale_with_only_an_amount_does_not_estimate_a_nav(self):
        tx = self.sell()
        with self.assertRaises(hs.HoldingError):
            hs.update_purchase(tx, amount='5000', date=self.today)

    def test_deleting_a_sale_takes_its_profit_out_of_the_ledger(self):
        tx = self.sell()
        hs.delete_purchase(tx)
        self.assertFalse(Income.objects.filter(account=self.funds).exists())
        self.fund.refresh_from_db()
        self.assertEqual(self.fund.units, D('10.000000'))
        self.assertEqual(self.ledger(), D('10000.00'))
        self.assertEqual(self.net_worth(), D('102000.00'))

    def test_changing_an_earlier_purchase_changes_a_later_sales_profit(self):
        opening = self.fund.transactions.order_by('id').first()
        tx = self.sell()                                                           # profit 800 on a cost of 1,000
        hs.update_purchase(opening, units='10', price='900', date=opening.date)    # cost now 900 a unit
        tx.refresh_from_db()
        self.assertEqual(tx.realized_income.amount, D('1200.00'))

    def test_deleting_the_holding_removes_its_sales_profits(self):
        self.sell()
        Holding.objects.filter(pk=self.fund.pk).delete()
        self.assertFalse(Income.objects.filter(account=self.funds).exists())

    def test_running_the_recompute_twice_does_not_duplicate_anything(self):
        self.sell()
        hs.recompute(self.fund.pk)
        hs.recompute(self.fund.pk)
        self.assertEqual(Income.objects.filter(account=self.funds).count(), 1)


class SellViewTests(Base):
    def post(self, **kw):
        data = {'date': self.today.isoformat(), 'units': '4', 'amount': '4800'}
        data.update(kw)
        return self.client.post(reverse('holding-sell', args=[self.fund.pk]), data)

    def messages(self, response):
        return [str(m) for m in response.wsgi_request._messages]

    def test_selling_through_the_page(self):
        response = self.post()
        self.assertRedirects(response, reverse('holding-detail', args=[self.fund.pk]), fetch_redirect_response=False)
        self.assertTrue(any('profit of ₹800 ' in m and '₹4,800 is now cash in Funds' in m for m in self.messages(response)),
                        self.messages(response))

    def test_a_loss_message(self):
        response = self.post(amount='3200')
        self.assertTrue(any('loss of ₹800 ' in m for m in self.messages(response)))

    def test_selling_everything_goes_back_to_the_list(self):
        response = self.post(units='10', amount='12000')
        self.assertRedirects(response, reverse('holding-list'), fetch_redirect_response=False)

    def test_bad_input_changes_nothing(self):
        for kw in ({'units': '99', 'amount': '5'}, {'units': '', 'amount': ''}, {'units': 'x', 'amount': '5'},
                   {'date': (self.today + timedelta(days=2)).isoformat()}):
            self.post(**kw)
        self.assertEqual(self.fund.transactions.filter(kind='SELL').count(), 0)

    def test_post_only_and_owner_only(self):
        self.assertEqual(self.client.get(reverse('holding-sell', args=[self.fund.pk])).status_code, 405)
        other = User.objects.create_user(username='nosy', password='password')
        self.client.force_login(other)
        self.assertEqual(self.post().status_code, 404)
        self.assertFalse(HoldingTransaction.objects.filter(kind='SELL').exists())

    def test_the_holding_page_shows_sales_and_the_realised_figure(self):
        self.post()
        response = self.client.get(reverse('holding-detail', args=[self.fund.pk]))
        self.assertContains(response, 'Sold')
        self.assertContains(response, 'Profit')
        self.assertContains(response, 'Realised from sales')
        self.assertEqual(response.context['realized'], D('800.00'))
        self.assertContains(response, 'id="sellModal"')

    def test_editing_a_sale_through_the_page(self):
        tx = self.sell()
        self.client.post(reverse('holding-purchase-edit', args=[tx.pk]), {
            'date': self.today.isoformat(), 'units': '4', 'amount': '4400', 'price': ''})
        tx.refresh_from_db()
        self.assertEqual(tx.amount, D('4400.00'))
        self.assertEqual(tx.realized_income.amount, D('400.00'))

    def test_holding_page_query_count_is_flat_with_many_sales(self):
        self.sell(units='1', amount='1200')
        self.client.get(reverse('holding-detail', args=[self.fund.pk]))
        with CaptureQueriesContext(connection) as few:
            self.client.get(reverse('holding-detail', args=[self.fund.pk]))
        for i in range(5):
            self.sell(units='1', amount=str(1100 + i))
        self.client.get(reverse('holding-detail', args=[self.fund.pk]))
        with CaptureQueriesContext(connection) as many:
            self.client.get(reverse('holding-detail', args=[self.fund.pk]))
        self.assertEqual(len(many), len(few))


class CashSummaryTests(Base):
    def test_the_fund_page_values_a_fund_with_no_valuation_at_its_cached_nav(self):
        from expenses.models import FundNAVCache
        Valuation.objects.filter(holding=self.fund).delete()
        FundNAVCache.objects.update_or_create(scheme_code='111', defaults={'latest_nav': D('1500')})
        response = self.client.get(reverse('holding-detail', args=[self.fund.pk]))
        self.assertEqual(response.context['value'], D('15000.00'))          # 10 units at the cached 1,500, as net worth sees it
        self.assertEqual(response.context['gain'], D('5000.00'))

    def test_uninvested_cash_after_a_sale(self):
        self.sell()
        self.funds.refresh_from_db()
        info = holdings_cash_summary([self.funds])[self.funds.id]
        self.assertEqual((info['ledger'], info['cost'], info['uninvested'], info['shortfall']),
                         (D('10800.00'), D('6000.00'), D('4800.00'), D('0.00')))

    def test_money_waiting_in_the_account(self):
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.funds, amount=D('2500'), date=self.today)
        self.funds.refresh_from_db()
        info = holdings_cash_summary([self.funds])[self.funds.id]
        self.assertEqual((info['uninvested'], info['shortfall']), (D('2500.00'), D('0.00')))

    def test_a_missing_transfer_shows_as_a_shortfall(self):
        Holding.objects.create(account=self.funds, instrument_name='Unfunded', units=D('10'), avg_cost=D('100'), currency='₹')
        self.funds.refresh_from_db()
        info = holdings_cash_summary([self.funds])[self.funds.id]
        self.assertEqual((info['uninvested'], info['shortfall']), (D('0.00'), D('1000.00')))

    def test_a_paisa_of_rounding_is_not_a_shortfall(self):
        # cost is units x a six-place average, so it can sit a paisa above the ledger without any transfer missing
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.funds, amount=D('1000'), date=self.today)
        Holding.objects.create(account=self.funds, instrument_name='Rounded', units=D('3'), avg_cost=D('333.336667'), currency='₹')
        self.funds.refresh_from_db()
        info = holdings_cash_summary([self.funds])[self.funds.id]
        self.assertEqual(info['shortfall'], D('0.00'))
        Holding.objects.create(account=self.funds, instrument_name='Unfunded', units=D('1'), avg_cost=D('1'), currency='₹')
        info = holdings_cash_summary([self.funds])[self.funds.id]
        self.assertEqual(info['shortfall'], D('1.01'))      # a whole rupee missing is still reported

    def test_several_accounts_cost_no_more_queries_than_one(self):
        for i in range(4):
            other = Account.objects.create(user=self.user, name=f'MF{i}', account_type='MUTUAL_FUND', balance=D('0'))
            Holding.objects.create(account=other, instrument_name=f'H{i}', units=D('1'), avg_cost=D('10'), currency='₹')
        accounts = list(Account.objects.filter(account_type='MUTUAL_FUND'))
        holdings_cash_summary(accounts[:1])
        with CaptureQueriesContext(connection) as one:
            holdings_cash_summary(accounts[:1])
        with CaptureQueriesContext(connection) as many:
            holdings_cash_summary(accounts)
        self.assertEqual(len(many), len(one))

    def test_holdings_page_lists_cash_and_the_total(self):
        self.sell()
        response = self.client.get(reverse('holding-list'))
        self.assertEqual(response.context['total_cash'], D('4800.00'))
        self.assertEqual(response.context['total_with_cash'], sum(b['total'] for b in response.context['overview']['holding_blocks']))
        self.assertGreaterEqual(response.context['total_with_cash'], D('4800.00'))
        self.assertContains(response, 'id="uninvestedCash"')
        self.assertContains(response, 'Funds')

    def test_holdings_page_warns_about_a_missing_transfer(self):
        Holding.objects.create(account=self.funds, instrument_name='Unfunded', units=D('10'), avg_cost=D('100'), currency='₹')
        response = self.client.get(reverse('holding-list'))
        self.assertContains(response, 'may be missing')
        self.assertEqual(response.context['total_cash'], D('0.00'))

    def test_no_cash_block_when_there_is_nothing_to_show(self):
        self.assertNotContains(self.client.get(reverse('holding-list')), 'id="uninvestedCash"')

    def test_the_account_page_shows_invested_and_uninvested(self):
        self.sell()
        response = self.client.get(reverse('account-detail', args=[self.funds.uuid]))
        self.assertContains(response, 'Invested in holdings:')
        self.assertContains(response, 'Uninvested cash:')
        self.assertEqual(response.context['cash_summary']['uninvested'], D('4800.00'))

    def test_the_account_page_warns_about_a_shortfall(self):
        Holding.objects.create(account=self.funds, instrument_name='Unfunded', units=D('10'), avg_cost=D('100'), currency='₹')
        self.assertContains(self.client.get(reverse('account-detail', args=[self.funds.uuid])), 'may be missing')

    def test_other_accounts_have_no_cash_summary(self):
        response = self.client.get(reverse('account-detail', args=[self.bank.uuid]))
        self.assertIsNone(response.context['cash_summary'])


class HistoryPaginationTests(Base):
    def test_history_is_cards_paginated_with_totals_from_the_whole_history(self):
        for i in range(20):
            hs.add_purchase(self.fund, units='1', price='1000', date=self.today - timedelta(days=i + 1), note=f'n{i}')
        self.sell(units='2', amount='2600')
        url = reverse('holding-detail', args=[self.fund.pk])
        first = self.client.get(url)
        self.assertEqual(len(first.context['transactions']), 15)
        self.assertEqual((first.context['tx_total'], first.context['is_paginated']), (22, True))
        self.assertContains(first, 'card expense-card', count=15)
        self.assertContains(first, '?page=2')
        self.assertEqual(first.context['realized'], D('600.00'))        # the sale is on page 1 but counted regardless
        second = self.client.get(url + '?page=2')
        self.assertEqual(len(second.context['transactions']), 7)
        self.assertEqual(second.context['realized'], D('600.00'))
        self.assertTrue(second.context['has_sales'])

    def test_a_bad_page_number_falls_back_to_a_real_page(self):
        url = reverse('holding-detail', args=[self.fund.pk])
        for page in ('abc', '99', '-1'):
            self.assertEqual(self.client.get(url, {'page': page}).status_code, 200)

    def test_one_page_has_no_pager(self):
        self.assertFalse(self.client.get(reverse('holding-detail', args=[self.fund.pk])).context['is_paginated'])

    def test_the_icon_tile_is_styled_on_this_page(self):
        self.assertContains(self.client.get(reverse('holding-detail', args=[self.fund.pk])),
                            'justify-content: center')

    def test_pending_banner_counts_all_pages(self):
        for i in range(17):
            HoldingTransaction.objects.create(holding=self.fund, kind='BUY', date=self.today - timedelta(days=i + 1),
                                              units=None, price=None, amount=D('100'), status='PENDING')
        response = self.client.get(reverse('holding-detail', args=[self.fund.pk]) + '?page=2')
        self.assertEqual((response.context['pending_count'], response.context['pending_amount']), (17, D('1700.00')))

    def test_page_queries_do_not_grow_with_history(self):
        url = reverse('holding-detail', args=[self.fund.pk])
        self.client.get(url)
        with CaptureQueriesContext(connection) as few:
            self.client.get(url)
        for i in range(30):
            hs.add_purchase(self.fund, units='1', price='1000', date=self.today - timedelta(days=i + 1))
        self.client.get(url)
        with CaptureQueriesContext(connection) as many:
            self.client.get(url)
        self.assertEqual(len(many), len(few))


class SaleOnAllTransactionsTests(Base):
    def rows(self, **params):
        response = self.client.get(reverse('all-transactions'), {'time_period': 'all', **params})
        self.assertEqual(response.status_code, 200)
        return [t for t in response.context['transactions'] if t['type'] == 'INVESTMENT_SALE']

    def test_a_sale_is_listed_with_the_fund_and_the_cash_it_brought(self):
        self.sell()
        (row,) = self.rows()
        self.assertEqual((row['tx_description'], row['acc'], row['unified_amount']), ('Sold Alpha Fund', 'Funds', D('4800.00')))
        self.assertEqual(row['loan_pk'], str(self.fund.pk))                  # where "View investment" goes

    def test_it_is_not_counted_as_income_or_spending(self):
        before = self.client.get(reverse('all-transactions'), {'time_period': 'all'}).context
        self.sell(amount='1000')                                              # at a loss: no income either
        after = self.client.get(reverse('all-transactions'), {'time_period': 'all'}).context
        self.assertEqual((after['income_amount'], after['expense_amount']), (before['income_amount'], before['expense_amount']))

    def test_it_can_be_asked_for_and_filtered_by_account_and_search(self):
        self.sell()
        self.assertEqual(len(self.rows(type='INVESTMENT_SALE')), 1)
        self.assertEqual(len(self.rows(type='EXPENSE')), 0)
        self.assertEqual(len(self.rows(account=str(self.funds.id))), 1)
        self.assertEqual(len(self.rows(account=str(self.bank.id))), 0)
        self.assertEqual(len(self.rows(search='alpha')), 1)
        self.assertEqual(len(self.rows(search='zzz')), 0)

    def test_an_opening_position_made_in_another_language_is_still_left_out(self):
        from django.utils import translation
        legacy = Holding.objects.create(account=self.funds, instrument_name='Legacy', units=D('5'), avg_cost=D('100'), currency='₹')
        with translation.override('hi'):
            hs.ensure_opening(legacy)                         # the note is saved in Hindi
        self.assertNotEqual(legacy.transactions.get().note, 'Opening position')
        response = self.client.get(reverse('all-transactions'), {'time_period': 'all'})
        self.assertEqual([t for t in response.context['transactions'] if t['type'] == 'INVESTMENT_BUY'], [])

    def test_a_sale_in_another_currency_is_shown_in_the_users_currency(self):
        usd = Account.objects.create(user=self.user, name='US funds', account_type='MUTUAL_FUND', balance=D('0'), currency='$')
        us_fund = Holding.objects.create(account=usd, instrument_name='US Fund', units=D('10'), avg_cost=D('100'), currency='$')
        hs.ensure_opening(us_fund)
        hs.add_sale(us_fund, date=self.today, units='2', amount='300')
        with patch('expenses.views.all_transactions.get_exchange_rate', return_value=D('80')):
            response = self.client.get(reverse('all-transactions'), {'time_period': 'all'})
        (row,) = [t for t in response.context['transactions'] if t['type'] == 'INVESTMENT_SALE']
        self.assertEqual(row['unified_amount'], D('24000.00'))               # $300 at 80 to the rupee

    def test_a_purchase_is_not_listed_as_a_sale(self):
        self.assertEqual(self.rows(), [])

    def test_a_fully_sold_fund_still_shows_its_sale_and_its_page_opens(self):
        self.sell(units='10', amount='12000')
        self.fund.refresh_from_db()
        self.assertFalse(self.fund.is_active)
        (row,) = self.rows()
        self.assertEqual(row['loan_pk'], str(self.fund.pk))
        html = self.client.get(reverse('all-transactions'), {'time_period': 'all'}).content.decode()
        self.assertIn(f'/holdings/{self.fund.pk}/', html)
        self.assertEqual(self.client.get(reverse('holding-detail', args=[self.fund.pk])).status_code, 200)


class SoldOutHoldingTests(Base):
    def setUp(self):
        super().setUp()
        self.sell(units='10', amount='12000')                                 # everything, at a profit of 2,000

    def test_it_leaves_the_portfolio_but_is_listed_under_sold_investments(self):
        response = self.client.get(reverse('holding-list'))
        self.assertEqual(list(response.context['holdings']), [])
        (row,) = response.context['sold_holdings']
        self.assertEqual((row['holding'], row['received'], row['realized']), (self.fund, D('12000.00'), D('2000.00')))
        self.assertContains(response, 'iv-pane-sold')
        self.assertContains(response, reverse('holding-detail', args=[self.fund.pk]))

    def test_an_active_fund_is_not_listed_as_sold(self):
        other = Account.objects.create(user=self.user, name='More funds', account_type='MUTUAL_FUND', balance=D('0'), currency='₹')
        hs.create_holding(other, name='Beta Fund', units='1', price='100', scheme_code='222', date=self.today)
        self.assertEqual([r['holding'] for r in self.client.get(reverse('holding-list')).context['sold_holdings']], [self.fund])

    def test_its_page_shows_the_history_read_only(self):
        response = self.client.get(reverse('holding-detail', args=[self.fund.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Realised gain / loss')
        self.assertContains(response, 'Every unit has been sold')
        self.assertNotContains(response, 'Buy more</span>')                 # no way to buy or sell a fund that is gone
        self.assertContains(response, 'Purchase actions')                   # but a sale can still be corrected or deleted

    def test_it_cannot_be_changed_through_the_action_urls(self):
        self.assertEqual(self.client.post(reverse('holding-sell', args=[self.fund.pk]), {'units': '1', 'amount': '1'}).status_code, 404)
        self.assertEqual(self.client.post(reverse('holding-buy', args=[self.fund.pk]), {'units': '1', 'amount': '1'}).status_code, 404)

    def test_someone_elses_sold_fund_is_not_visible(self):
        other = User.objects.create_user(username='nosy', password='password')
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse('holding-detail', args=[self.fund.pk])).status_code, 404)


class PurchaseOnAllTransactionsTests(Base):
    def buys(self, **params):
        response = self.client.get(reverse('all-transactions'), {'time_period': 'all', **params})
        self.assertEqual(response.status_code, 200)
        return [t for t in response.context['transactions'] if t['type'] == 'INVESTMENT_BUY']

    def test_a_purchase_paid_by_a_transfer_is_not_listed_twice(self):
        self.assertEqual(self.buys(), [])                                    # the setup purchase is the transfer's row

    def test_asking_for_investments_bought_also_finds_the_purchase_a_transfer_paid_for(self):
        response = self.client.get(reverse('all-transactions'), {'time_period': 'all', 'type': 'INVESTMENT_BUY'})
        kinds = [(t['type'], t['transfer_kind']) for t in response.context['transactions']]
        self.assertEqual(kinds, [('TRANSFER', 'INVESTMENT')])                 # once: not as the transfer and again as the buy
        both = self.client.get(reverse('all-transactions'), {'time_period': 'all', 'type': ['INVESTMENT_BUY', 'INVESTMENT']})
        self.assertEqual(len(both.context['transactions']), 1)

    def test_a_purchase_noted_without_a_transfer_is_listed(self):
        hs.add_purchase(self.fund, date=self.today, units='2', price='1100')
        (row,) = self.buys()
        self.assertEqual((row['tx_description'], row['acc'], row['unified_amount']), ('Bought Alpha Fund', 'Funds', D('2200.00')))
        self.assertEqual(len(self.buys(type='INVESTMENT_BUY')), 1)
        self.assertEqual(self.buys(type='INVESTMENT_SALE'), [])

    def test_an_opening_position_is_not_a_purchase_of_that_day(self):
        holding = Holding.objects.create(account=self.funds, instrument_name='Old Fund', instrument_type='MUTUAL_FUND',
                                         units=D('5'), avg_cost=D('100'), currency='₹')
        hs.ensure_opening(holding)
        self.assertTrue(holding.transactions.exists())
        self.assertEqual(self.buys(), [])


class ViewAllSalesLinkTests(Base):
    def test_the_investments_page_links_to_the_filtered_list_once_something_was_sold(self):
        link = f"{reverse('all-transactions')}?type=INVESTMENT_SALE&amp;time_period=all"
        self.assertNotContains(self.client.get(reverse('holding-list')), 'investments-sales-link')
        self.sell()
        response = self.client.get(reverse('holding-list'))
        self.assertContains(response, 'investments-sales-link')
        self.assertContains(response, link)
        listed = self.client.get(reverse('all-transactions'), {'type': 'INVESTMENT_SALE', 'time_period': 'all'})
        self.assertEqual([t['type'] for t in listed.context['transactions']], ['INVESTMENT_SALE'])

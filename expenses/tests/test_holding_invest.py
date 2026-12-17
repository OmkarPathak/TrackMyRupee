"""The Invest dialog: money into a fund in one step, with the transfer recorded for you."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.urls import reverse

from expenses import holdings_service as hs
from expenses.models import Account, Holding, HoldingTransaction, Transfer
from expenses.tests.test_holding_sales import Base

D = Decimal


class InvestBase(Base):
    def setUp(self):
        super().setUp()
        self.day = self.today - timedelta(days=3)
        for target in ('expenses.nav_provider.nav_on_or_after',):
            patcher = patch(target, side_effect=lambda code, day, fetch=True: (day, D('125.00')))
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch('expenses.nav_provider.nav_before', side_effect=lambda code, day, fetch=True, skip=None: (day, D('125.00')))
        patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, **kw):
        data = {'holding': self.fund.pk, 'amount': '10000', 'date': self.day.isoformat(), 'source': f'account:{self.bank.pk}'}
        data.update(kw)
        return self.client.post(reverse('holding-invest'), data, follow=True)


class InvestTests(InvestBase):
    def test_paying_from_a_bank_account_records_the_transfer_and_the_purchase(self):
        before = Transfer.objects.count()
        response = self.post()
        self.assertEqual(response.redirect_chain[-1][0], reverse('holding-detail', args=[self.fund.pk]))
        self.assertEqual(Transfer.objects.count(), before + 1)
        transfer = Transfer.objects.order_by('-id').first()
        self.assertEqual((transfer.from_account, transfer.to_account, transfer.amount, transfer.date),
                         (self.bank, self.funds, D('10000.00'), self.day))
        buy = HoldingTransaction.objects.get(holding=self.fund, transfer=transfer)
        self.assertEqual((buy.kind, buy.amount, buy.status, buy.price), ('BUY', D('10000.00'), 'ESTIMATED', D('125.000000')))
        self.assertEqual(buy.units, D('79.996'))                        # (10,000 - 0.50 stamp duty) / 125
        self.assertContains(response, 'Invested')
        self.assertEqual(hs.unallocated_amount(transfer), D('0.00'))

    def test_the_bank_balance_goes_down_and_the_fund_account_ledger_is_in_step(self):
        self.bank.refresh_from_db()
        bank_before = self.bank.balance
        self.post()
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, bank_before - D('10000'))
        self.assertEqual(self.ledger(), D('20000.00'))                   # 10,000 moved in earlier and 10,000 now, all of it spent on units
        from expenses.account_valuation import holdings_cash_summary
        self.assertEqual(holdings_cash_summary([self.funds])[self.funds.id]['uninvested'], D('0.00'))

    def test_cash_already_in_the_account_buys_without_a_transfer(self):
        self.sell(units='5', amount='6000')                              # 6,000 is now waiting as cash
        before = Transfer.objects.count()
        response = self.post(source='cash', amount='4000')
        self.assertEqual(Transfer.objects.count(), before)
        self.assertEqual(HoldingTransaction.objects.filter(holding=self.fund, kind='BUY', transfer__isnull=True).count(), 1)
        self.assertEqual(response.status_code, 200)

    def test_more_than_the_waiting_cash_is_refused(self):
        self.sell(units='5', amount='6000')
        count = HoldingTransaction.objects.count()
        response = self.post(source='cash', amount='9000')
        self.assertContains(response, 'is waiting as cash')
        self.assertEqual(HoldingTransaction.objects.count(), count)

    def test_without_a_published_nav_the_purchase_waits(self):
        with patch('expenses.nav_provider.nav_on_or_after', return_value=None):
            response = self.post(date=self.today.isoformat())
        buy = HoldingTransaction.objects.filter(holding=self.fund, kind='BUY').order_by('-id').first()
        self.assertEqual((buy.status, buy.units), ('PENDING', None))
        self.assertContains(response, 'as soon as the NAV is published')

    def test_a_future_date_nothing_is_saved(self):
        count = (Transfer.objects.count(), HoldingTransaction.objects.count())
        self.post(date=(self.today + timedelta(days=2)).isoformat())
        self.assertEqual((Transfer.objects.count(), HoldingTransaction.objects.count()), count)

    def test_paying_accounts_are_checked(self):
        other = User.objects.create_user(username='other', password='password')
        theirs = Account.objects.create(user=other, name='Theirs', account_type='SAVINGS_ACCOUNT', balance=D('5000'), currency='₹')
        usd = Account.objects.create(user=self.user, name='Dollars', account_type='SAVINGS_ACCOUNT', balance=D('5000'), currency='$')
        count = Transfer.objects.count()
        self.assertEqual(self.post(source=f'account:{theirs.pk}').status_code, 404)
        self.assertContains(self.post(source=f'account:{usd.pk}'), 'currency')
        self.assertContains(self.post(source=f'account:{self.funds.pk}'), 'cash or bank account')
        self.assertContains(self.post(source=''), 'where the money comes from')
        self.assertEqual(Transfer.objects.count(), count)

    def test_someone_elses_fund_is_not_found(self):
        self.client.force_login(User.objects.create_user(username='nosy', password='password'))
        self.assertEqual(self.post().status_code, 404)

    def test_a_failed_purchase_leaves_no_transfer_behind(self):
        count = Transfer.objects.count()
        with patch.object(hs, 'add_purchase', side_effect=hs.HoldingError('nope')):
            self.post()
        self.assertEqual(Transfer.objects.count(), count)


class PreviewTests(InvestBase):
    def get(self, **kw):
        params = {'holding': self.fund.pk, 'amount': '10000', 'date': self.day.isoformat()}
        params.update(kw)
        return self.client.get(reverse('holding-invest-preview'), params).json()

    def test_it_shows_the_units_the_nav_and_the_duty(self):
        data = self.get()
        self.assertTrue(data['ok'])
        self.assertEqual((data['units'], data['nav'], data['duty']), ('79.996', '₹125', '₹0.50'))

    def test_it_saves_nothing(self):
        count = (Transfer.objects.count(), HoldingTransaction.objects.count())
        self.get()
        self.assertEqual((Transfer.objects.count(), HoldingTransaction.objects.count()), count)

    def test_an_empty_or_bad_amount_is_quietly_not_ok(self):
        self.assertFalse(self.get(amount='')['ok'])
        self.assertFalse(self.get(amount='abc')['ok'])

    def test_a_pending_nav_is_said_so(self):
        with patch('expenses.nav_provider.nav_on_or_after', return_value=None):
            self.assertTrue(self.get(date=self.today.isoformat())['pending'])


class PageTests(InvestBase):
    def test_the_page_offers_invest_with_the_funds_and_where_the_money_can_come_from(self):
        response = self.client.get(reverse('holding-list'))
        self.assertContains(response, 'id="investModal"')
        self.assertContains(response, 'id="investOpen"')
        funds = response.context['invest_funds']
        self.assertEqual([f['name'] for f in funds], ['Alpha Fund'])
        labels = [s['label'] for s in response.context['invest_sources'][str(self.funds.pk)]]
        self.assertIn('Bank', labels)

    def test_no_button_when_there_is_no_fund_with_a_nav(self):
        Holding.objects.update(scheme_code='')
        self.assertNotContains(self.client.get(reverse('holding-list')), 'id="investOpen"')

    def test_a_sold_out_fund_is_not_offered(self):
        self.sell(units='10', amount='12000')
        self.assertNotContains(self.client.get(reverse('holding-list')), 'id="investOpen"')

    def test_the_buy_more_form_can_be_reached_from_the_dialog_link(self):
        self.assertContains(self.client.get(reverse('holding-detail', args=[self.fund.pk])), "'#buy'")


class GroupingTests(InvestBase):
    """Amounts in messages follow the currency: lakhs for rupees, thousands for the rest."""

    def test_a_big_purchase_message_is_grouped_the_indian_way(self):
        self.bank.balance = D('9000000')
        self.bank.save()
        response = self.post(amount='1234567')
        self.assertContains(response, '₹12,34,567')

    def test_the_preview_groups_the_duty_and_the_nav_the_same_way(self):
        data = self.client.get(reverse('holding-invest-preview'),
                               {'holding': self.fund.pk, 'amount': '5000000', 'date': self.day.isoformat()}).json()
        self.assertEqual(data['duty'], '₹250')

    def test_other_currencies_use_thousands(self):
        from expenses.holdings_service import money
        self.assertEqual(money(D('1234567.5'), '₹'), '₹12,34,567.50')
        self.assertEqual(money(D('1234567.5'), '$'), '$1,234,567.50')

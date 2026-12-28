"""The Sell dialog: price filled in, and one box that moves the money back to a bank account."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.urls import reverse

from expenses import holdings_service as hs
from expenses.models import Account, CapitalEvent, Income, Transfer
from expenses.tests.test_holding_sales import Base

D = Decimal


class SellDialogTests(Base):
    def post(self, **kw):
        data = {'date': self.today.isoformat(), 'units': '4', 'price': '1200', 'amount': '', 'move_to': self.bank.pk}
        data.update(kw)
        return self.client.post(reverse('holding-sell', args=[self.fund.pk]), data, follow=True)

    def test_moving_the_money_records_a_transfer_back_to_the_bank(self):
        before = Transfer.objects.count()
        response = self.post()
        self.assertEqual(Transfer.objects.count(), before + 1)
        t = Transfer.objects.order_by('-id').first()
        self.assertEqual((t.from_account, t.to_account, t.amount, t.date), (self.funds, self.bank, D('4800.00'), self.today))
        self.assertContains(response, 'moved to Bank')
        self.assertEqual(Income.objects.get().amount, D('800.00'))       # the profit is still recorded

    def test_the_cash_leaves_the_fund_account_and_arrives_in_the_bank(self):
        self.bank.refresh_from_db()
        bank_before = self.bank.balance
        self.post()
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, bank_before + D('4800'))
        from expenses.account_valuation import holdings_cash_summary
        self.assertEqual(holdings_cash_summary([self.funds])[self.funds.id]['uninvested'], D('0.00'))

    def test_without_it_the_money_stays_as_cash_in_the_fund_account(self):
        before = Transfer.objects.count()
        response = self.post(move_to='')
        self.assertEqual(Transfer.objects.count(), before)
        self.assertContains(response, 'is now cash in Funds')

    def test_giving_the_amount_and_price_works_out_the_units(self):
        self.post(units='', amount='6000', price='1200')
        self.assertEqual(self.fund.transactions.get(kind='SELL').units, D('5.000000'))

    def test_a_loss_is_recorded_too(self):
        self.post(units='4', price='800')
        self.assertEqual(CapitalEvent.objects.get().amount, D('800.00'))

    def test_selling_everything_and_moving_the_money_goes_to_the_list(self):
        response = self.post(units='10', price='1200')
        self.assertEqual(response.redirect_chain[-1][0], reverse('holding-list'))
        self.assertEqual(Transfer.objects.order_by('-id').first().amount, D('12000.00'))

    def test_the_destination_is_checked_and_nothing_is_sold_when_it_is_wrong(self):
        other = User.objects.create_user(username='other', password='password')
        theirs = Account.objects.create(user=other, name='Theirs', account_type='SAVINGS_ACCOUNT', balance=D('1'), currency='₹')
        usd = Account.objects.create(user=self.user, name='Dollars', account_type='SAVINGS_ACCOUNT', balance=D('5'), currency='$')
        self.assertEqual(self.post(move_to=theirs.pk).status_code, 404)
        self.assertContains(self.post(move_to=usd.pk), 'currency')
        self.assertContains(self.post(move_to=self.funds.pk), 'cash or bank account')
        self.assertContains(self.post(move_to='abc'), 'Choose where to move the money')
        self.assertEqual(self.fund.transactions.filter(kind='SELL').count(), 0)

    def test_a_failed_transfer_undoes_the_sale(self):
        from unittest.mock import patch
        with patch('expenses.models.Transfer.objects.create', side_effect=__import__('django.core.exceptions', fromlist=['x']).ValidationError('no')):
            self.post()
        self.assertEqual(self.fund.transactions.filter(kind='SELL').count(), 0)

    def test_selling_more_than_held_is_refused_as_before(self):
        self.assertContains(self.post(units='11'), 'more units than you hold')


class DialogPageTests(Base):
    def test_the_dialog_has_the_latest_nav_and_the_account_that_paid(self):
        response = self.client.get(reverse('holding-detail', args=[self.fund.pk]))
        self.assertContains(response, 'id="sellModal"')
        self.assertContains(response, 'value="1200')
        self.assertEqual(response.context['sell_default'], self.bank.pk)       # the transfer that bought it came from the bank
        self.assertEqual([a['name'] for a in response.context['sell_destinations']], ['Bank'])
        self.assertContains(response, 'id="sellPrice"')

    def test_a_sold_out_fund_has_no_dialog(self):
        hs.add_sale(self.fund, date=self.today, units='10', amount='12000')
        self.assertNotContains(self.client.get(reverse('holding-detail', args=[self.fund.pk])), 'id="sellModal"')

    def test_with_no_bank_account_there_is_no_move_box(self):
        Account.objects.filter(pk=self.bank.pk).update(is_active=False)
        response = self.client.get(reverse('holding-detail', args=[self.fund.pk]))
        self.assertNotContains(response, 'id="sellMove"')
        self.assertContains(response, 'id="sellModal"')

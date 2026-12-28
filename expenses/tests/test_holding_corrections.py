"""Correcting mistakes: a sale of a sold-out fund can be edited or deleted, and a transfer's purchases follow its date."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from expenses import holdings_service as hs
from expenses.models import CapitalEvent, Holding, HoldingTransaction, Income
from expenses.tests.test_holding_sales import Base

D = Decimal


class SoldOutSaleTests(Base):
    def setUp(self):
        super().setUp()
        self.sale = self.sell(units='10', amount='9000')               # everything, at a loss of 1,000
        self.fund.refresh_from_db()

    def test_deleting_the_sale_brings_the_fund_back(self):
        self.assertFalse(self.fund.is_active)
        self.assertEqual(CapitalEvent.objects.count(), 1)
        response = self.client.post(reverse('holding-purchase-delete', args=[self.sale.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        self.fund.refresh_from_db()
        self.assertEqual((self.fund.is_active, self.fund.units), (True, D('10.000000')))
        self.assertEqual(CapitalEvent.objects.count(), 0)               # the loss recorded on selling goes with it
        self.assertContains(response, 'back in your Investments')

    def test_editing_the_sale_to_fewer_units_brings_the_fund_back(self):
        response = self.client.post(reverse('holding-purchase-edit', args=[self.sale.pk]),
                                    {'date': self.today.isoformat(), 'units': '6', 'amount': '5400'}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.fund.refresh_from_db()
        self.assertEqual((self.fund.is_active, self.fund.units), (True, D('4.000000')))

    def test_editing_the_sale_keeping_every_unit_sold_stays_sold_out(self):
        self.client.post(reverse('holding-purchase-edit', args=[self.sale.pk]),
                         {'date': self.today.isoformat(), 'units': '10', 'amount': '13000'})
        self.fund.refresh_from_db()
        self.assertFalse(self.fund.is_active)
        self.assertEqual(Income.objects.get().amount, D('3000.00'))     # now a profit

    def test_the_page_offers_edit_and_delete_on_each_entry(self):
        response = self.client.get(reverse('holding-detail', args=[self.fund.pk]))
        self.assertContains(response, reverse('holding-purchase-delete', args=[self.sale.pk]))
        self.assertContains(response, 'Delete this sale? The units go back into your Investments')

    def test_a_removed_fund_stays_gone(self):
        other = hs.create_holding(self.funds, name='Gamma', units='5', price='10', scheme_code='333', date=self.today)
        buy = other.transactions.first()
        self.client.post(reverse('holding-delete', args=[other.pk]))
        self.assertEqual(self.client.post(reverse('holding-purchase-delete', args=[buy.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('holding-purchase-edit', args=[buy.pk]), {'units': '1', 'price': '1'}).status_code, 404)

    def test_the_last_entry_cannot_be_deleted(self):
        buy = self.fund.transactions.get(kind='BUY')
        response = self.client.post(reverse('holding-purchase-delete', args=[buy.pk]), follow=True)
        self.assertEqual(HoldingTransaction.objects.filter(holding=self.fund).count(), 2)   # a sale depends on it
        self.assertFalse(Holding.objects.get(pk=self.fund.pk).is_active)


class TransferDateTests(Base):
    def setUp(self):
        super().setUp()
        # a Wednesday, so the AMFI business-day rule leaves the date alone whatever day the clock is pinned to
        self.new = self.today - timedelta(days=20)
        self.new -= timedelta(days=(self.new.weekday() - 2) % 7)
        self.old = self.today - timedelta(days=30)
        patcher = patch('expenses.nav_provider.nav_on_or_after',
                        side_effect=lambda code, target, fetch=True: (target, D('100') + D((target - self.old).days)))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch('expenses.nav_provider.NAVFetchService.fetch_scheme', return_value=(None, True))
        patcher.start()
        self.addCleanup(patcher.stop)

    def edit(self, **extra):
        data = {'date': self.new.isoformat(), 'amount': '10000', 'from_account': self.bank.pk,
                'to_account': self.funds.pk, 'description': 'Lump'}
        data.update(extra)
        return self.client.post(reverse('transfer-edit', args=[self.transfer.uuid]), data)

    def estimated(self):
        tx = self.fund.transactions.get()
        tx.status, tx.units, tx.price = 'ESTIMATED', None, None
        tx.save()
        return tx

    def test_the_default_moves_an_estimated_purchase_and_prices_it_again(self):
        tx = self.estimated()
        self.assertEqual(self.edit().status_code, 302)
        tx.refresh_from_db()
        self.assertEqual(tx.date, self.new)
        self.assertEqual(tx.nav_date, self.new)
        self.assertEqual(tx.price, D(100 + (self.new - self.old).days).quantize(D('0.000001')))                     # the NAV of the new day
        self.assertEqual(tx.status, 'ESTIMATED')

    def test_a_confirmed_purchase_only_changes_its_date(self):
        tx = self.fund.transactions.get()                               # 10 units @ 1,000 from the statement
        self.assertEqual(self.edit().status_code, 302)
        tx.refresh_from_db()
        self.assertEqual((tx.date, tx.units, tx.price, tx.status), (self.new, D('10.000000'), D('1000.000000'), 'CONFIRMED'))

    def test_keep_leaves_the_purchases_alone(self):
        tx = self.estimated()
        self.edit(purchase_dates='keep')
        tx.refresh_from_db()
        self.assertEqual(tx.date, self.old)
        self.transfer.refresh_from_db()
        self.assertEqual(self.transfer.date, self.new)

    def test_nothing_moves_when_the_date_is_not_changed(self):
        tx = self.estimated()
        self.edit(date=self.old.isoformat(), description='Renamed')
        tx.refresh_from_db()
        self.assertEqual(tx.date, self.old)

    def test_moving_a_purchase_after_a_later_sale_is_refused_and_nothing_changes(self):
        self.sell(units='4', amount='4800', date=self.new - timedelta(days=2))     # a sale just before the new purchase date, whatever day today is
        response = self.edit()                                          # the buy would come after the sale
        self.assertEqual(response.status_code, 200)
        self.transfer.refresh_from_db()
        self.assertEqual(self.transfer.date, self.old)

    def test_the_form_page_carries_the_choice(self):
        response = self.client.get(reverse('transfer-edit', args=[self.transfer.uuid]))
        self.assertContains(response, 'id="datePurchasesBox"')
        self.assertContains(response, 'name="purchase_dates"')


class MessageTests(Base):
    def test_lowering_the_transfer_below_what_was_allocated_says_what_to_do(self):
        response = self.client.post(reverse('transfer-edit', args=[self.transfer.uuid]), {
            'date': self.transfer.date.isoformat(), 'amount': '6000', 'from_account': self.bank.pk,
            'to_account': self.funds.pk, 'description': 'x'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'is less than the')
        self.assertContains(response, 'Raise the amount')

    def test_the_funds_error_names_what_is_left(self):
        with self.assertRaises(hs.HoldingError) as ctx:
            hs.parse_allocations(json.dumps([{'holding_id': self.fund.pk, 'amount': '9000'}]), user=self.user,
                                 to_account=self.funds, from_currency='₹', transfer_amount=D('10000'),
                                 transfer=self.transfer, order_date=self.today)
        self.assertIn('not already in a fund', str(ctx.exception))

    def test_the_sip_note_is_on_the_recurring_form(self):
        self.assertContains(self.client.get(reverse('recurring-create')), 'A SIP that buys funds starts today or later')

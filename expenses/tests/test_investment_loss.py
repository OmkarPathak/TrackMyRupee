"""A loss made by selling a fund is an "Investment loss", not a big purchase of type "other"; the money is unchanged."""
from decimal import Decimal
from importlib import import_module

from django.apps import apps
from django.urls import reverse

from expenses.forms import CapitalEventForm, RecurringTransactionForm
from expenses.models import CapitalEvent, HoldingTransaction
from expenses.tests.test_holding_sales import Base

D = Decimal


class InvestmentLossTests(Base):
    def setUp(self):
        super().setUp()
        self.net_before = self.net_worth()
        self.sell(units='4', amount='3200')                     # 4 units cost 4,000: a loss of 800
        self.event = CapitalEvent.objects.get()

    def test_the_loss_has_its_own_type(self):
        self.assertEqual((self.event.subtype, self.event.amount), ('investment_loss', D('800.00')))
        self.assertEqual(str(self.event.get_subtype_display()), 'Investment loss')

    def test_it_still_takes_money_out_exactly_like_before(self):
        self.assertEqual(self.event.account_sign, -1)
        self.assertEqual(self.ledger(), D('10000.00') - D('800.00'))       # 10,000 moved in; the sale's loss is the only thing out

    def test_all_transactions_calls_it_an_investment_loss(self):
        response = self.client.get(reverse('all-transactions'), {'time_period': 'all'})
        (row,) = [t for t in response.context['transactions'] if t['type'] == 'CAPITAL_EVENT']
        self.assertEqual((row['cat'], row['transfer_kind']), ('Investment loss', 'INVESTMENT_LOSS'))
        self.assertContains(response, 'bi-graph-down-arrow')

    def test_the_big_purchases_page_labels_it_too(self):
        self.assertContains(self.client.get(reverse('capital-event-list')), 'Investment loss')

    def test_it_is_not_offered_when_adding_a_big_purchase(self):
        values = [c[0] for c in CapitalEventForm(user=self.user).fields['subtype'].choices]
        self.assertNotIn('investment_loss', values)
        self.assertIn('other', values)

    def test_the_one_being_edited_keeps_its_type(self):
        values = [c[0] for c in CapitalEventForm(instance=self.event, user=self.user).fields['subtype'].choices]
        self.assertIn('investment_loss', values)

    def test_a_schedule_cannot_pick_it(self):
        form = RecurringTransactionForm(user=self.user)
        self.assertNotIn('investment_loss', [c[0] for c in form.fields['capital_subtype'].choices])

    def test_the_sale_message_says_investment_loss(self):
        response = self.client.post(reverse('holding-sell', args=[self.fund.pk]),
                                    {'date': self.today.isoformat(), 'units': '1', 'price': '800'}, follow=True)
        self.assertContains(response, 'recorded as an investment loss')

    def test_editing_the_sale_to_a_profit_removes_the_event(self):
        sale = HoldingTransaction.objects.get(kind='SELL')
        self.client.post(reverse('holding-purchase-edit', args=[sale.pk]),
                         {'date': self.today.isoformat(), 'units': '4', 'amount': '4800'})
        self.assertEqual(CapitalEvent.objects.count(), 0)


class MigrationTests(Base):
    def test_old_sale_losses_are_relabelled_and_hand_made_events_are_not(self):
        self.sell(units='4', amount='3200')
        CapitalEvent.objects.update(subtype='other')            # as an older version saved it
        mine = CapitalEvent.objects.create(user=self.user, date=self.today, amount=D('50'), account=self.bank,
                                           currency='₹', subtype='other', note='Hand made')
        module = import_module('expenses.migrations.0156_investment_loss_subtype')
        module.label_sale_losses(apps, None)
        self.assertEqual(CapitalEvent.objects.get(note__startswith='Loss on selling').subtype, 'investment_loss')
        mine.refresh_from_db()
        self.assertEqual(mine.subtype, 'other')
        module.unlabel_sale_losses(apps, None)
        self.assertFalse(CapitalEvent.objects.filter(subtype='investment_loss').exists())

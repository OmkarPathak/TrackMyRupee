from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from expenses import holdings_service as hs
from expenses.models import Account, HoldingTransaction


@patch('expenses.nav_provider.NAVFetchService.fetch_scheme', return_value=(None, False))
class CorrectTotalsTests(TestCase):
    """A holding's totals can be made to match a statement, without rewriting its purchases."""

    def setUp(self):
        self.user = User.objects.create_user('totals', password='test-pass-123')
        self.client.force_login(self.user)
        self.account = Account.objects.create(user=self.user, name='Funds', account_type='MUTUAL_FUND',
                                              balance=Decimal('10000'), currency='₹')
        self.holding = hs.create_holding(self.account, name='Fund', units='100', price='50')
        hs.add_purchase(self.holding, units='20', price='60')                  # 120 units, ₹6,200

    def correct(self, units, invested):
        return self.client.post(reverse('holding-correct', args=[self.holding.pk]),
                                {'units': units, 'invested': invested}, follow=True)

    def totals(self):
        self.holding.refresh_from_db()
        return self.holding.units, self.holding.cost_basis.quantize(Decimal('0.01'))

    def test_totals_follow_the_statement_and_purchases_stay(self, fetch):
        before = list(self.holding.transactions.values_list('units', 'amount'))
        self.correct('125.5', '6,500')
        self.assertEqual(self.totals(), (Decimal('125.5'), Decimal('6500.00')))
        entry = self.holding.transactions.get(kind=HoldingTransaction.ADJUST)
        self.assertEqual((entry.units, entry.amount, entry.price), (Decimal('5.5'), Decimal('300'), None))
        self.assertEqual(list(self.holding.transactions.exclude(kind='ADJ').values_list('units', 'amount')), before)
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, Decimal('10000'))

    def test_downwards_then_deleting_it_puts_the_totals_back(self, fetch):
        self.correct('110', '5000')
        self.assertEqual(self.totals(), (Decimal('110'), Decimal('5000.00')))
        entry = self.holding.transactions.get(kind='ADJ')
        response = self.client.get(reverse('holding-detail', args=[self.holding.pk]))
        self.assertContains(response, 'To match your statement')
        self.assertNotContains(response, reverse('holding-purchase-edit', args=[entry.pk]))
        self.client.post(reverse('holding-purchase-delete', args=[entry.pk]))
        self.assertEqual(self.totals(), (Decimal('120'), Decimal('6200.00')))

    def test_refused_values_change_nothing(self, fetch):
        for units, invested in (('', '1'), ('0', '100'), ('-5', '100'), ('abc', '100'), ('120', '6200')):
            self.correct(units, invested)
        self.assertEqual(self.totals(), (Decimal('120'), Decimal('6200.00')))
        self.assertFalse(self.holding.transactions.filter(kind='ADJ').exists())

    def test_a_purchase_a_correction_depends_on_stays(self, fetch):
        hs.correct_totals(self.holding, units='120', invested='100')          # ₹6,100 lower
        purchase = self.holding.transactions.filter(kind='BUY').order_by('id').last()
        with self.assertRaises(hs.HoldingError):
            hs.delete_purchase(purchase)                                      # would leave ₹-1,100 invested
        with self.assertRaises(hs.HoldingError):
            hs.update_purchase(purchase, units='1', price='1')
        self.assertEqual(self.totals(), (Decimal('120'), Decimal('100.00')))

    def test_a_correction_cannot_be_edited(self, fetch):
        entry = hs.correct_totals(self.holding, units='130', invested='7000')
        with self.assertRaises(hs.HoldingError):
            hs.update_purchase(entry, units='1', price='1')

    def test_a_sale_cannot_exceed_what_is_left_after_a_correction(self, fetch):
        hs.correct_totals(self.holding, units='10', invested='500')
        with self.assertRaises(hs.HoldingError):
            hs.add_sale(self.holding, units='11', price='60')
        hs.add_sale(self.holding, units='10', price='60')
        self.assertEqual(self.totals()[0], Decimal('0'))

    def test_only_your_own_holding(self, fetch):
        self.client.force_login(User.objects.create_user('other', password='test-pass-123'))
        response = self.client.post(reverse('holding-correct', args=[self.holding.pk]), {'units': '1', 'invested': '1'})
        self.assertEqual(response.status_code, 404)

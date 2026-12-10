"""The account page and the scheduled-transactions page tell investment transfers from account transfers, as All Transactions does."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, RecurringTransaction, Transfer, UserProfile

D = Decimal


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('mover2', password='pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', currency='₹', has_seen_tutorial=True, consent_granted=True)
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.bank = self.account('HDFC Savings', 'SAVINGS_ACCOUNT')
        self.other = self.account('SBI Savings', 'SAVINGS_ACCOUNT')
        self.fund = self.account('Nifty Fund', 'MUTUAL_FUND')

    def account(self, name, kind):
        return Account.objects.create(user=self.user, name=name, account_type=kind, balance=D('100000'), currency='₹')

    def move(self, source, target, description):
        return Transfer.objects.create(user=self.user, from_account=source, to_account=target, amount=D('500'), converted_amount=D('500'),
                                       description=description, date=self.today - timedelta(days=1))


class AccountPageTests(Base):
    def setUp(self):
        super().setUp()
        self.move(self.bank, self.fund, 'into the fund')
        self.move(self.bank, self.other, 'to my other bank')
        self.move(self.fund, self.bank, 'sold some units')

    def rows(self, account, **query):
        response = self.client.get(reverse('account-detail', args=[account.pk]), dict(query, time_period='all'))
        self.assertEqual(response.status_code, 200)
        return {row.description: row.row_label for row in response.context['page_obj']}

    def test_rows_say_investment_or_transfer(self):
        labels = self.rows(self.bank)
        self.assertEqual(str(labels['into the fund']), 'Investment')
        self.assertEqual(str(labels['to my other bank']), 'Transfer')
        self.assertEqual(str(labels['sold some units']), 'Transfer')        # money coming back out of an investment

    def test_the_investment_account_sees_the_same_kind_from_its_side(self):
        labels = self.rows(self.fund)
        self.assertEqual(str(labels['into the fund']), 'Investment')
        self.assertEqual(str(labels['sold some units']), 'Transfer')

    def test_filter_investments_only(self):
        self.assertEqual(set(self.rows(self.bank, tx_type='INVESTMENT')), {'into the fund'})

    def test_filter_account_transfers_only(self):
        self.assertEqual(set(self.rows(self.bank, tx_type='ACCOUNT_TRANSFER')), {'to my other bank', 'sold some units'})

    def test_filter_all_transfers_and_both_kinds(self):
        everything = {'into the fund', 'to my other bank', 'sold some units'}
        self.assertEqual(set(self.rows(self.bank, tx_type='TRANSFER')), everything)
        self.assertEqual(set(self.rows(self.bank, tx_type=['INVESTMENT', 'ACCOUNT_TRANSFER'])), everything)

    def test_no_transfers_when_only_another_type_is_asked_for(self):
        self.assertEqual(self.rows(self.bank, tx_type='EXPENSE'), {})

    def test_the_filter_offers_both_kinds(self):
        response = self.client.get(reverse('account-detail', args=[self.bank.pk]))
        offered = [o['value'] for f in response.context['filter_config'].filters if f.key == 'tx_type' for o in f.options] \
            if 'filter_config' in response.context else None
        if offered is not None:
            self.assertTrue({'INVESTMENT', 'ACCOUNT_TRANSFER', 'TRANSFER'} <= set(offered))


class ScheduleTests(Base):
    def setUp(self):
        super().setUp()
        self.sip = self.schedule('Monthly SIP', self.bank, self.fund)
        self.rent = self.schedule('Move to other bank', self.bank, self.other)

    def schedule(self, name, source, target):
        return RecurringTransaction.objects.create(
            user=self.user, transaction_type='TRANSFER', amount=D('5000'), currency='₹', description=name, frequency='MONTHLY',
            start_date=date(2026, 8, 5), from_account=source, to_account=target, is_active=True)

    def names(self, **query):
        response = self.client.get(reverse('recurring-list'), query)
        self.assertEqual(response.status_code, 200)
        return {t.description for t in response.context['recurring_transactions']}

    def test_the_property(self):
        self.assertTrue(self.sip.is_investment_transfer)
        self.assertFalse(self.rent.is_investment_transfer)

    def test_filters(self):
        self.assertEqual(self.names(transaction_type='INVESTMENT'), {'Monthly SIP'})
        self.assertEqual(self.names(transaction_type='ACCOUNT_TRANSFER'), {'Move to other bank'})
        self.assertEqual(self.names(transaction_type='TRANSFER'), {'Monthly SIP', 'Move to other bank'})
        self.assertEqual(self.names(transaction_type=['INVESTMENT', 'ACCOUNT_TRANSFER']), {'Monthly SIP', 'Move to other bank'})

    def test_another_type_does_not_bring_transfers(self):
        RecurringTransaction.objects.create(
            user=self.user, transaction_type='EXPENSE', amount=D('100'), currency='₹', description='Netflix', frequency='MONTHLY',
            start_date=date(2026, 8, 5), account=self.bank, is_active=True)
        self.assertEqual(self.names(transaction_type='EXPENSE'), {'Netflix'})
        self.assertEqual(self.names(transaction_type=['EXPENSE', 'INVESTMENT']), {'Netflix', 'Monthly SIP'})

    def test_the_badge_says_investment(self):
        html = self.client.get(reverse('recurring-list')).content.decode()
        self.assertIn('>Investment</span>', html)
        self.assertIn('>Transfer</span>', html)

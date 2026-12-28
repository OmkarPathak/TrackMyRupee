"""The Net worth tab's top card and its "how it got here" bridge."""
from decimal import Decimal as D

from expenses.analytics import wealth
from expenses.models import Account
from expenses.tests.test_analytics_page import PageCase


class NetWorthCardsTests(PageCase):
    def build(self, **params):
        return wealth.build(self.page('networth', **params))

    def setUp(self):
        super().setUp()
        Account.objects.filter(user=self.user).delete()
        Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('80000'), currency='₹')
        Account.objects.create(user=self.user, name='MF', account_type='MUTUAL_FUND', balance=D('20000'), currency='₹')
        Account.objects.create(user=self.user, name='Card', account_type='CREDIT_CARD', balance=D('-30000'), currency='₹')

    def test_the_tiles_split_what_you_own_from_what_you_owe(self):
        tiles = {t['label']: t['value'] for t in self.build()['tiles']}
        self.assertEqual(tiles['Net worth'], '₹70,000')
        self.assertEqual(tiles['What you own'], '₹1,00,000')
        self.assertEqual(tiles['What you owe'], '₹30,000')

    def test_the_bridge_ends_at_the_same_figure_as_the_top_card(self):
        data = self.build()
        self.assertEqual(data['bridge']['steps'][-1]['amount'], data['net_worth'])
        self.assertEqual(len(data['bridge']['steps']), 4)

    def test_the_bridge_is_hidden_while_a_filter_applies(self):
        self.assertIsNone(self.build(account=[Account.objects.filter(user=self.user).first().pk])['bridge'])

    def test_the_page_renders_the_cards_and_no_longer_lists_rising_categories(self):
        html = self.tab('analytics-networth').content.decode()
        for text in ('This period at a glance', 'How it got here', 'Net worth over the period'):
            self.assertIn(text, html)
        self.assertNotIn('Categories creeping up', html)

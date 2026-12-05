"""Investment transfers and account transfers: told apart by the accounts, totalled and filtered apart on the Transactions page."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, Transfer, UserProfile
from expenses.transfer_kinds import ACCOUNT, INVESTMENT, investing, is_investment_move, kind_of

D = Decimal


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('mover', password='pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', currency='₹', has_seen_tutorial=True, consent_granted=True)
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.salary = self.account('SBI Salary', 'SALARY_ACCOUNT')
        self.savings = self.account('SBI Savings', 'SAVINGS_ACCOUNT')
        self.fund = self.account('Nifty Fund', 'MUTUAL_FUND')
        self.fd = self.account('Bank FD', 'FD')
        self.card = self.account('SBI Card', 'CREDIT_CARD')

    def account(self, name, kind):
        return Account.objects.create(user=self.user, name=name, account_type=kind, balance=D('100000'), currency='₹')

    def move(self, source, target, amount, description='', days_ago=0):
        return Transfer.objects.create(user=self.user, from_account=source, to_account=target, amount=D(amount), converted_amount=D(amount),
                                       description=description, date=self.today - timedelta(days=days_ago))

    def page(self, **query):
        query.setdefault('time_period', 'all')
        return self.client.get(reverse('all-transactions'), query)

    def rows(self, **query):
        return list(self.page(**query).context['transactions'])


class RuleTests(Base):
    def test_money_into_an_investment_or_a_deposit_is_an_investment(self):
        self.assertEqual(kind_of(self.move(self.salary, self.fund, 5000)), INVESTMENT)
        self.assertEqual(kind_of(self.move(self.savings, self.fd, 5000)), INVESTMENT)

    def test_everything_else_is_an_account_transfer(self):
        self.assertEqual(kind_of(self.move(self.salary, self.savings, 100)), ACCOUNT)          # between own bank accounts
        self.assertEqual(kind_of(self.move(self.salary, self.card, 100)), ACCOUNT)             # paying a card
        self.assertEqual(kind_of(self.move(self.fund, self.savings, 100)), ACCOUNT)            # taking money back out
        self.assertEqual(kind_of(self.move(self.fd, self.fund, 100)), ACCOUNT)                 # one investment into another

    def test_the_rule_for_two_account_types(self):
        self.assertTrue(is_investment_move('SAVINGS_ACCOUNT', 'MUTUAL_FUND'))
        self.assertTrue(is_investment_move(None, 'FD'))
        self.assertFalse(is_investment_move('FD', 'RD'))
        self.assertFalse(is_investment_move('SAVINGS_ACCOUNT', 'SALARY_ACCOUNT'))

    def test_the_database_side_agrees_with_the_python_side(self):
        moves = [self.move(self.salary, self.fund, 1), self.move(self.salary, self.savings, 2), self.move(self.fund, self.savings, 3),
                 self.move(self.savings, self.fd, 4), self.move(self.fd, self.fund, 5)]
        invest_ids = set(Transfer.objects.filter(investing()).values_list('pk', flat=True))
        self.assertEqual(invest_ids, {m.pk for m in moves if kind_of(m) == INVESTMENT})


class ListTests(Base):
    def setUp(self):
        super().setUp()
        self.move(self.salary, self.fund, 5000, 'SIP')
        self.move(self.savings, self.fd, 20000, 'New FD')
        self.move(self.salary, self.savings, 1500, 'Top up')
        self.move(self.salary, self.card, 700, 'Card bill')

    def test_each_row_says_which_kind_it_is(self):
        kinds = {r['tx_description']: r['transfer_kind'] for r in self.rows()}
        self.assertEqual(kinds, {'SIP': INVESTMENT, 'New FD': INVESTMENT, 'Top up': ACCOUNT, 'Card bill': ACCOUNT})

    def test_other_entries_have_no_kind(self):
        from expenses.models import Expense
        Expense.objects.create(user=self.user, account=self.salary, date=self.today, amount=D('10'), base_amount=D('10'), currency='₹',
                               description='Tea', category='Food')
        self.assertEqual([r['transfer_kind'] for r in self.rows() if r['type'] == 'EXPENSE'], [''])

    def test_the_page_labels_them(self):
        html = self.page().content.decode()
        self.assertIn('Investment', html)
        self.assertIn('bi-graph-up-arrow', html)

    def test_the_two_totals_are_apart_and_add_up_to_the_transfers(self):
        context = self.page().context
        self.assertEqual((context['investment_count'], context['investment_amount']), (2, D('25000.00')))
        self.assertEqual((context['account_transfer_count'], context['account_transfer_amount']), (2, D('2200.00')))
        self.assertEqual((context['transfer_count'], context['transfer_amount']), (4, D('27200.00')))

    def test_the_cards_show_them(self):
        html = self.page().content.decode()
        self.assertIn('id="stat-investments"', html)
        self.assertIn('id="stat-account-transfers"', html)
        self.assertIn('Loan repayments', html)

    def test_the_totals_follow_the_other_filters(self):
        self.move(self.salary, self.fund, 9999, 'Old SIP', days_ago=400)
        context = self.page(time_period='this_month').context
        self.assertEqual(context['investment_count'], 2)

    def test_the_account_filter_applies(self):
        context = self.page(account=self.fd.pk).context
        self.assertEqual((context['investment_count'], context['account_transfer_count']), (1, 0))


class FilterTests(Base):
    def setUp(self):
        super().setUp()
        self.move(self.salary, self.fund, 5000, 'SIP')
        self.move(self.salary, self.savings, 1500, 'Top up')

    def names(self, **query):
        return sorted(r['tx_description'] for r in self.rows(**query))

    def test_investments_only(self):
        self.assertEqual(self.names(type='INVESTMENT'), ['SIP'])

    def test_account_transfers_only(self):
        self.assertEqual(self.names(type='ACCOUNT_TRANSFER'), ['Top up'])

    def test_all_transfers_is_both_and_asking_for_both_does_not_list_them_twice(self):
        self.assertEqual(self.names(type='TRANSFER'), ['SIP', 'Top up'])
        self.assertEqual(sorted(r['tx_description'] for r in self.rows(type=['INVESTMENT', 'ACCOUNT_TRANSFER'])), ['SIP', 'Top up'])
        self.assertEqual(sorted(r['tx_description'] for r in self.rows(type=['TRANSFER', 'INVESTMENT'])), ['SIP', 'Top up'])

    def test_one_kind_with_another_type(self):
        from expenses.models import Expense
        Expense.objects.create(user=self.user, account=self.salary, date=self.today, amount=D('10'), base_amount=D('10'), currency='₹',
                               description='Tea', category='Food')
        self.assertEqual(self.names(type=['INVESTMENT', 'EXPENSE']), ['SIP', 'Tea'])

    def test_the_filter_offers_both_kinds(self):
        from expenses.filters.definitions import ALL_TRANSACTIONS_FILTERS
        options = {o['value'] for f in ALL_TRANSACTIONS_FILTERS.filters if f.key == 'type' for o in f.options}
        self.assertTrue({'INVESTMENT', 'ACCOUNT_TRANSFER', 'TRANSFER'} <= options)

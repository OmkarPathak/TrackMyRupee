"""The tools: figures that match the app's pages, filters, refused arguments and never anyone else's records."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from oauth2_provider.models import get_access_token_model

from connector import tools
from expenses.budget_page import build_budget_page
from expenses.models import Account, CapitalEvent, Category, Expense, Income

from .test_mcp import McpBase


class ToolBase(McpBase):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.bank = self.records(self.user, 'Asha Bank', 'Groceries', 'weekly vegetables', Decimal('1200'))
        self.other = self.person('ravi')
        self.records(self.other, 'Ravi Bank', 'Gambling', 'ravi private entry', Decimal('999999'))

    def records(self, user, bank, category, description, amount):
        account = Account.objects.create(user=user, name=bank, account_type='SAVINGS_ACCOUNT', balance=Decimal('50000'))
        Category.objects.create(user=user, name=category, limit=Decimal('5000'))
        Expense.objects.create(user=user, account=account, category=category, description=description, amount=amount,
                               date=self.today)
        Income.objects.create(user=user, account=account, source='Salary', amount=Decimal('80000'), date=self.today,
                              description='pay', source_type='SALARY')
        return account

    def call(self, name, **arguments):
        result = self.rpc('tools/call', {'name': name, 'arguments': arguments}).json()['result']
        text = result['content'][0]['text']
        if result['isError']:
            return {'error': text}
        return json.loads(text)


class AgreementTests(ToolBase):
    """The assistant must never give a different figure from the page."""

    def page(self, name, **query):
        self.client.force_login(self.user)
        return self.client.get(reverse(name), query)

    def test_balances_are_the_ones_on_the_accounts_page(self):
        Account.objects.create(user=self.user, name='Card', account_type='CREDIT_CARD', balance=Decimal('-700'))
        Account.objects.create(user=self.user, name='FD', account_type='FIXED_DEPOSIT', balance=Decimal('10000'),
                               deposit_rate=Decimal('7'), deposit_principal=Decimal('10000'),
                               deposit_start_date=self.today - timedelta(days=200))
        found = {a['name']: a for a in self.call('list_accounts')['accounts']}
        shown = self.page('account-list').context['accounts']
        self.assertEqual(set(found), {a.name for a in shown})
        for account in shown:
            self.assertEqual(found[account.name]['balance'], float(account.display_balance), account.name)
            if account.has_accrued_value:
                self.assertEqual(found[account.name]['value_with_interest'], float(account.accrued_value))

    def test_totals_are_the_ones_on_the_transactions_page(self):
        CapitalEvent.objects.create(user=self.user, account=self.bank, amount=Decimal('20000'), date=self.today,
                                    subtype='large_purchase', note='a private note about the sofa')
        summary = self.call('spending_summary')
        context = self.page('all-transactions', time_period='this_month').context
        self.assertEqual(summary['spent'], float(context['expense_amount']))
        self.assertEqual(summary['income'], float(context['income_amount']))
        self.assertEqual(summary['big_purchases'], float(context['capital_event_amount']))
        self.assertEqual(summary['saved'], float(context['net_saved']))
        self.assertEqual(summary['savings_rate_percent'], context['savings_rate'])
        self.assertEqual(summary['spent_by_category'], [{'category': 'Groceries', 'spent': 1200.0, 'entries': 1}])
        self.assertEqual(self.call('spending_summary', group_by='month')['spent_by_month'][0]['month'],
                         self.today.strftime('%Y-%m'))
        self.assertEqual(self.call('spending_summary', group_by='account')['spent_by_account'][0]['account'], 'Asha Bank')

    def test_budgets_are_the_ones_on_the_budgets_page(self):
        data = self.call('get_budget_status')
        page = build_budget_page(self.user, self.today, self.today)
        self.assertEqual((data['total'], data['spent'], data['remaining']), (page['total'], page['spent'], page['remaining']))
        self.assertEqual(data['categories'][0]['name'], 'Groceries')
        self.assertEqual(data['categories'][0]['spent'], 1200.0)


@override_settings(PAGE_CACHE_IN_TESTS=True)
class CachedBalanceTests(ToolBase):
    def balance(self):
        return next(a for a in self.call('list_accounts')['accounts'] if a['name'] == 'Asha Bank')['balance']

    def test_balances_are_kept_until_something_is_saved(self):
        before = self.balance()
        with patch.object(tools, '_account_rows') as worked_out:
            self.assertEqual(self.balance(), before)
        worked_out.assert_not_called()
        with self.captureOnCommitCallbacks(execute=True):
            Expense.objects.create(user=self.user, account=self.bank, category='Groceries', amount=Decimal('100'),
                                   description='milk', date=self.today)
        self.assertEqual(self.balance(), before - 100)


class SearchTests(ToolBase):
    def test_rows_filters_and_pages(self):
        found = self.call('search_transactions')
        self.assertEqual(found['total_rows'], 2)
        self.assertEqual(self.call('search_transactions', search='vegetab')['total_rows'], 1)
        self.assertEqual(self.call('search_transactions', types=['INCOME'])['transactions'][0]['type'], 'INCOME')
        self.assertEqual(self.call('search_transactions', accounts=['asha bank'])['total_rows'], 2)
        self.assertEqual(self.call('search_transactions', categories=['Groceries'])['total_rows'], 1)
        old = self.call('search_transactions', start_date='2020-01-01', end_date='2020-12-31')
        self.assertEqual(old['total_rows'], 0)
        for i in range(60):
            Expense.objects.create(user=self.user, account=self.bank, category='Groceries', amount=Decimal(i + 1),
                                   description=f'item {i}', date=self.today)
        first, second = self.call('search_transactions'), self.call('search_transactions', page=2)
        self.assertEqual((len(first['transactions']), first['has_more']), (50, True))
        self.assertEqual((len(second['transactions']), second['has_more']), (12, False))

    def test_private_notes_stay_private_and_long_text_is_cut(self):
        CapitalEvent.objects.create(user=self.user, account=self.bank, amount=Decimal('5'), date=self.today,
                                    subtype='large_purchase', note='a private note about the sofa')
        Expense.objects.create(user=self.user, account=self.bank, category='Groceries', amount=Decimal('1'),
                               description='x' * 250, date=self.today)
        rows = self.call('search_transactions')['transactions']
        self.assertNotIn('private note', json.dumps(rows))
        self.assertEqual(max(len(r.get('description', '')) for r in rows), 100)
        for key in ('pk', 'id', 'uuid', 'source_account_id', 'loan_pk'):
            self.assertFalse(any(key in r for r in rows), key)

    def test_searching_cannot_reveal_what_a_private_note_says(self):
        CapitalEvent.objects.create(user=self.user, account=self.bank, amount=Decimal('5'), date=self.today,
                                    subtype='large_purchase', note='surprise necklace')
        self.assertEqual(self.call('search_transactions', search='necklace')['total_rows'], 0)
        self.assertEqual(self.call('search_transactions', search='large_purchase')['total_rows'], 1)
        self.client.force_login(self.user)                                   # the person's own page still searches notes
        page = self.client.get(reverse('all-transactions'), {'search': 'necklace', 'time_period': 'this_month'})
        self.assertEqual(len(page.context['transactions']), 1)

    def test_arguments_that_make_no_sense_are_refused_in_words(self):
        for arguments in ({'period': 'forever'}, {'start_date': '2026-01-01'}, {'start_date': 'x', 'end_date': 'y'},
                          {'start_date': '2020-01-01', 'end_date': '2026-01-01'}, {'period': 'this_month', 'end_date': '2026-01-01'},
                          {'page': 0}, {'page': '2'}, {'page': True}, {'types': 'EXPENSE'}, {'types': ['NOPE']},
                          {'accounts': ['Ravi Bank']}, {'search': 'y' * 101}, {'sort': 'random'}, {'user_id': 1}):
            with self.subTest(arguments=arguments):
                self.assertIn('error', self.call('search_transactions', **arguments))
        self.assertIn('error', self.call('get_budget_status', month='December'))


class OwnRecordsOnlyTests(ToolBase):
    ARGUMENTS = {'search_transactions': [{}, {'search': 'ravi'}, {'categories': ['Gambling']}],
                 'spending_summary': [{}, {'group_by': 'account'}]}

    def test_no_tool_ever_shows_another_persons_records(self):
        self.assertEqual([t.writes for t in tools.TOOLS].count(False), 6)         # (the four that add: test_writes.py)
        for tool in tools.TOOLS:
            for arguments in self.ARGUMENTS.get(tool.name, [{}]):
                with self.subTest(tool.name, arguments=arguments):
                    answer = json.dumps(self.call(tool.name, **arguments))
                    for theirs in ('Ravi', 'ravi private', 'Gambling', '999999'):
                        self.assertNotIn(theirs, answer)

    def test_each_tool_needs_its_tick(self):
        needed = {'accounts': {'get_context', 'list_accounts'},
                  'transactions': {'get_context', 'list_categories', 'search_transactions', 'spending_summary'},
                  'budgets': {'get_context', 'list_categories', 'get_budget_status'}}
        for scope, expected in needed.items():
            with self.subTest(scope):
                get_access_token_model().objects.filter(user=self.user).update(scope=scope)
                listed = {t['name'] for t in self.rpc('tools/list').json()['result']['tools']}
                self.assertEqual(listed, expected)
                for tool in tools.TOOLS:
                    refused = 'not shared' in self.call(tool.name).get('error', '')
                    self.assertEqual(refused, tool.name not in expected, tool.name)

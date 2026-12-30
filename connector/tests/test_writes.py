"""What an assistant may add: only when it is allowed, never by guessing, never twice, and always possible to take back."""
import json
from datetime import timedelta
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from connector import added, writes
from connector.models import AddedEntry, ToolCall
from connector.tools import TOOLS
from expenses.models import Account, Category, Expense, Income, Notification, Transfer

from .test_mcp import McpBase

ALL = ('accounts', 'transactions', 'budgets', 'add')
ASKED = 'accounts transactions budgets add'


@override_settings(MCP_WRITES_ENABLED=True, MCP_WRITE_USER_IDS=())
class WriteBase(McpBase):
    share = ALL

    def connect(self, **answer):
        return super().connect(share=self.share, scope=ASKED)

    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.bank = self.account('HDFC Bank')
        self.save = self.account('Axis Savings')
        for name in ('Food', 'Travel'):
            Category.objects.get_or_create(user=self.user, name=name)

    def account(self, name, user=None, **values):
        return Account.objects.create(**{'user': user or self.user, 'name': name, 'account_type': 'SAVINGS_ACCOUNT', 'balance': Decimal('10000'), **values})

    def call(self, name, **arguments):
        with self.captureOnCommitCallbacks(execute=True):
            result = self.rpc('tools/call', {'name': name, 'arguments': arguments}).json()['result']
        text = result['content'][0]['text']
        return {'error': text} if result['isError'] else json.loads(text)

    def spend(self, **changes):
        return self.call('add_expense', **{'amount': 450, 'category': 'Food', 'account': 'HDFC Bank', 'description': 'Lunch', **changes})

    def balance(self, account):
        return Account.objects.get(pk=account.pk).balance


class AddTests(WriteBase):
    def test_an_expense(self):
        answer = self.spend(amount=450.5)
        self.assertTrue(answer['saved'], answer)
        entry = Expense.objects.get(user=self.user)
        self.assertEqual((entry.amount, entry.category, entry.account, entry.description, entry.date, str(entry.uuid)),
                         (Decimal('450.50'), 'Food', self.bank, 'Lunch', self.today, answer['entry_id']))
        self.assertEqual(self.balance(self.bank), Decimal('9549.50'))
        record = AddedEntry.objects.get()
        self.assertEqual((record.user, record.app, record.kind, record.entry), (self.user, 'Claude', 'EXPENSE', entry.uuid))

    def test_an_income_and_a_transfer(self):
        self.assertTrue(self.call('add_income', amount='80,000', income_type='Salary', account='hdfc bank')['saved'])
        self.assertTrue(self.call('add_transfer', amount=5000, from_account='HDFC Bank', to_account='Axis Savings')['saved'])
        self.assertEqual(Income.objects.get().source_type, 'Salary')
        self.assertEqual((self.balance(self.bank), self.balance(self.save)), (Decimal('85000'), Decimal('15000')))
        self.assertEqual(AddedEntry.objects.count(), 2)

    def test_two_incomes_without_a_request_id_do_not_clash(self):
        for amount in (10, 20):
            self.assertTrue(self.call('add_income', amount=amount, income_type='Other', account='HDFC Bank')['saved'])
            self.assertTrue(self.call('add_transfer', amount=amount, from_account='HDFC Bank', to_account='Axis Savings')['saved'])

    def test_what_is_not_clear_is_asked(self):
        self.account('HDFC Salary')
        for changes, says in ((dict(account='HDFC'), 'HDFC Bank, HDFC Salary'), (dict(account='ICICI'), 'Axis Savings'), (dict(account=''), 'missing'),
                              (dict(category='Dining'), 'Food, Shopping, Bills, Travel'), (dict(category=None), 'missing')):
            with self.subTest(changes):
                self.assertIn(says, self.spend(**changes)['error'])
        self.assertFalse(Expense.objects.exists())
        self.assertTrue(self.spend(account='axis')['saved'])              # part of only one name

    def test_what_cannot_be_right_is_refused(self):
        tomorrow = (self.today + timedelta(days=1)).isoformat()
        for changes in (dict(amount=0), dict(amount=-5), dict(amount='x'), dict(amount=True), dict(amount=1.234), dict(amount='NaN'), dict(amount=1e30),
                        dict(date=tomorrow), dict(date='soon'), dict(description='x' * 201), dict(currency='XYZ'), dict(payment_method='Credit Card'),
                        dict(user='other'), dict(description=['a']), dict(account=5)):
            with self.subTest(changes):
                self.assertIn('error', self.spend(**changes))
        self.assertIn('two different', self.call('add_transfer', amount=5, from_account='HDFC Bank', to_account='HDFC Bank')['error'])
        self.assertFalse(Expense.objects.exists() or Transfer.objects.exists() or AddedEntry.objects.exists())

    def test_another_persons_accounts_do_not_exist_here(self):
        other = self.person('ravi')
        self.account('Ravi Bank', user=other)
        answer = self.spend(account='Ravi Bank')
        self.assertIn('No account has that name', answer['error'])
        self.assertEqual(answer['error'].count('Ravi'), 0)

    def test_an_account_in_another_currency_needs_the_currency(self):
        self.account('Dollar account', currency='$')
        self.assertIn('USD or INR', self.spend(account='Dollar account')['error'])

    def test_the_payment_method_is_the_one_last_used_with_the_account(self):
        Expense.objects.create(user=self.user, account=self.bank, category='Food', description='x', amount=1, date=self.today, payment_method='NetBanking')
        self.assertEqual(self.spend()['payment_method'], 'NetBanking')
        self.assertEqual(self.spend(amount=9, payment_method='UPI')['payment_method'], 'UPI')

    def test_the_same_entry_is_not_added_twice(self):
        self.spend()
        self.assertIn('already recorded', self.spend(description='Lunch again')['error'])
        self.assertEqual(Expense.objects.count(), 1)
        self.assertTrue(self.spend(allow_duplicate=True, description='Second lunch')['saved'])
        self.assertEqual(Expense.objects.count(), 2)

    def test_a_request_sent_again_gives_the_first_answer(self):
        for name, arguments in (('add_expense', dict(amount=5, category='Food', account='HDFC Bank')), ('add_income', dict(amount=5, income_type='Other', account='HDFC Bank')),
                                ('add_transfer', dict(amount=5, from_account='HDFC Bank', to_account='Axis Savings'))):
            first = self.call(name, request_id='a1', allow_duplicate=True, **arguments)
            again = self.call(name, request_id='a1', allow_duplicate=True, **arguments)
            self.assertEqual(first['entry_id'], again['entry_id'], name)
            self.assertIn('nothing was added', again['note'])
        self.assertEqual(AddedEntry.objects.count(), 3)

    def test_only_so_many_in_a_day(self):
        details = {'date': '2026-01-01', 'amount': '1.00', 'currency': '₹', 'description': 'x', 'account': 'x', 'category': 'Food'}
        AddedEntry.objects.bulk_create([AddedEntry(user=self.user, kind='EXPENSE', entry=f'00000000-0000-0000-0000-{n:012}', details=details) for n in range(writes.ADDS_A_DAY)])
        self.assertIn('the most', self.spend()['error'])
        AddedEntry.objects.update(created_at=timezone.now() - timedelta(hours=25))
        self.assertTrue(self.spend()['saved'])

    def test_a_failure_leaves_nothing_half_saved(self):
        from unittest.mock import patch
        with patch('connector.added.tell', side_effect=ValueError), self.assertLogs('connector.protocol', 'ERROR'):
            self.assertIn('Nothing was added', self.spend()['error'])
        self.assertFalse(Expense.objects.exists() or AddedEntry.objects.exists())
        self.assertEqual(self.balance(self.bank), Decimal('10000'))


class WhoMayTests(WriteBase):
    def names(self):
        return {t['name'] for t in self.rpc('tools/list').json()['result']['tools']}

    def test_listed_with_honest_hints(self):
        listed = {t['name']: t for t in self.rpc('tools/list').json()['result']['tools']}
        self.assertEqual(set(listed), {t.name for t in TOOLS})
        self.assertEqual((listed['add_expense']['annotations']['readOnlyHint'], listed['add_expense']['annotations']['destructiveHint']), (False, False))
        self.assertTrue(listed['undo_entry']['annotations']['destructiveHint'])
        self.assertTrue(listed['list_accounts']['annotations']['readOnlyHint'])
        self.assertIn('can be added', self.rpc('server/discover').json()['result']['instructions'])

    def test_the_switch_stops_adding_and_not_reading(self):
        for off in (dict(MCP_WRITES_ENABLED=False), dict(MCP_WRITE_USER_IDS=(self.user.pk + 1,))):
            with self.subTest(off), override_settings(**off):
                self.assertNotIn('add_expense', self.names())
                self.assertIn('turned off', self.spend()['error'])
                self.assertIn('accounts', self.call('list_accounts'))
                self.assertIn('Read-only', self.rpc('server/discover').json()['result']['instructions'])
        self.assertFalse(Expense.objects.exists())
        with override_settings(MCP_WRITE_USER_IDS=(self.user.pk,)):
            self.assertTrue(self.spend()['saved'])

    def test_a_lapsed_plan_stops_it(self):
        self.user.profile.tier = 'FREE'
        self.user.profile.save()
        self.assertEqual(self.rpc('tools/call', {'name': 'add_expense', 'arguments': {}}).status_code, 403)

    def test_the_record_of_calls_says_so(self):
        self.spend()
        self.assertEqual(ToolCall.objects.get(tool='add_expense').app, 'Claude')


class NotTickedTests(WriteBase):
    share = ('accounts', 'transactions', 'budgets')

    def test_someone_who_did_not_tick_it(self):
        self.assertNotIn('add_expense', {t['name'] for t in self.rpc('tools/list').json()['result']['tools']})
        self.assertIn('not shared', self.spend()['error'])
        self.assertFalse(Expense.objects.exists())

    def test_settings_says_how_to_allow_it(self):
        self.client.force_login(self.user)
        says = 'Claude can now add entries too. Disconnect and connect again to allow it.'
        self.assertContains(self.client.get(reverse('connected-apps')), says)
        with override_settings(MCP_WRITES_ENABLED=False):
            self.assertNotContains(self.client.get(reverse('connected-apps')), says)


class ConsentTests(WriteBase):
    def test_the_choice_is_there_and_not_ticked(self):
        page = self.browse(scope=ASKED)
        self.assertContains(page, 'value="add"')
        self.assertNotRegex(page.content.decode(), r'value="add"[^>]*checked')

    def browse(self, **changes):
        self.client.force_login(self.user)
        return self.open_consent(**changes)

    def test_it_is_not_offered_or_given_when_off(self):
        with override_settings(MCP_WRITES_ENABLED=False):
            self.assertNotContains(self.browse(scope=ASKED), 'value="add"')
            self.assertNotIn('add', self.client.get('/.well-known/oauth-protected-resource').json()['scopes_supported'])
            token = self.connect()
            self.assertNotIn('add', token['scope'].split())
        self.assertIn('add', self.client.get('/.well-known/oauth-protected-resource').json()['scopes_supported'])


class UndoTests(WriteBase):
    def test_the_assistant_takes_back_what_it_added(self):
        for name, arguments in (('add_expense', dict(amount=5, category='Food', account='HDFC Bank')), ('add_income', dict(amount=6, income_type='Other', account='HDFC Bank')),
                                ('add_transfer', dict(amount=7, from_account='HDFC Bank', to_account='Axis Savings'))):
            entry = self.call(name, **arguments)['entry_id']
            self.assertIn(entry, [e['entry_id'] for e in self.call('undo_entry')['can_undo']])
            self.assertTrue(self.call('undo_entry', entry_id=entry)['undone'], name)
            self.assertIn('no longer there', self.call('undo_entry', entry_id=entry)['error'])
        self.assertEqual((self.balance(self.bank), self.balance(self.save)), (Decimal('10000'), Decimal('10000')))
        self.assertFalse(Notification.objects.filter(kind='assistant').exists())

    def test_nothing_else_can_be_undone(self):
        mine = Expense.objects.create(user=self.user, account=self.bank, category='Food', description='mine', amount=9, date=self.today)
        for asked in (str(mine.uuid), 'x', 5, str(mine.pk)):
            self.assertIn('Only an entry this assistant added', self.call('undo_entry', entry_id=asked)['error'])
        self.assertTrue(Expense.objects.filter(pk=mine.pk).exists())

    def test_not_after_a_day_and_not_once_it_was_changed(self):
        entry = self.spend()['entry_id']
        Expense.objects.filter(uuid=entry).update(amount=Decimal('500'))
        self.assertIn('was changed', self.call('undo_entry', entry_id=entry)['error'])
        self.assertEqual(self.call('undo_entry')['can_undo'], [])
        Expense.objects.filter(uuid=entry).update(amount=Decimal('450'))
        AddedEntry.objects.update(created_at=timezone.now() - timedelta(hours=25))
        self.assertIn('more than a day ago', self.call('undo_entry', entry_id=entry)['error'])
        self.assertTrue(Expense.objects.filter(uuid=entry).exists())

    def test_another_assistants_entry_is_left_alone(self):
        entry = self.spend()['entry_id']
        AddedEntry.objects.update(app='ChatGPT')
        self.assertIn('Only an entry this assistant', self.call('undo_entry', entry_id=entry)['error'])

    def test_the_person_can_undo_in_settings_even_with_everything_off(self):
        self.spend()
        record = AddedEntry.objects.get()
        self.client.force_login(self.person('ravi'))
        self.assertEqual(self.client.post(reverse('undo-added', args=[record.pk])).status_code, 404)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('undo-added', args=[record.pk])).status_code, 405)
        with override_settings(MCP_ENABLED=False, MCP_WRITES_ENABLED=False):
            self.client.post(reverse('undo-added', args=[record.pk]))
        self.assertFalse(Expense.objects.filter(is_deleted=False).exists())
        self.assertEqual(self.balance(self.bank), Decimal('10000'))
        self.assertContains(self.client.get(reverse('connected-apps')), 'Undone')


class ShownTests(WriteBase):
    def test_the_lists_mark_only_what_was_added(self):
        Expense.objects.create(user=self.user, account=self.bank, category='Food', description='by hand', amount=9, date=self.today)
        self.spend()
        self.call('add_income', amount=6, income_type='Other', account='HDFC Bank')
        self.call('add_transfer', amount=7, from_account='HDFC Bank', to_account='Axis Savings')
        self.client.force_login(self.user)
        for page, marked in (('all-transactions', 3), ('expense-list', 1), ('income-list', 1), ('transfer-list', 1)):
            with self.subTest(page):
                # (once in the table, once in the phone's row)
                self.assertContains(self.client.get(reverse(page)), 'title="Added by Claude"', count=marked * 2)

    def test_someone_with_nothing_added_costs_no_query(self):
        added.mark(self.user, [{'type': 'EXPENSE', 'pk': 'x'}])
        with self.assertNumQueries(0):
            added.mark(self.user, [{'type': 'EXPENSE', 'pk': 'x'}])

    def test_the_settings_page(self):
        self.spend()
        self.call('add_transfer', amount=7, from_account='HDFC Bank', to_account='Axis Savings')
        Expense.objects.filter(description='Lunch').update(amount=Decimal('500'))
        self.client.force_login(self.user)
        page = self.client.get(reverse('connected-apps'))
        self.assertContains(page, 'HDFC Bank to Axis Savings')
        self.assertNotContains(page, 'can now add entries too')          # (it already may)
        self.assertContains(page, '₹500')
        self.assertContains(page, 'was changed after your assistant added it')
        Expense.objects.all().delete()
        self.assertContains(self.client.get(reverse('connected-apps')), 'Deleted')

    def test_one_notification_a_day_kept_up_to_date(self):
        ids = [self.spend(amount=n, description=f'Item {n}')['entry_id'] for n in (1, 2, 3, 4)]
        note = Notification.objects.get(user=self.user, kind='assistant')
        self.assertEqual(note.title, 'Claude added 4 entries')
        self.assertEqual(note.message, 'Item 4 ₹4, Item 3 ₹3, Item 2 ₹2 and 1 more. Tap to check or undo.')
        Notification.objects.update(is_read=True)
        self.call('undo_entry', entry_id=ids[0])
        note.refresh_from_db()
        self.assertEqual((note.title, note.is_read), ('Claude added 3 entries', True))
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse('notification-redirect', args=[note.uuid])), reverse('connected-apps') + '#added')
        self.assertContains(self.client.get(reverse('notification-list')), 'Claude added 3 entries')

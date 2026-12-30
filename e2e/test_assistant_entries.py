"""What a connected AI added: marked in the lists, and undone from Settings, on a phone and on a computer."""
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from connector import tools, writes  # noqa: F401  (writes puts the adding tools on the list)
from connector.models import AddedEntry
from expenses.models import Account, Category, Expense

from .base import E2ETestCase, make_account, make_user


@override_settings(MCP_ENABLED=True, MCP_WRITES_ENABLED=True, MCP_WRITE_USER_IDS=(), MCP_ALLOWED_USER_IDS=())
class AssistantEntriesTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user()
        self.user.profile.tier = 'PRO'
        self.user.profile.save()
        self.account = make_account(self.user, 'HDFC Bank', balance=10000)
        Category.objects.get_or_create(user=self.user, name='Food')

    def add(self, amount, description):
        answer = tools.find('add_expense').run(
            self.user, {'amount': amount, 'category': 'Food', 'account': 'HDFC Bank', 'description': description}, 'Claude')[0]
        return Expense.objects.get(uuid=answer['entry_id'])

    def balance(self):
        return Account.objects.get(pk=self.account.pk).balance

    def test_marked_and_undone(self):
        for phone in (True, False):
            with self.subTest(phone=phone):
                AddedEntry.objects.all().delete()
                self.add(450, 'Lunch')
                edited = self.add(80, 'Tea')
                Expense.objects.filter(pk=edited.pk).update(date=timezone.localdate(), description='Tea and cake')
                page = self.new_page(self.user, phone=phone)

                self.open(page, reverse('all-transactions'))
                self.assertEqual(page.locator('.tx-ai:visible').count(), 2)
                if phone:
                    page.locator('.tx-row', has_text='Lunch').locator('[data-tx-open]').click()
                    page.locator('.tx-sheet__rows', has_text='Added by').get_by_text('Claude').wait_for()

                self.open(page, reverse('connected-apps'))
                rows = page.locator('.tx-row:visible, tr:visible')
                rows.filter(has_text='Lunch').get_by_role('button', name='Undo').click()          # as it was added: at once
                self.wait_until(lambda: self.balance() == Decimal('9920'))
                page.get_by_text('Undone. Your balances').first.wait_for()

                rows.filter(has_text='Tea and cake').get_by_role('button', name='Undo').click()   # changed since: asks first
                page.get_by_text('This entry was changed after your assistant added it').wait_for()
                self.assertEqual(self.balance(), Decimal('9920'))
                page.locator('#deleteModal').get_by_role('button', name='Undo').click()
                self.wait_until(lambda: self.balance() == Decimal('10000'))
                rows.filter(has_text='Tea and cake').get_by_text('Undone').wait_for()
                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth - innerWidth'), 0)

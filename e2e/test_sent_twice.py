"""Weak connections and two devices: what is sent twice is saved once, what was typed is not lost, and the last word counts."""
import re
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import CapitalEvent, Expense, GoalContribution, Holding, HoldingTransaction, Loan, SavingsGoal

D = Decimal
SAVE = 'main form button[type="submit"]:visible'


class Journey(E2ETestCase):
    def typed(self, page, text):
        """Type an expense, let the app read it, and give the Add button."""
        page.fill('#tmr-quick-input', text)
        page.click('#tmr-go')
        page.wait_for_selector('#tmr-add', state='visible')
        return page.locator('#tmr-add')


class SentTwiceTests(Journey):
    def setUp(self):
        super().setUp()
        self.user = make_user('twice')
        self.bank = make_account(self.user, 'Bank', balance=500000)
        self.today = timezone.localdate()

    def money(self):
        self.bank.refresh_from_db()
        return self.bank.balance

    def test_the_quick_sheet_when_the_answer_is_lost(self):
        """The expense is saved, but the phone never hears so. The person taps Add again: there is one expense."""
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('expense-create'))
        add = self.typed(page, '450 lunch')

        def lose(route):
            route.fetch()
            route.abort()
        page.route('**/api/expense-composer/save/', lose, times=1)
        add.click()
        self.wait_until(lambda: Expense.objects.filter(user=self.user).count() == 1, 'the expense was not saved')
        page.wait_for_timeout(500)
        add.click()
        page.wait_for_timeout(1500)
        self.assertEqual((Expense.objects.filter(user=self.user).count(), self.money()), (1, D('499550')))


class NoConnectionTests(Journey):
    def test_what_was_typed_stays_and_is_saved_when_the_connection_is_back(self):
        user = make_user('tunnel')
        bank = make_account(user, 'Bank', balance=10000)
        page = self.new_page(user, phone=True)
        self.open(page, reverse('expense-create'))
        add = self.typed(page, '320 lunch')
        page.context.set_offline(True)
        add.click()
        page.wait_for_timeout(1000)
        self.assertEqual(Expense.objects.filter(user=user).count(), 0)
        self.assertIn('320', page.inner_text('body') + ' '.join(page.locator('input').evaluate_all('all => all.map(i => i.value)')))
        page.context.set_offline(False)
        add.click()
        self.wait_until(lambda: Expense.objects.filter(user=user).count() == 1, 'it was not saved once the connection was back')
        bank.refresh_from_db()
        self.assertEqual(bank.balance, D('9680'))


class TwoDevicesTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('both')
        self.bank = make_account(self.user, 'Bank', balance=10000)
        self.spent = Expense.objects.create(user=self.user, account=self.bank, amount=D('1000'), currency='₹', date=timezone.localdate(),
                                            category='Food', description='Dinner')
        self.phone, self.computer = self.new_page(self.user, phone=True), self.new_page(self.user)
        for page in (self.phone, self.computer):
            self.open(page, reverse('expense-edit', args=[self.spent.uuid]))

    def save(self, page, amount):
        page.locator('main [name="amount"]:visible').fill(amount)
        with page.expect_navigation():
            page.locator(SAVE).first.click()

    def money(self):
        self.bank.refresh_from_db()
        return self.bank.balance

    def test_the_same_expense_changed_on_both(self):
        self.save(self.phone, '1500')
        self.save(self.computer, '2000')
        self.spent.refresh_from_db()
        self.assertEqual((self.spent.amount, self.money()), (D('2000'), D('8000')))

    def test_changed_on_one_after_it_was_deleted_on_the_other(self):
        self.spent.delete()
        self.save(self.computer, '2000')
        self.assertEqual((Expense.objects.count(), self.money()), (0, D('10000')))
        self.assertNotIn('Traceback', self.computer.inner_text('body'))

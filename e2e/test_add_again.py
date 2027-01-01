""""Add again" on a phone opens the sheet with the entry's details, and an edited expense keeps a payment method that fits."""
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Category, Expense, Income, Transfer


class AddAgainTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('again')
        Category.objects.get_or_create(user=self.user, name='Food')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 25000)
        self.cash = make_account(self.user, 'Pocket Cash', 'CASH_WALLET', 500)
        self.card = make_account(self.user, 'Visa Card', 'CREDIT_CARD', -900)
        self.day = timezone.localdate() - timezone.timedelta(days=1)

    def expense(self, **kw):
        kw = {'amount': Decimal('42.50'), 'currency': '₹', 'account': self.bank, 'description': 'Filter coffee', 'category': 'Food',
              'payment_method': 'UPI', 'date': self.day, **kw}
        return Expense.objects.create(user=self.user, **kw)

    def row(self, url):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse(url) + '?time_period=all')       # the seeded entry is dated yesterday, which the default "this month" hides on the 1st
        page.locator('[data-tx-open]').first.click()
        page.locator('#txSheet.show a:has-text("Add again")').click()
        return page

    def test_an_expense(self):
        self.expense()
        page = self.row('expense-list')
        page.wait_for_selector('#tmr-day-drawer.show:not(.showing) #tmr-add', state='visible')
        self.assertEqual(page.locator('#txSheet.show').count(), 0)
        page.click('#tmr-add')
        page.wait_for_selector('#dayd-done-title', state='visible')          # ("Today is filled": the first entry of the day)
        new = Expense.objects.filter(user=self.user).latest('id')
        self.assertEqual((new.amount, new.description, new.category, new.payment_method, new.date),
                         (Decimal('42.50'), 'Filter coffee', 'Food', 'UPI', timezone.localdate()))

    def test_an_income_and_a_move(self):
        Income.objects.create(user=self.user, amount=5000, currency='₹', account=self.bank, source_type='Salary', description='May', date=self.day)
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.cash, amount=300, description='ATM', date=self.day)
        for url, model, wanted in (('income-list', Income, 'May'), ('transfer-list', Transfer, 'ATM')):
            page = self.row(url)
            add = page.locator('#tmr-money-sheet.show:not(.showing) [data-kind]:not([hidden]) [data-add]')
            add.wait_for(state='visible')
            with page.expect_navigation():
                add.click()
            first, second = model.objects.filter(user=self.user).order_by('id')
            self.assertEqual((second.amount, second.description, second.date), (first.amount, wanted, timezone.localdate()))

    def test_the_page_opens_when_the_sheet_cannot(self):
        self.expense()
        page = self.new_page(self.user, phone=True)
        page.route('**' + reverse('day-check-drawer'), lambda route: route.abort())
        self.open(page, reverse('expense-list') + '?time_period=all')       # see row(): yesterday's entry is outside the default "this month" on the 1st
        page.locator('[data-tx-open]').first.click()
        page.locator('#txSheet.show a:has-text("Add again")').click()
        page.wait_for_url('**/expenses/add/?again=**')
        page.wait_for_selector('#tmr-add', state='visible')

    def test_editing_keeps_the_payment_method_possible(self):
        e = self.expense()
        for phone in (True, False):
            page = self.new_page(self.user, phone=phone)
            self.open(page, reverse('expense-edit', args=[e.uuid]))
            off = 'els => els.filter(e => e.getAttribute("aria-disabled") === "true").map(e => e.dataset.value)'
            self.assertEqual(page.eval_on_selector_all('.payment-method-item', off), ['Credit Card'])
            change = "([id, v]) => { const s = document.getElementById(id); s.value = v; s.dispatchEvent(new Event('change', {bubbles: true})); }"
            page.evaluate(change, ['id_account', str(self.card.pk)])
            self.assertEqual(page.input_value('#id_payment_method'), 'UPI')          # (a card can pay by UPI)
            self.assertEqual(page.eval_on_selector_all('.payment-method-item', off), ['Cash', 'Debit Card', 'NetBanking'])
            page.evaluate(change, ['id_account', str(self.cash.pk)])
            self.assertEqual(page.input_value('#id_payment_method'), 'Cash')
            page.locator('.payment-method-item[data-value="UPI"]').click(force=True)
            self.assertEqual(page.input_value('#id_payment_method'), 'Cash')

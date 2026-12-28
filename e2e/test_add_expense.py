"""Adding an expense the way a person does: type it, check it, add it, find it in the list."""
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user


class AddExpenseTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('spender')
        self.account = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 25000)

    def type_it(self, page, text):
        """Open the form, type the entry, let the app read it, and make sure a category is chosen."""
        self.open(page, reverse('expense-create'))
        page.fill('#tmr-quick-input', text)
        page.click('#tmr-go')
        page.wait_for_selector('#tmr-add', state='visible')
        if not page.input_value('#tmr-category'):        # (the app picks one when it can; otherwise the person does)
            self.set_select(page, '#tmr-category', 'Food')

    def expenses(self):
        from expenses.models import Expense
        return Expense.objects.filter(user=self.user)

    def test_a_typed_expense_is_saved_and_shows_in_the_list_and_on_the_account(self):
        from expenses.models import Account
        page = self.new_page(self.user)
        self.type_it(page, 'tea 40')
        page.click('#tmr-add')
        page.wait_for_url('**/expenses/')                         # saving takes the person to the list
        expense = self.expenses().get()
        self.assertEqual((expense.amount, expense.account_id), (Decimal('40.00'), self.account.pk))
        self.assertEqual(Account.objects.get(pk=self.account.pk).balance, Decimal('24960.00'))
        self.assertIn('Tea', page.inner_text('body'))

    def test_it_also_works_on_a_phone(self):
        page = self.new_page(self.user, phone=True)
        self.type_it(page, 'auto 120')
        page.click('#tmr-add')
        page.wait_for_url('**/expenses/')
        self.assertEqual(self.expenses().filter(amount=Decimal('120')).count(), 1)
        self.assertIn('Auto', page.inner_text('body'))

    def test_add_another_keeps_the_form_and_the_expense_can_be_undone(self):
        page = self.new_page(self.user)
        self.type_it(page, 'snack 60')
        page.click('#tmr-add-another')
        undo = page.locator('.tmr-toast__btn', has_text='Undo')   # the confirmation toast's Undo button
        undo.wait_for()
        self.assertEqual(self.expenses().count(), 1)
        undo.click()
        self.wait_until(lambda: self.expenses().count() == 0, 'the expense was not taken back')

    def test_the_category_chosen_stays_on_screen_until_the_page_has_gone(self):
        page = self.new_page(self.user, phone=True)
        self.type_it(page, 'tea 40')
        names = page.evaluate("[...document.querySelector('#tmr-category').options].map(o => o.value)")
        chosen = [name for name in names if name != '__create__'][1]             # (the first is what an emptied list would show)
        self.set_select(page, '#tmr-category', chosen)
        page.evaluate("""() => addEventListener('pagehide', () => sessionStorage.setItem('lastSeen',
            document.querySelector('[data-field="category"] .searchable-select-btn').textContent.trim()))""")
        page.click('#tmr-add')
        page.wait_for_url('**/expenses/')
        self.assertEqual(page.evaluate("sessionStorage.getItem('lastSeen')"), chosen)
        self.assertEqual(self.expenses().get().category, chosen)


class AccountAndPaymentTests(E2ETestCase):
    """The account and the payment method agree: "UPI" used to be saved from the cash wallet when that was the last account used."""
    def setUp(self):
        super().setUp()
        self.user = make_user('payer')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 25000)
        self.wallet = make_account(self.user, 'Pocket Cash', 'CASH_WALLET', 2000)
        self.card = make_account(self.user, 'Visa Card', 'CREDIT_CARD', -500)

    def spent(self, account, method, description='Earlier thing'):
        from expenses.models import Expense
        return Expense.objects.create(user=self.user, date=timezone.localdate(), amount=10, description=description,
                                      category='Food', account=account, payment_method=method)

    def read(self, page, text):
        self.open(page, reverse('expense-create'))
        page.wait_for_function("document.querySelectorAll('#tmr-account option').length === 3")
        page.fill('#tmr-quick-input', text)
        page.click('#tmr-go')
        page.wait_for_selector('#tmr-add', state='visible')

    def now(self, page):
        return (page.evaluate("document.querySelector('#tmr-account').selectedOptions[0].dataset.short"),
                page.evaluate("document.querySelector('[name=tmr-pay]:checked').value"))

    def pay(self, page, method):
        page.click(f'label.tmr-sel:has(input[value="{method}"])')

    def test_what_was_typed_decides(self):
        self.spent(self.wallet, 'UPI')                  # an odd one from before, and the last account used
        page = self.new_page(self.user)
        for text, expected in (('tea 40', ('Pocket Cash', 'Cash')),
                               ('tea 40 upi', ('HDFC Savings', 'UPI')),
                               ('tea 40 credit card', ('Visa Card', 'Credit Card')),
                               ('tea 40 visa card', ('Visa Card', 'Credit Card')),
                               ('tea 40 hdfc', ('HDFC Savings', 'UPI'))):
            with self.subTest(text=text):
                self.read(page, text)
                self.assertEqual(self.now(page), expected)

    def test_choosing_one_sets_the_other(self):
        self.spent(self.bank, 'NetBanking')
        page = self.new_page(self.user, phone=True)
        self.read(page, 'tea 40')
        self.assertEqual(self.now(page), ('HDFC Savings', 'NetBanking'))
        self.pay(page, 'Cash')
        self.assertEqual(self.now(page), ('Pocket Cash', 'Cash'))
        self.pay(page, 'Credit Card')
        self.assertEqual(self.now(page), ('Visa Card', 'Credit Card'))
        self.set_select(page, '#tmr-account', str(self.wallet.pk))
        self.assertEqual(self.now(page), ('Pocket Cash', 'Cash'))
        self.set_select(page, '#tmr-account', str(self.bank.pk))
        self.assertEqual(self.now(page), ('HDFC Savings', 'NetBanking'))      # (as that account was last paid from)
        self.pay(page, 'Cash')                                                # both chosen by the person: left alone
        self.assertEqual(self.now(page), ('HDFC Savings', 'Cash'))

    def test_a_usual_kept_with_the_wrong_method_is_put_right_and_saved(self):
        from expenses.models import Expense
        for _ in range(2):
            self.spent(self.wallet, 'UPI', 'Evening chai')
        page = self.new_page(self.user)
        self.open(page, reverse('expense-create'))
        page.locator('.tmr-uchip', has_text='Evening chai').click()
        page.wait_for_selector('#tmr-add', state='visible')
        self.assertEqual(self.now(page), ('Pocket Cash', 'Cash'))
        page.click('#tmr-add')
        page.wait_for_url('**/expenses/')
        saved = Expense.objects.filter(user=self.user).latest('created_at')
        self.assertEqual((saved.account_id, saved.payment_method), (self.wallet.pk, 'Cash'))

    def test_without_a_wallet_cash_stays_on_the_bank_account(self):
        from expenses.models import Account
        Account.objects.filter(pk=self.wallet.pk).delete()
        self.spent(self.bank, 'UPI')
        page = self.new_page(self.user)
        self.open(page, reverse('expense-create'))
        page.fill('#tmr-quick-input', 'tea 40 cash')
        page.click('#tmr-go')
        page.wait_for_selector('#tmr-add', state='visible')
        self.assertEqual(self.now(page), ('HDFC Savings', 'Cash'))

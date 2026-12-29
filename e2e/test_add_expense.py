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
        if page.locator('[data-row="category"] .is-unsure').count():    # (the app picks one when it can; otherwise the person does)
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
            document.querySelector('[data-row="category"] [data-value]').textContent.trim()))""")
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
        page.click('[data-row="payment"]')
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

    def test_a_usual_whose_amount_varies_asks_for_the_amount(self):
        from expenses.models import Expense
        for amount in (812, 455):
            Expense.objects.create(user=self.user, date=timezone.localdate(), amount=amount, description='Weekly groceries', category='Food', account=self.bank, payment_method='UPI')
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('expense-create'))
        page.wait_for_selector('.tmr-uchip', state='visible')                                        # (nothing to be seen until theirs are known)
        self.assertEqual(page.locator('.tmr-uchip').all_inner_texts(), ['Weekly groceries'])        # their own only, no examples
        self.assertEqual(page.inner_text('#tmr-usual-label').strip(), 'Your usual')
        page.click('.tmr-uchip')
        page.wait_for_selector('#tmr-amount', state='visible')
        page.fill('#tmr-amount', '640')
        page.press('#tmr-amount', 'Enter')
        page.click('#tmr-add')
        page.wait_for_url('**/expenses/')
        saved = Expense.objects.filter(user=self.user).latest('created_at')
        self.assertEqual((saved.amount, saved.description, saved.account_id, saved.payment_method), (640, 'Weekly groceries', self.bank.pk, 'UPI'))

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


class SummaryTests(E2ETestCase):
    """After the text is read the details are a summary: a line each, which opens its choices."""
    def setUp(self):
        super().setUp()
        from expenses.models import Category
        self.user = make_user('checker')
        for name in ('Food', 'Transport'):
            Category.objects.get_or_create(user=self.user, name=name)
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 25000)
        self.card = make_account(self.user, 'Visa Card', 'CREDIT_CARD', -500)

    def read(self, text, **kwargs):
        page = self.new_page(self.user, **kwargs)
        self.open(page, reverse('expense-create'))
        page.fill('#tmr-quick-input', text)
        page.click('#tmr-go')
        page.wait_for_selector('#tmr-sum', state='visible')
        return page

    def value(self, page, row):
        return ' '.join(page.inner_text(f'[data-row="{row}"] [data-value]').split())

    def saved(self):
        from expenses.models import Expense
        return Expense.objects.get(user=self.user)

    def add(self, page):
        page.click('#tmr-add')
        page.wait_for_url('**/expenses/')
        return self.saved()

    def test_the_category_and_the_payment_method_have_a_small_icon_and_the_lines_stay_evenly_apart(self):
        from expenses.models import Category
        Category.objects.update_or_create(user=self.user, name='Transport', defaults={'icon': 'bi-fuel-pump'})
        page = self.read('petrol 500 upi', phone=True)
        lines = page.evaluate("""root => [...document.querySelectorAll(root + ' [data-row]')].map(line => {
            const value = line.querySelector('[data-value]'), icon = value.querySelector('.bi');
            return [line.dataset.row, icon ? icon.className : '', Math.round(line.getBoundingClientRect().height),
                    !icon || getComputedStyle(icon).fontSize === getComputedStyle(value).fontSize]; })""", '#tmr-grid')
        self.assertEqual({row: icon for row, icon, _height, _size in lines},
                         {'description': '', 'category': 'bi bi-fuel-pump', 'account': '', 'payment': 'bi bi-qr-code-scan', 'date': ''})
        self.assertEqual({height for _row, _icon, height, _size in lines}, {44})
        self.assertTrue(all(size for _row, _icon, _height, size in lines), 'an icon is not the size of the text beside it')
        page.click('[data-row="payment"]')
        page.click('#tmr-pay-group label:has-text("Cash")')
        page.wait_for_selector('[data-row="payment"] .bi-cash-stack')            # it follows the choice

    def test_with_two_credit_cards_it_asks_until_one_has_been_used(self):
        from datetime import date

        from expenses.models import Expense
        other = make_account(self.user, 'Amex Card', 'CREDIT_CARD', -100)
        page = self.read('shoes 900 credit card', phone=True)
        self.assertEqual(self.value(page, 'account'), 'Choose one')
        self.assertEqual(self.value(page, 'payment'), 'Credit Card')
        for account, method, day in ((other, 'Credit Card', 1), (self.bank, 'UPI', 2)):
            Expense.objects.create(user=self.user, date=date(2026, 1, day), amount=10, description='Old', category='Food',
                                   account=account, payment_method=method)
        page = self.read('shoes 900 credit card', phone=True)
        self.assertEqual(self.value(page, 'account'), 'Amex Card Last used')

    def test_what_was_read_is_shown_and_each_line_opens_its_choices(self):
        page = self.read('petrol 1500 yesterday credit card', phone=True)
        self.assertEqual((self.value(page, 'description'), page.inner_text('#tmr-sum-amount')), ('Petrol', '₹1,500'))
        self.assertEqual((self.value(page, 'account'), self.value(page, 'payment')), ('Visa Card', 'Credit Card'))
        self.assertTrue(self.value(page, 'date').startswith('Yesterday, '))
        self.assertFalse(page.is_visible('#tmr-amount'))
        page.click('[data-row="date"]')
        page.click('label.tmr-sel:has(input[value="today"])')
        self.assertTrue(self.value(page, 'date').startswith('Today, '))
        self.assertFalse(page.is_visible('#tmr-date-group'))                    # chosen: closed again
        page.click('[data-row="account"]')
        page.click('[data-field="account"] [data-pills] button:has-text("HDFC Savings")')
        self.assertEqual(self.value(page, 'account'), 'HDFC Savings')
        self.assertNotEqual(self.value(page, 'payment'), '')
        expense = self.add(page)
        self.assertEqual((expense.account_id, expense.date, expense.amount), (self.bank.pk, timezone.localdate(), Decimal('1500.00')))

    def test_what_the_app_is_not_sure_of_has_to_be_chosen(self):
        from expenses.models import Expense
        page = self.read('gift for ria 1500', phone=True)
        self.assertEqual(self.value(page, 'category'), 'Choose one')
        self.assertEqual(page.get_attribute('#tmr-add', 'aria-disabled'), 'true')
        page.click('[data-row="category"]')                                    # closed by the person, and Add tried anyway
        page.click('#tmr-add', force=True)
        self.assertTrue(page.is_visible('#tmr-category-msg'))
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 0)
        choice = page.locator('[data-field="category"] [data-pills] button').first
        name = choice.inner_text()
        choice.click()
        self.assertEqual(self.value(page, 'category'), name)
        self.assertIsNone(page.get_attribute('#tmr-add', 'aria-disabled'))
        self.assertFalse(page.is_visible('#tmr-category-msg'))
        self.assertEqual(self.add(page).category, name)

    def test_the_name_and_the_amount_can_be_put_right(self):
        page = self.read('tea 40')
        page.click('[data-row="description"]')
        page.fill('#tmr-description', 'Tea with Ria')
        page.press('#tmr-description', 'Enter')
        page.click('#tmr-sum-edit')
        page.fill('#tmr-amount', '405')
        page.press('#tmr-amount', 'Enter')
        self.assertEqual((self.value(page, 'description'), page.inner_text('#tmr-sum-amount')), ('Tea with Ria', '₹405'))
        self.assertFalse(page.is_visible('#tmr-amount') or page.is_visible('#tmr-description'))

    def test_without_an_amount_it_asks_for_one(self):
        page = self.read('tea')
        self.assertTrue(page.is_visible('#tmr-amount'))
        page.fill('#tmr-amount', '40')
        page.click('#tmr-sum-edit')
        self.assertEqual(page.inner_text('#tmr-sum-amount'), '₹40')

    def test_a_new_category_can_be_made_from_the_line(self):
        page = self.read('tea 40')
        if not page.is_visible('[data-field="category"] [data-pills]'):
            page.click('[data-row="category"]')
        page.click('[data-field="category"] [data-pills] button:has-text("More")')
        page.click('.searchable-select-item:has-text("Create category") >> visible=true')
        page.fill('#tmr-cat-name', 'Chai')
        page.click('#tmr-cat-save')
        page.wait_for_function("document.querySelector('[data-row=category] [data-value]').textContent === 'Chai'")
        self.assertFalse(page.is_visible('#tmr-cat-inline'))
        self.assertEqual(self.add(page).category, 'Chai')

    def test_reading_a_new_text_forgets_the_card_the_first_one_named(self):
        from expenses.models import Expense
        Expense.objects.create(user=self.user, date=timezone.localdate(), amount=10, description='Earlier', category='Food',
                               account=self.bank, payment_method='UPI')
        page = self.read('tea 40 credit card')
        self.assertEqual(self.value(page, 'account'), 'Visa Card')
        page.fill('#tmr-quick-input', 'coffee 50')
        page.click('#tmr-go')
        page.wait_for_function("document.querySelector('[data-row=description] [data-value]').textContent === 'Coffee'")
        self.assertEqual((self.value(page, 'account'), self.value(page, 'payment')), ('HDFC Savings Last used', 'UPI'))

    def again(self, page, text):
        page.fill('#tmr-quick-input', text)
        with page.expect_response('**/parse-expense/'):
            page.click('#tmr-go')
        page.wait_for_function("!document.querySelector('#tmr-go').disabled")

    def pick(self, page, row, name):
        if not page.is_visible(f'[data-field="{row}"] [data-pills]'):
            page.click(f'[data-row="{row}"]')
        page.click(f'[data-field="{row}"] [data-pills] button:has-text("{name}")')

    def test_correcting_the_text_keeps_what_was_chosen_except_what_it_says_anew(self):
        page = self.read('food 100')
        self.pick(page, 'category', 'Transport')
        self.pick(page, 'account', 'Visa Card')
        page.click('#tmr-sum-edit')
        page.fill('#tmr-amount', '5')
        self.again(page, 'food 110')
        self.assertEqual((page.inner_text('#tmr-sum-amount'), self.value(page, 'category'), self.value(page, 'account')),
                         ('₹110', 'Transport', 'Visa Card'))
        self.again(page, 'food 110 hdfc savings')
        self.assertEqual((self.value(page, 'category'), self.value(page, 'account')), ('Transport', 'HDFC Savings'))

    def test_with_several_numbers_it_asks_to_check_the_amount(self):
        page = self.read('2 coffee 180 and 3 samosa 60')
        self.assertEqual(page.inner_text('#tmr-b-notice'), 'Please check: Amount.')
        page.fill('#tmr-amount', '240.5')
        page.press('#tmr-amount', 'Enter')
        self.assertEqual(page.inner_text('#tmr-sum-amount'), '₹240.50')
        self.assertFalse(page.is_visible('#tmr-b-notice'))

    def test_without_an_account_it_offers_to_add_one(self):
        from expenses.models import Account
        Account.objects.filter(user=self.user).delete()
        page = self.read('food 40', phone=True)
        self.assertEqual(self.value(page, 'account'), 'Choose one')
        if not page.is_visible('[data-field="account"] [data-pills]'):
            page.click('[data-row="account"]')
        page.click('[data-field="account"] [data-pills] a')
        page.wait_for_url(f"**{reverse('account-create')}")

    def test_when_saving_fails_the_line_that_is_wrong_opens(self):
        from expenses.models import Account
        page = self.read('food 40 visa card')
        Account.objects.filter(pk=self.card.pk).delete()
        page.click('#tmr-add')
        page.wait_for_selector('#tmr-b-error', state='visible')
        self.assertTrue(page.is_visible('[data-field="account"] [data-pills]') and page.is_visible('#tmr-account-msg'))
        self.pick(page, 'account', 'HDFC Savings')
        self.assertEqual(self.add(page).account_id, self.bank.pk)

    def test_the_whole_list_of_accounts_opens_on_the_screen_in_the_sheet(self):
        for number in range(6):
            make_account(self.user, f'Another account with quite a long name, number {number}', 'SAVINGS_ACCOUNT', 10)
        page = self.new_page(self.user, phone=True)
        self.open(page, '/')
        page.click('#global-fab')
        page.click('#addActionsSheet.show [data-day-drawer]')
        page.wait_for_selector('.dayd #tmr-go', state='visible')
        page.fill('#tmr-quick-input', 'food 40')
        page.click('#tmr-go')
        page.wait_for_selector('#tmr-sum', state='visible')
        page.click('#tmr-composer [data-row="account"]')
        self.assertTrue(page.evaluate("""() => { const box = document.querySelector('#tmr-composer [data-field=account]').getBoundingClientRect();
            return [...document.querySelectorAll('#tmr-composer [data-field=account] [data-pills] > *')].every(p => p.getBoundingClientRect().right <= box.right + 1) }"""))
        page.click('#tmr-composer [data-field="account"] [data-pills] button:has-text("All accounts")')
        bottom = "document.querySelector('#tmr-composer [data-field=account] .searchable-select-dropdown').getBoundingClientRect().bottom"
        self.wait_until(lambda: 0 < page.evaluate(bottom) <= page.viewport_size['height'], 'the list runs off the screen')

    def test_entering_it_by_hand_keeps_the_whole_form(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('expense-create'))
        page.click('#tmr-manual')
        page.wait_for_selector('#tmr-amount', state='visible')
        self.assertTrue(page.is_visible('#tmr-date-group') and page.is_visible('#tmr-pay-group'))
        self.assertFalse(page.is_visible('#tmr-sum') or page.is_visible('[data-row="category"]'))

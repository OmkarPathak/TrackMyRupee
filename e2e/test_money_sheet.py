"""Add income and Move Money: type one line, check the summary, save. Phone sheet and desktop dialog."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Income, RecurringTransaction, Transfer

FORM = '#tmr-money-sheet [data-kind]:not([hidden]) '


class MoneySheetTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('mover')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 25000)
        self.cash = make_account(self.user, 'Pocket Cash', 'CASH_WALLET', 500)
        self.card = make_account(self.user, 'Visa Card', 'CREDIT_CARD', -900)

    def sheet(self, kind, phone=True):
        """From the menu a person would use: "+" on a phone, Add on a wide screen."""
        page = self.new_page(self.user, phone=phone)
        self.open(page, reverse('income-list'))
        self.menu(page, kind, phone)
        return page

    def menu(self, page, kind, phone=True):
        if phone:
            page.click('[data-bs-target="#addActionsSheet"]')
            page.click(f'#addActionsSheet.show [data-money-sheet="{kind}"]')
        else:
            page.click('.navbar .dropdown-toggle:has-text("Add"), header .dropdown-toggle:has-text("Add")')
            page.click(f'.dropdown-menu.show [data-money-sheet="{kind}"]')
        page.wait_for_selector('#tmr-money-sheet.show:not(.showing)')
        page.wait_for_selector(FORM + '[data-usual-box]:not([hidden]) button' if kind == 'income' else FORM + '[data-line]')

    def read(self, page, text):
        page.fill(FORM + '[data-line]', text)
        page.click(FORM + '[data-go]', timeout=4000)               # (nothing lies over the sheet)
        page.wait_for_selector(FORM + '[data-step="check"]', state='visible')

    def value(self, page, row):
        return ' '.join(page.inner_text(FORM + f'[data-row="{row}"] [data-value]').split())

    def choose(self, page, row, text):
        if page.get_attribute(FORM + f'[data-row="{row}"]', 'aria-expanded') != 'true':
            page.click(FORM + f'[data-row="{row}"]')
        page.click(FORM + f'[data-field="{row}"] [data-pills] button:text-is("{text}")')

    def save(self, page):
        with page.expect_navigation():
            page.click(FORM + '[data-add]')
        page.wait_for_selector('.tmr-toast')
        return page.inner_text('.tmr-toast .tmr-toast__msg')

    def test_income_asks_only_for_what_it_cannot_tell(self):
        page = self.sheet('income')
        self.read(page, 'from amit 5000 yesterday in hdfc')
        self.assertEqual(self.value(page, 'source'), 'Choose one')
        self.assertEqual(page.get_attribute(FORM + '[data-add]', 'aria-disabled'), 'true')
        self.choose(page, 'source', 'Business')
        self.assertEqual([self.value(page, row) for row in ('description', 'source', 'account', 'repeats')], ['From amit', 'Business', 'HDFC Savings', 'No'])
        self.assertIn('5,000', self.save(page))
        income = Income.objects.get(user=self.user)
        self.assertEqual((income.amount, income.source_type, income.account, income.date), (5000, 'Business', self.bank, timezone.localdate() - timedelta(days=1)))
        page.click('.tmr-toast button')
        page.wait_for_selector('.tmr-toast:has-text("Income removed.")')
        self.assertFalse(Income.objects.filter(user=self.user).exists())

    def test_the_source_has_a_small_icon_and_the_lines_stay_evenly_apart(self):
        Income.objects.create(user=self.user, date=timezone.localdate() - timedelta(days=9), amount=10, description='Old', source_type='Other', account=self.bank)
        page = self.sheet('income')
        self.read(page, 'salary 20000')
        self.assertIn('Last used', self.value(page, 'account'))                  # (a second, smaller line of text)
        lines = page.evaluate("""root => [...document.querySelectorAll(root + ' [data-row]')].map(line => {
            const value = line.querySelector('[data-value]'), icon = value.querySelector('.bi');
            return [line.dataset.row, icon ? icon.className : '', Math.round(line.getBoundingClientRect().height),
                    !icon || getComputedStyle(icon).fontSize === getComputedStyle(value).fontSize]; })""", FORM.strip())
        self.assertEqual([(row, icon) for row, icon, _height, _size in lines if icon], [('source', 'bi bi-briefcase')])
        self.assertEqual({height for _row, _icon, height, _size in lines}, {44})
        self.assertTrue(all(size for _row, _icon, _height, size in lines), 'an icon is not the size of the text beside it')

    def test_save_and_add_another(self):
        page = self.sheet('income')
        self.read(page, 'salary 20000 today in hdfc')                    # today, so it stays inside the list's default "this month"
        page.dblclick(FORM + '[data-another]')
        page.wait_for_selector(FORM + '[data-added]:has-text("20,000")')
        page.wait_for_selector(FORM + '[data-step="type"]', state='visible')
        self.assertEqual(page.input_value(FORM + '[data-line]'), '')
        self.assertEqual(Income.objects.filter(user=self.user).count(), 1)
        self.read(page, 'cashback 50')
        self.assertIn('Today', self.value(page, 'date'))                 # the next one is usually from the same day
        page.click(FORM + '[data-another]')
        page.wait_for_selector(FORM + '[data-added]:has-text("₹50")')
        page.click(FORM + '[data-added-undo]')
        page.wait_for_selector(FORM + '[data-added]:has-text("20,000")')
        self.assertEqual(list(Income.objects.filter(user=self.user).values_list('description', flat=True)), ['Salary'])
        page.wait_for_selector(FORM + '[data-step="type"]', state='visible')
        with page.expect_navigation():                                    # the list behind is drawn again
            page.click(FORM + '[data-step="type"] [data-cancel]')
        self.assertIn('20,000', page.inner_text('main'))

    def test_an_income_that_repeats(self):
        page = self.sheet('income', phone=False)
        self.read(page, 'salary 20000 every month')
        self.assertEqual(self.value(page, 'repeats'), 'Monthly')
        self.choose(page, 'account', 'HDFC Savings')
        self.save(page)
        self.assertEqual(RecurringTransaction.objects.get(user=self.user).frequency, 'MONTHLY')

    def test_a_lost_answer_does_not_save_twice(self):
        page = self.sheet('income')
        self.read(page, 'salary 700 in hdfc')

        def lost(route):
            route.fetch()
            route.abort()
        page.route('**/save/', lost)
        page.click(FORM + '[data-add]')
        page.wait_for_selector(FORM + '[data-error]', state='visible')
        page.unroute('**/save/')
        with page.expect_navigation():
            page.click(FORM + '[data-retry]')
        self.assertEqual(Income.objects.filter(user=self.user).count(), 1)

    def test_money_is_moved(self):
        page = self.sheet('move')
        self.read(page, '2000 hdfc to cash')
        self.assertEqual(self.value(page, 'from'), 'HDFC Savings ₹25,000 now, ₹23,000 after')
        self.assertEqual(self.value(page, 'to'), 'Pocket Cash ₹500 now, ₹2,500 after')
        self.assertEqual(page.inner_text(FORM + '[data-add]'), 'Move ₹2,000')
        self.assertEqual(self.save(page), 'Moved ₹2,000 from HDFC Savings to Pocket Cash')
        self.menu(page, 'move')
        page.click(FORM + '[data-usual] button')                          # the same pair again: only the amount is missing
        page.fill(FORM + '[data-amount]', '100')
        page.press(FORM + '[data-amount]', 'Enter')
        self.save(page)
        self.assertEqual(list(Transfer.objects.filter(user=self.user).order_by('id').values_list('amount', flat=True)), [2000, 100])

    def test_too_little_money_can_be_put_right(self):
        page = self.sheet('move', phone=False)
        self.read(page, '9000 cash to hdfc')
        if self.value(page, 'to') == 'Choose one':
            self.choose(page, 'to', 'HDFC Savings')
        page.click(FORM + '[data-add]')
        page.wait_for_selector(FORM + '[data-field="amount"] [data-msg]:has-text("has only ₹500")')
        page.fill(FORM + '[data-amount]', '400')
        page.press(FORM + '[data-amount]', 'Enter')
        self.save(page)
        self.assertEqual(Transfer.objects.get(user=self.user).amount, 400)

    def test_choosing_the_other_side_swaps_the_two(self):
        page = self.sheet('move')
        self.read(page, '200 hdfc to cash')
        self.choose(page, 'to', 'HDFC Savings')
        self.assertTrue(self.value(page, 'from').startswith('Pocket Cash'))
        self.assertTrue(self.value(page, 'to').startswith('HDFC Savings'))

    def test_entering_the_details_by_hand_stays_in_the_sheet(self):
        for kind in ('income', 'move'):
            page = self.sheet(kind)
            page.click(FORM + '[data-manual]')
            page.wait_for_selector(FORM + '[data-step="check"]', state='visible')
            page.keyboard.type('750')                                    # the amount is ready to be typed
            if kind == 'income':
                page.press(FORM + '[data-amount]', 'Enter')
                self.choose(page, 'source', 'Salary')
                self.choose(page, 'account', 'HDFC Savings')
            else:
                self.choose(page, 'from', 'HDFC Savings')
                self.assertTrue(self.value(page, 'from').startswith('HDFC Savings'))
                self.choose(page, 'to', 'Pocket Cash')
            self.save(page)
        self.assertEqual([m.objects.get(user=self.user).amount for m in (Income, Transfer)], [750, 750])

    def test_what_was_typed_is_read_before_it_is_entered_by_hand(self):
        page = self.sheet('move')
        page.fill(FORM + '[data-line]', '300 hdfc to cash')
        page.click(FORM + '[data-manual]')
        page.wait_for_selector(FORM + '[data-step="check"]', state='visible')
        self.assertEqual(page.inner_text(FORM + '[data-add]'), 'Move ₹300')

    def test_a_line_that_cannot_be_read_does_not_stop_entering_by_hand(self):
        page = self.sheet('move')
        page.route('**/parse/', lambda route: route.abort())
        page.fill(FORM + '[data-line]', 'to pocket')
        page.click(FORM + '[data-manual]')
        page.wait_for_selector(FORM + '[data-error]', state='visible')
        page.click(FORM + '[data-manual]')
        page.wait_for_selector(FORM + '[data-step="check"]', state='visible')
        self.assertIn('to pocket', self.value(page, 'description'))

    def test_the_full_form_gets_what_was_typed(self):
        page = self.sheet('move')
        self.read(page, '300 hdfc to cash')
        page.evaluate("""s => document.querySelector(s).click()""", FORM + '[data-full]')      # ("Choose funds", for an account with funds)
        page.wait_for_url('**/transfers/add/**')
        self.assertEqual(page.input_value('#id_amount').replace(',', ''), '300.00')
        self.assertEqual(page.eval_on_selector('#id_to_account', 'e => e.value'), str(self.cash.pk))

    def test_the_link_still_works_when_the_sheet_cannot_be_loaded(self):
        page = self.new_page(self.user, phone=True)
        page.route('**/money-sheet/', lambda route: route.abort())
        self.open(page, reverse('income-list'))
        page.click('[data-bs-target="#addActionsSheet"]')
        page.click('#addActionsSheet.show [data-money-sheet="income"]')
        page.wait_for_url('**/income/add/**')

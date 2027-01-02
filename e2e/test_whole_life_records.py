"""The entries themselves, changed in every way the app offers after they were made: see test_whole_life.py for how these journeys work.

Whatever is corrected, turned into something else, deleted or brought in twice, the balances must be what the test's own books say.
"""

from dateutil.relativedelta import relativedelta
from django.db.models import Sum
from django.urls import reverse

from e2e import test_guided_setup
from e2e.test_voice_and_paste import FAKE_SPEECH
from e2e.test_whole_life import SHEET, D, Person
from expenses.models import (
    CapitalEvent,
    Category,
    Expense,
    FinancialFlow,
    GoalContribution,
    Holding,
    Income,
    LoanDisbursement,
    LoanRepayment,
    RecurringTransaction,
    Transfer,
)


class RecordsTests(Person):
    STEPS = ('one_thing_into_another', 'the_usual_by_voice_and_pasted', 'a_messy_statement', 'a_very_long_statement', 'a_category_in_use',
             'a_budget_changed_and_removed', 'found_again', 'loan_records_taken_back', 'shares_corrected_and_sold', 'an_account_with_entries',
             'every_guided_setup')

    def test_records_corrected(self):
        self.settle_in('PRO', HDFC_Bank=900000, Old_Bank=8000)
        self.new_account('CASH_WALLET', 'Pocket Cash', balance='500')
        self.live()

    # -- 1. Entries ----------------------------------------------------------------
    def one_thing_into_another(self):
        page = self.page
        self.add_expense('broadband 666', 666, category='Bills')
        self.row_menu('Broadband', 'expense-list').locator('a[data-make-recurring]').click()
        page.click('#nextBtn')
        page.click('#nextBtn')
        self.submit()
        schedule = self.mine(RecurringTransaction).get()
        self.assertEqual((schedule.amount, schedule.category, schedule.start_date), (D(666), 'Bills', self.today + relativedelta(months=1)))
        self.go('home')
        self.assertEqual(self.mine(Expense, amount=666).count(), 1)         # the next one is a month away
        self.check_books()

        sofa = self.add_expense('sofa 4000', 4000, category='Shopping')
        with self.worth(0):                                          # a big purchase, and back again: the same money both ways
            button = self.row_menu('Sofa', 'expense-list').locator('.btn-convert-capital')
            with page.expect_navigation():
                button.click()
            self.wait_until(lambda: self.mine(CapitalEvent, amount=4000).exists(), 'it did not become a big purchase')
            self.assertFalse(self.mine(Expense, pk=sofa.pk, is_deleted=False).exists())
            self.check_books()
            button = self.row_menu('4,000', 'capital-event-list').locator('form[action*="convert-to-expense"] button')
            with page.expect_navigation():
                button.click()
            self.wait_until(lambda: not self.mine(CapitalEvent, amount=4000).exists(), 'it did not become an expense again')
        self.assertEqual(self.mine(Expense, amount=4000).count(), 1)

    def the_usual_by_voice_and_pasted(self):
        page = self.page
        for _ in range(2):
            self.add_expense('evening chai 20 pocket cash', 20, account='Pocket Cash')
        self.go('expense-create')                                    # what they buy often is one tap away
        page.locator('.tmr-uchip', has_text='Evening chai').click()
        page.wait_for_selector('#tmr-add', state='visible')
        page.click('#tmr-add')
        page.wait_for_url('**/expenses/')
        self.books['Pocket Cash'] -= 20
        self.check_books()

        self.allow_clipboard(page)
        page.evaluate(FAKE_SPEECH)
        self.sheet_line('income', lambda: (page.evaluate("window.heard = {text: 'Freelance 4,500.'}"), page.click(SHEET + '[data-mic]')))
        self.books[self.bank] += 4500
        self.sheet_line('income', lambda: (page.evaluate("navigator.clipboard.writeText('freelance\\n 1250')"), page.click(SHEET + '[data-paste]')))
        self.books[self.bank] += 1250

    def sheet_line(self, kind, enter):
        """Add income with a line that is not typed."""
        page = self.page
        if not page.url.endswith(reverse('income-list')):
            self.go('income-list')
            page.evaluate(FAKE_SPEECH)
        self.open_sheet(kind)
        enter()
        page.wait_for_selector(SHEET + '[data-step="check"]', state='visible')
        if 'Choose' in page.inner_text(SHEET + '[data-row="source"] [data-value]'):
            self.choose('source', 'Freelance / Consulting')
        self.choose('account', self.bank)
        self.save_sheet()

    # -- 2. Statements -----------------------------------------------------------------
    def bring_in(self, *rows):
        """Import a statement and return the names of what was saved."""
        before = set(self.mine(Expense).values_list('pk', flat=True))
        self.import_statement(*rows)
        button = self.import_button
        if not button.count() or button.is_disabled():
            return []
        with self.page.expect_navigation(timeout=60000):
            button.click()
        self.wait_until(lambda: self.mine(Expense).count() > len(before), 'nothing was imported', seconds=30)
        return sorted(self.mine(Expense).exclude(pk__in=before).values_list('description', flat=True))

    def a_messy_statement(self):
        """One row is already there, one comes twice, three make no sense, and one is money coming back."""
        rows = ((self.today, 'Broadband', '666'), (self.ago(3), 'Zomato', '"1,450.50"'), (self.ago(3), 'Zomato', '"1,450.50"'), (self.ago(4), 'Uber', '₹230'),
                (self.ago(5), 'Nothing', ''), ('someday', 'No date', '90'), (self.ago(5), 'Words', 'many'), (self.ago(6), 'Refund', '-99'))
        saved = self.bring_in(*rows)
        self.assertEqual(sorted(set(saved)), ['Uber', 'Zomato'])
        self.books[self.bank] -= D('1450.50') * saved.count('Zomato') + 230
        self.check_books()
        self.assertEqual(self.bring_in(*rows), [])                   # the same file again brings nothing

    def a_very_long_statement(self):
        count = 1000
        saved = self.bring_in(*((self.ago(n // 9), f'Shop {n}', n + 1) for n in range(count)))
        self.assertEqual(len(saved), count)
        self.books[self.bank] -= sum(range(1, count + 1))
        self.check_books()

    # -- 3. Categories and budgets ----------------------------------------------------------
    def a_category_in_use(self):
        """The category goes; what was spent under it stays, and so does its money."""
        before = self.mine(Expense, category='Shopping').aggregate(n=Sum('amount'))['n']
        self.edit('category-delete', self.mine(Category).get(name='Shopping'))
        self.confirm_delete()
        self.assertFalse(self.mine(Category, name='Shopping').exists())
        self.assertEqual(self.mine(Expense, category='Shopping').aggregate(n=Sum('amount'))['n'], before)
        self.edit('category-edit', self.mine(Category).get(name='Bills'))      # and a new name reaches the old entries
        self.fill(name='House bills')
        self.submit()
        self.assertEqual(self.mine(Expense).get(description='Broadband').category, 'House bills')
        self.assertEqual(self.mine(RecurringTransaction).get().category, 'House bills')

    def a_budget_changed_and_removed(self):
        page = self.page
        self.set_budget('Travel', 3000)
        self.go('budget')
        for limit in ('4500', None):
            edit = page.locator('[data-bdx-cat][data-name="Travel"] [data-bdx-edit]').first
            if not edit.is_visible():                                # nothing spent yet: folded away
                page.click('button:has-text("more untouched")')
            edit.click()
            page.wait_for_selector('#bdx-sheet.show')
            if limit:
                page.fill('#bdx-amount', limit)
                page.click('#bdx-save')
            else:
                page.click('#bdx-remove')
            page.wait_for_selector('#bdx-sheet', state='hidden')
            self.wait_until(lambda: self.budget_of('Travel')['limit'] == (limit and float(limit)), f'the limit is not {limit}')

    # -- 4. Finding things ---------------------------------------------------------------------
    def found_again(self):
        page = self.page
        row = '.tx-row' if self.phone else 'tbody tr'
        self.go('expense-list', '?time_period=all')
        for order, sort in (('amount_desc', '-amount'), ('amount_asc', 'amount')):
            if self.phone:                                           # (the order is chosen in the filters)
                self.go('expense-list', f'?time_period=all&sort={order}')
            else:
                page.click('#tmr-sort-dropdown-btn')
                page.click(f'[data-sort-key="{order}"]')
                page.wait_for_url(f'**sort={order}**')
            edge = self.mine(Expense).order_by(sort).first()
            page.wait_for_function('([row, text]) => document.querySelector(row).innerText.includes(text)', arg=[row, edge.description])
        self.go('expense-list', '?time_period=all&category=House+bills')
        self.assertEqual(page.locator(row, has_text='Broadband').count(), 1)
        self.assertEqual(page.locator(row, has_text='Shop').count(), 0)

        self.go('calendar')
        page.click(f'.cal-cell[data-date="{self.today.isoformat()}"]')
        page.wait_for_selector('#cal-day-panel:has-text("Broadband")')
        self.assertIn('Sofa', page.inner_text('#cal-day-panel'))
        self.assertNotIn('Uber', page.inner_text('#cal-day-panel'))  # that was four days ago

    # -- 5. Loans ---------------------------------------------------------------------------------
    def loan_records_taken_back(self):
        """What was recorded on a loan is deleted: the debt and the bank are as they were."""
        page, bank = self.page, self.account(self.bank)
        self.add_loan('Car Loan', 120000, 'CAR')
        worth, held = self.net_worth(), self.books[self.bank]
        loan = self.loan('Car Loan')
        self.edit('loan-detail', loan)
        self.window('repaymentModal', amount=20000, from_account=bank.pk, date=self.today)
        self.books[self.bank] -= 20000
        self.check_books()
        self.assertEqual(self.loan('Car Loan').remaining_principal, 120000 - 19100)          # (900 of it is a month of 9%)
        self.edit('loan-detail', loan)
        page.click('#tab-history-btn')
        page.wait_for_selector('#tab-history-pane [data-bs-target="#deleteModal"]', state='attached')
        self.delete_from(reverse('loan-repayment-delete', args=[loan.repayments.get().uuid]))
        self.books[self.bank] = held
        self.check_books()

        self.edit('loan-detail', loan)
        self.window('topupModal', amount=30000, received_account=bank.pk)
        self.books[self.bank] += 30000
        self.check_books()
        self.assertEqual(self.loan('Car Loan').remaining_principal, 150000)
        self.edit('loan-detail', loan)
        self.delete_from(reverse('loan-topup-delete', args=[loan.topups.get().uuid]))
        self.books[self.bank] = held
        self.check_books()

        early = self.big_purchase('loan_prepayment', 10000, linked_loan=loan.pk)              # paid early, then the amount is corrected
        self.edit('capital-event-edit', early)
        self.fill(amount=15000)
        self.submit()
        self.books[self.bank] -= 15000
        self.check_books()
        self.assertEqual(self.loan('Car Loan').remaining_principal, 105000)
        self.edit('capital-event-delete', early)
        self.confirm_delete()
        self.books[self.bank] = held
        self.assertEqual(self.loan('Car Loan').remaining_principal, 120000)
        self.assertEqual(self.net_worth(), worth)

    # -- 6. Shares --------------------------------------------------------------------------------
    def shares_corrected_and_sold(self):
        page, bank = self.page, self.account(self.bank)
        self.new_account('DEMAT', 'My Demat')
        self.transfer(self.bank, 'My Demat', 5000)
        self.go('holding-list')
        self.open_holding_form()
        self.window_fill('addHoldingModal', account_id=self.account('My Demat').pk, instrument_name='Tata Steel', units=10, avg_cost=100)
        held = Holding.objects.get(account__user=self.me)

        def now():
            held.refresh_from_db()
            return held.units, held.avg_cost
        self.go('holding-detail', pk=held.pk)
        self.window('purchaseModal', date=self.today, units=5, price=130)
        self.assertEqual(now(), (15, 110))
        bought = held.transactions.order_by('pk').last()
        for action, after in (('edit', (15, 120)), ('delete', (10, 100))):       # the price was 160; then it turns out it was never bought
            self.go('holding-detail', pk=held.pk)
            url = reverse(f'holding-purchase-{action}', args=[bought.pk])
            if action == 'edit':
                page.locator(f'[data-bs-target="#purchaseModal"][data-url="{url}"]').first.dispatch_event('click')
                self.window_fill('purchaseModal', units=5, price=160)
            else:
                self.delete_from(url)
            self.assertEqual(now(), after)
        with self.worth(10 * 150 - 10 * 100):                        # all of it is sold at 150
            self.holding_action(held, 'Sell', 'sellModal', price=150, move_to=bank.pk, _value=10)
            self.books[self.bank] += 1500
            self.books['My Demat'] -= 1000
        self.assertEqual(now()[0], 0)
        with self.worth(80):                                         # and the last dividend comes in
            self.go('income-create')
            self.fill(amount=80, source_type='Investment Returns', account=bank.pk)
            self.submit()
            self.books[self.bank] += 80

    # -- 7. An account that has a past ---------------------------------------------------------------
    def an_account_with_entries(self):
        self.add_expense('parking 300 old bank', 300, account='Old Bank', category='Travel')
        self.transfer('Old Bank', self.bank, 700)
        moved = self.mine(Transfer, amount=700).get()
        with self.worth(0):                                          # the last of it is moved to the bank that stays
            self.close_account('Old Bank', move_to=self.bank)
        self.books[self.bank] += 7000
        self.books['Old Bank'] = D(0)
        self.edit('transfer-delete', moved)                          # its old entries stay as they are
        self.page.locator('main form button[type="submit"]:visible').last.click()
        self.assert_shows(self.page, 'Old Bank is closed, so its entries are locked.')
        self.assertTrue(self.mine(Transfer, amount=700).exists())
        self.check_books()
        self.assertTrue(self.mine(Expense, amount=300).exists())
        self.assertTrue(self.mine(Transfer, amount=700).exists())
        self.go('expense-list', '?time_period=all')                  # (the list remembers the filter of the last visit)
        self.shows('Parking')

    # -- 8. Guided setup --------------------------------------------------------------------------------
    walk_to_review = test_guided_setup.Base.walk_to_review

    def explained(self, name):
        """What the records themselves say the account should have moved by, since it was opened."""
        account = self.account(name)

        def total(rows, field='amount'):
            return rows.aggregate(n=Sum(field))['n'] or D(0)
        return (total(Income.objects.filter(account=account, is_deleted=False)) - total(Expense.objects.filter(account=account, is_deleted=False))
                + total(Transfer.objects.filter(to_account=account, is_deleted=False), 'converted_amount') - total(Transfer.objects.filter(from_account=account, is_deleted=False))
                - total(LoanRepayment.objects.filter(from_account=account, is_deleted=False)) + total(LoanDisbursement.objects.filter(account=account, is_deleted=False))
                - total(CapitalEvent.objects.filter(account=account, is_deleted=False)) - total(GoalContribution.objects.filter(account=account, is_deleted=False)))

    def every_guided_setup(self):
        """Each setup is taken to its end; whatever records it makes, the bank has moved by exactly those."""
        from expenses.flows.registry import FlowRegistry
        page = self.page
        opened_with = self.account(self.bank).balance - self.explained(self.bank)
        flows = [flow.key for flow in FlowRegistry.all().values() if flow.is_available(self.me)]
        self.assertGreaterEqual(len(flows), 8)
        for key in flows:
            self.go('flow-detail', key=key)
            self.walk_to_review(page, key)
            self.review_text(page, key, 'What we')
            with page.expect_navigation():
                page.locator('[data-confirm-btn]').first.click()
            self.wait_until(lambda key=key: self.mine(FinancialFlow, flow_key=key).exists(), f'{key} created nothing', seconds=15)
            self.assertEqual(self.account(self.bank).balance - self.explained(self.bank), opened_with, f'{key} moved money that no record explains')
        self.books[self.bank] = self.account(self.bank).balance

"""Closing an account the way people do: a bank left behind, a card paid off and returned, a wallet with a few rupees nobody will miss,
and a bank opened again a month later. Every step is done on the screen, on a phone and on a computer, and the money is checked after it."""
from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.ledger_read_service import LedgerReadService
from expenses.models import Account, Expense, Income, RecurringTransaction, Transfer

SHEET = '#accountSheet.show'


class ClosingCase(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('asha')
        self.today = timezone.localdate()
        self.hdfc = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 50000)
        self.sbi = make_account(self.user, 'SBI Savings', 'SAVINGS_ACCOUNT', 3000)
        Income.objects.create(user=self.user, account=self.sbi, amount=D('3200'), currency='₹', date=self.ago(40), source='Salary')
        self.bill = Expense.objects.create(user=self.user, account=self.sbi, amount=D('1240'), currency='₹', date=self.ago(8), category='Bills',
                                           description='Electricity bill')
        self.sbi.refresh_from_db()                                  # (4,960 is left in it)

    def ago(self, days):
        return self.today - timedelta(days=days)

    def worth(self, days=0):
        user = type(self.user).objects.get(pk=self.user.pk)
        return LedgerReadService.get_net_worth(user, as_of=self.ago(days) if days else None)[0]

    def now(self, account):
        return Account.objects.get(pk=account.pk)

    def start_closing(self, page, account):
        self.open(page, reverse('account-detail', args=[account.uuid]))
        page.click('[aria-label="Account actions"]:visible')
        page.click('.dropdown-menu.show a:has-text("Close account")')
        page.wait_for_selector(SHEET)

    def finish_closing(self, page, account):
        with page.expect_navigation():
            page.click(f'{SHEET} button:has-text("Close account")')
        self.assertFalse(self.now(account).is_active)
        self.assertIn(reverse('account-detail', args=[account.uuid]), page.url)
        page.wait_for_selector('[data-closed-note]')

    def reopen(self, page, account):
        self.open(page, reverse('account-detail', args=[account.uuid]))
        page.click('[data-closed-note] button:has-text("Reopen")')
        page.wait_for_selector('#accountReopen.show')
        self.assertIn('Scheduled payments stay off', page.inner_text('#accountReopen'))
        with page.expect_navigation():
            page.click('#accountReopen button[type="submit"]')
        self.assertTrue(self.now(account).is_active)


class StoryTests(ClosingCase):
    def leaving_a_bank(self, phone):
        """Moves the money, closes the bank, looks back at it, puts one entry's words right, and opens it again later."""
        gym = RecurringTransaction.objects.create(user=self.user, transaction_type='EXPENSE', amount=D('900'), description='Gym', category='Health',
                                                  frequency='MONTHLY', start_date=self.today + timedelta(days=6), account=self.sbi)
        before, last_month = self.worth(), self.worth(30)
        page = self.new_page(self.user, phone=phone)
        self.start_closing(page, self.sbi)
        words = page.inner_text(SHEET)
        for expected in ('Close SBI Savings?', 'Its history stays', 'It still has ₹4,960. Where did it go?', 'Moved to another account'):
            self.assertIn(expected, words)
        self.set_select(page, f'{SHEET} select[name="move_to"]', str(self.hdfc.pk))
        self.finish_closing(page, self.sbi)

        self.assertEqual((self.now(self.sbi).balance, self.now(self.hdfc).balance), (D('0'), D('54960')))
        self.assertEqual((self.worth(), self.worth(30)), (before, last_month))
        gym.refresh_from_db()
        self.assertFalse(gym.is_active)
        shown = page.inner_text('#account-detail-shell')
        for expected in ('Closed on', 'Amounts and dates are locked', 'Closing balance', 'Electricity bill'):
            self.assertIn(expected, shown)

        # the old bill still opens: what it was for can be put right, what it cost cannot
        self.open(page, reverse('expense-edit', args=[self.bill.uuid]))
        self.assertIn('SBI Savings is closed, so the amount, account and date are locked.', page.inner_text('[data-closed-lock]'))
        for name in ('amount', 'date', 'account'):
            self.assertTrue(page.is_disabled(f'#manual-form-container [name="{name}"]'), name)
        self.assertEqual(page.locator('#id_account').evaluate('e => e.selectedOptions[0].textContent.includes("SBI Savings")'), True)
        page.fill('#manual-form-container [name="description"]', 'Light bill, Pune flat')
        with page.expect_navigation():
            page.locator('#manual-form-container button[type="submit"]:visible').first.click()
        self.bill.refresh_from_db()
        self.assertEqual((self.bill.description, self.bill.amount, self.bill.account_id, self.bill.date),
                         ('Light bill, Pune flat', D('1240'), self.sbi.pk, self.ago(8)))

        # it is out of the way in the list, folded at the end, and cannot be picked for anything new
        self.open(page, reverse('account-list'))
        self.assertFalse(page.locator('.acx-closed :text("SBI Savings"):visible').count())
        page.click('.acx-closed > summary')
        page.locator('.acx-closed :text("SBI Savings"):visible').first.wait_for()
        self.open(page, reverse('transfer-create'))
        for side in ('from', 'to'):
            offered = page.locator(f'#id_{side}_account').evaluate('e => e.textContent')
            self.assertEqual(('HDFC Savings' in offered, 'SBI Savings' in offered), (True, False))

        self.reopen(page, self.sbi)
        gym.refresh_from_db()
        self.assertFalse(gym.is_active)                             # (as the question said)
        self.assertEqual(self.worth(), before)
        self.open(page, reverse('expense-edit', args=[self.bill.uuid]))
        self.assertFalse(page.locator('[data-closed-lock]').count())
        page.fill('#manual-form-container [name="amount"]', '1200')
        with page.expect_navigation():
            page.locator('#manual-form-container button[type="submit"]:visible').first.click()
        self.assertEqual(self.now(self.sbi).balance, D('40'))

    def test_leaving_a_bank_on_a_phone(self):
        self.leaving_a_bank(phone=True)

    def test_leaving_a_bank_on_a_computer(self):
        self.leaving_a_bank(phone=False)

    def a_card_paid_off_and_returned(self, phone):
        card = make_account(self.user, 'ICICI Card', 'CREDIT_CARD', -8420)
        before = self.worth()
        page = self.new_page(self.user, phone=phone)
        self.start_closing(page, card)
        self.assertIn('ICICI Card still has ₹8,420 owed', page.inner_text(SHEET))
        self.assertFalse(page.locator(f'{SHEET} button:has-text("Close account")').count())
        with page.expect_navigation():
            page.click(f'{SHEET} a:has-text("Pay card")')
        self.assertEqual((page.input_value('#id_to_account'), D(page.input_value('#id_amount').replace(',', ''))), (str(card.pk), D('8420')))
        self.set_select(page, '#id_from_account', str(self.hdfc.pk))
        with page.expect_navigation():
            page.locator('main form button[type="submit"]:visible').first.click()
        self.assertEqual((self.now(card).balance, self.now(self.hdfc).balance), (D('0'), D('41580')))
        self.start_closing(page, card)
        self.assertNotIn('Where did it go', page.inner_text(SHEET))
        self.finish_closing(page, card)
        self.assertEqual(self.worth(), before)

    def test_a_card_paid_off_and_returned_on_a_phone(self):
        self.a_card_paid_off_and_returned(phone=True)

    def test_a_card_paid_off_and_returned_on_a_computer(self):
        self.a_card_paid_off_and_returned(phone=False)

    def test_a_wallet_with_money_that_is_gone(self):
        wallet = make_account(self.user, 'Old wallet', 'CASH_WALLET', 70)
        before, entries = self.worth(), Expense.objects.count()
        page = self.new_page(self.user, phone=True)
        self.start_closing(page, wallet)
        page.click('label[for="money_gone"]')
        self.assertFalse(page.locator(f'{SHEET} .acct-opt__more').is_visible())
        self.finish_closing(page, wallet)
        self.assertEqual((self.now(wallet).balance, self.worth(), Expense.objects.count()), (D('0'), before - 70, entries))
        self.assertFalse(Transfer.objects.exists())
        self.reopen(page, wallet)                                   # a mistake: the 70 is back
        self.assertEqual((self.now(wallet).balance, self.worth()), (D('70'), before))

    def test_a_closing_day_before_the_last_entry_is_refused_in_the_sheet(self):
        page = self.new_page(self.user)
        self.start_closing(page, self.sbi)
        page.evaluate("document.querySelector('#accountSheet form').noValidate = true")
        page.fill(f'{SHEET} [name="closed_on"]', self.ago(20).isoformat())
        page.click(f'{SHEET} button:has-text("Close account")')
        page.wait_for_selector(f'{SHEET} :text("This account has an entry on")')
        self.assertTrue(self.now(self.sbi).is_active)
        page.fill(f'{SHEET} [name="closed_on"]', self.ago(2).isoformat())
        self.finish_closing(page, self.sbi)
        self.assertEqual(self.now(self.sbi).closed_on, self.ago(2))

    def test_deleting_an_old_entry_from_another_page_is_refused_in_words(self):
        moved = Transfer.objects.create(user=self.user, from_account=self.sbi, to_account=self.hdfc, amount=D('4960'), date=self.ago(1))
        page = self.new_page(self.user)
        self.start_closing(page, self.sbi)
        self.finish_closing(page, self.sbi)
        self.assertFalse(page.locator('#account-detail-shell [data-bs-target="#deleteModal"]').count())     # (not offered on its own page)
        self.open(page, reverse('transfer-delete', args=[moved.uuid]))
        page.locator('main form button[type="submit"]:visible').last.click()
        self.assert_shows(page, 'SBI Savings is closed, so its entries are locked.')
        self.assertEqual(self.now(self.hdfc).balance, D('54960'))

    def test_closing_from_the_list_and_as_a_page_of_its_own(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-list'))
        page.click('.acx-row:has-text("SBI Savings") [aria-label="Account actions"]')
        self.assertFalse(page.locator('.dropdown-menu.show :text-is("Delete")').count())                    # (it has history)
        page.click('.dropdown-menu.show a:has-text("Close account")')
        page.wait_for_selector(SHEET)
        page.click(f'{SHEET} button:has-text("Cancel")')
        page.wait_for_selector('#accountSheet', state='hidden')
        self.assertTrue(self.now(self.sbi).is_active)
        self.open(page, reverse('account-close', args=[self.sbi.uuid]))
        with page.expect_navigation():
            page.click('main button:has-text("Close account")')
        self.assertFalse(self.now(self.sbi).is_active)
        self.assertEqual(self.now(self.hdfc).balance, D('54960'))


class ActivityTests(ClosingCase):
    def test_activity_says_closed_and_reopened_and_opens_the_account(self):
        for phone in (True, False):
            page = self.new_page(self.user, **({'phone': True} if phone else {}))
            self.start_closing(page, self.sbi)
            page.click(f'{SHEET} label[for="money_gone"]')
            self.finish_closing(page, self.sbi)
            self.reopen(page, self.sbi)
            self.start_closing(page, self.sbi)
            page.click(f'{SHEET} label[for="money_gone"]')
            self.finish_closing(page, self.sbi)
            self.open(page, reverse('activity'))
            rows = page.locator('.tx-row:visible' if phone else 'tbody tr:visible').all_inner_texts()[:3]
            for said, row in zip(('Closed', 'Reopened', 'Closed'), rows, strict=True):
                self.assertIn('SBI Savings', row)
                self.assertIn(said.lower(), row.lower())
                self.assertNotIn('active', row.lower())
            if not phone:
                wide = page.evaluate("[...document.querySelectorAll('.act-table th')].find(th => th.innerText.trim() == 'Details').offsetWidth")
                self.assertGreater(wide, 120)               # (room for its words beside the list of settings)
            self.open(page, reverse('activity') + '?action=REOPEN')
            self.assertEqual(page.locator('.tx-row:visible' if phone else 'tbody tr:visible').count(), 1 if phone else 3)
            self.open(page, reverse('activity'))
            if phone:
                page.locator('.tx-row:visible a').first.click()
            else:
                page.locator('tbody tr:visible [data-bs-toggle=dropdown]').first.click()
                page.click('.dropdown-menu.show a:has-text("Open")')
            page.wait_for_selector('[data-closed-note]')
            self.reopen(page, self.sbi)

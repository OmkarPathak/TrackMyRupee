"""Moving money into a loan points to the loan; what an FD cannot take, and more than there was, are said after saving."""
import os
from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from e2e import test_money_sheet as sheets
from e2e.base import E2ETestCase, make_account, make_user
from e2e.loan_helpers import make_loan


class TransferNotesTests(E2ETestCase):
    menu, read = (getattr(sheets.MoneySheetTests, name) for name in ('menu', 'read'))

    def setUp(self):
        super().setUp()
        self.user = make_user('mover')
        self.bank = make_account(self.user, 'Bank', 'SAVINGS_ACCOUNT', 500000)
        self.loan = make_loan(self.user, name='Car loan', principal=200000)
        self.car = make_account(self.user, 'Car', 'VEHICLE_LOAN', 0, linked_loan=self.loan)
        self.fd = make_account(self.user, 'Deposit', 'FD', 100000, deposit_principal=D('100000'), deposit_rate=D('7'), deposit_start_date=timezone.localdate() - timedelta(days=1))

    def shot(self, page, name):
        if os.environ.get('SHOTS'):
            page.screenshot(path=f"{os.environ['SHOTS']}/{name}.png")

    def test_the_full_form(self):
        from expenses.models import Transfer
        page = self.new_page(self.user)

        def move(source, to, amount):
            self.open(page, reverse('transfer-create'))
            self.set_select(page, '#id_from_account', str(source.pk))
            self.set_select(page, '#id_to_account', str(to.pk))
            page.fill('#id_amount', amount)
            page.locator('form button[type="submit"]:visible').last.click()
        move(self.bank, self.car, '5000')
        page.wait_for_selector('[data-open-loan]')
        self.shot(page, 'note_loan_d')
        page.click('[data-open-loan]')
        page.wait_for_selector('[data-bs-target="#repaymentModal"]:visible')
        move(self.car, self.bank, '5000')
        page.wait_for_selector('[data-open-loan]')
        self.assertEqual(page.locator('.text-danger:visible', has_text='would not raise what you owe').count(), 1)
        self.assertFalse(Transfer.objects.exists())
        move(self.bank, self.fd, '5000')
        page.wait_for_selector('.tmr-toast--warning:has-text("does not add to its value")')
        page.wait_for_timeout(400)
        self.shot(page, 'note_fd_d')
        move(self.fd, self.bank, '300000')
        page.wait_for_selector('.tmr-toast--warning:has-text("If the rest is interest")')

    def test_the_sheet_on_a_phone(self):
        page = self.new_page(self.user, phone=True)

        def move(text):
            self.open(page, reverse('home'))
            self.menu(page, 'move')
            self.read(page, text)
            page.click(sheets.FORM + '[data-add]')
        move('5000 from bank to car')
        link = page.wait_for_selector('a:has-text("Open the loan"):visible')
        self.shot(page, 'note_loan_p')
        self.assertIn(reverse('loan-detail', args=[self.loan.uuid]), link.get_attribute('href'))
        move('5000 from car to bank')
        page.wait_for_selector('a:has-text("Open the loan"):visible')
        self.shot(page, 'note_out_p')
        move('5000 from bank to deposit')
        page.wait_for_selector('.tmr-toast--warning:has-text("does not add to its value")')
        page.wait_for_timeout(600)
        self.shot(page, 'note_fd_p')

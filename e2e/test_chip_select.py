"""Chips over the hidden selects: tapping one sets the real select, and the page's own scripts react as they did to the dropdown."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user


class ChipTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('chipper-e2e')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 50000)

    def test_income_source_chips_set_the_select_and_show_the_refund_box(self):
        page = self.new_page(self.user)
        self.open(page, reverse('income-create'))
        page.click('[data-chip-value="Freelance / Consulting"]')
        self.assertEqual(page.input_value('#id_source_type'), 'Freelance / Consulting')
        self.assertTrue(page.locator('[data-chip-value="Freelance / Consulting"].active').is_visible())
        self.assertFalse(page.locator('#refund-for-container').is_visible())
        page.click('[data-chip-more]') if page.locator('[data-chip-more]:visible').count() else None
        page.click('[data-chip-value="Refund / Reimbursement"]')
        self.assertEqual(page.input_value('#id_source_type'), 'Refund / Reimbursement')
        self.assertTrue(page.locator('#refund-for-container').is_visible())          # (the page's own script heard the change)

    def test_an_income_is_saved_from_the_chips(self):
        from expenses.models import Income
        page = self.new_page(self.user)
        self.open(page, reverse('income-create'))
        page.fill('#id_amount', '1200')
        page.click('[data-chip-more]') if page.locator('[data-chip-more]:visible').count() else None
        page.click('[data-chip-value="Rental Income"]')
        page.locator('form button[type="submit"]:visible').first.click()
        self.wait_until(lambda: Income.objects.filter(user=self.user, source_type='Rental Income').exists(), 'the income was not saved')

    def test_recurring_chips_drive_the_page(self):
        page = self.new_page(self.user)
        self.open(page, reverse('recurring-create'))
        page.click('[data-chip-value="INCOME"]')
        self.assertEqual(page.input_value('#id_transaction_type'), 'INCOME')
        self.assertEqual(page.evaluate("document.getElementById('sourceGroup').style.display"), 'block')   # (toggleFields ran; the group is on a later step)
        page.click('[data-chip-value="EXPENSE"]')
        self.assertEqual(page.evaluate("document.getElementById('sourceGroup').style.display"), 'none')
        page.evaluate("document.getElementById('step1Content').classList.add('d-none'); document.getElementById('step2Content').classList.remove('d-none')")   # (the frequency is on step 2)
        page.click('[data-chip-more]') if page.locator('[data-chip-more]:visible').count() else None
        page.click('[data-chip-value="BIWEEKLY"]')
        self.assertEqual(page.input_value('#id_frequency'), 'BIWEEKLY')
        page.click('[data-chip-value="MONTHLY"]')
        self.assertEqual(page.evaluate("document.getElementById('monthlyOptionsGroup').style.display"), 'block')   # (toggleMonthlyOptions ran)
        page.focus('[data-chip-value="MONTHLY"]')
        page.keyboard.press('ArrowRight')
        self.assertEqual(page.input_value('#id_frequency'), 'QUARTERLY')

    def test_loan_type_chips(self):
        page = self.new_page(self.user)
        self.open(page, reverse('loan-create') + '?quick=1')
        page.click('[data-chip-value="CAR"]')
        self.assertEqual(page.input_value('#id_loan_type'), 'CAR')

    def test_phone_layout(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('income-create'))
        page.locator('.tmr-chip-select').first.scroll_into_view_if_needed()
        self.assertEqual(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), True)


class TransferChipTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        from datetime import timedelta
        from decimal import Decimal
        from django.utils import timezone
        from expenses.models import Account, Transfer
        self.user = make_user('mover-e2e')
        self.hdfc = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 90000)
        self.sbi = make_account(self.user, 'SBI Savings', 'SAVINGS_ACCOUNT', 50000)
        self.fund = Account.objects.create(user=self.user, name='Nifty 50 Fund', account_type='MUTUAL_FUND', balance=Decimal('0'), currency='₹')
        today = timezone.localdate()
        for days, source, target, amount in ((8, self.hdfc, self.fund, '5000'), (4, self.hdfc, self.fund, '10000'), (2, self.sbi, self.hdfc, '25000')):
            Transfer.objects.create(user=self.user, from_account=source, to_account=target, amount=Decimal(amount), converted_amount=Decimal(amount),
                                    date=today - timedelta(days=days))

    def test_a_recent_pair_fills_both_accounts_and_offers_the_amounts(self):
        page = self.new_page(self.user)
        self.open(page, reverse('transfer-create'))
        page.click('[data-pair-from="%s"][data-pair-to="%s"]' % (self.hdfc.pk, self.fund.pk))
        self.assertEqual(page.input_value('#id_from_account'), str(self.hdfc.pk))
        self.assertEqual(page.input_value('#id_to_account'), str(self.fund.pk))
        self.assertTrue(page.locator('#pastAmounts [data-past-amount="10000"]').is_visible())
        page.click('#pastAmounts [data-past-amount="10000"]')
        self.assertEqual(page.input_value('#id_amount').replace(',', ''), '10000')
        page.click('[data-pair-from="%s"][data-pair-to="%s"]' % (self.sbi.pk, self.hdfc.pk))
        self.assertEqual(page.input_value('#id_from_account'), str(self.sbi.pk))
        self.assertTrue(page.locator('#pastAmounts [data-past-amount="25000"]').is_visible())
        self.assertEqual(page.locator('#pastAmounts [data-past-amount="10000"]').count(), 0)

    def test_often_to_fills_only_the_to_account(self):
        page = self.new_page(self.user)
        self.open(page, reverse('transfer-create'))
        from_before = page.input_value('#id_from_account')
        page.click('[data-often-to="%s"]' % self.fund.pk)
        self.assertEqual(page.input_value('#id_to_account'), str(self.fund.pk))
        self.assertEqual(page.input_value('#id_from_account'), from_before)          # (From is left as it was)

    def test_date_chips_and_a_transfer_saved_from_the_shortcuts(self):
        from datetime import timedelta
        from django.utils import timezone
        from expenses.models import Transfer
        page = self.new_page(self.user)
        self.open(page, reverse('transfer-create'))
        page.click('[data-date-chip]:has-text("Yesterday")')
        self.assertEqual(page.input_value('#id_date'), (timezone.localdate() - timedelta(days=1)).isoformat())
        page.click('[data-pair-from="%s"][data-pair-to="%s"]' % (self.hdfc.pk, self.fund.pk))
        page.click('#pastAmounts [data-past-amount="5000"]')
        before = Transfer.objects.count()
        page.click('#moveMoneySubmit')
        self.wait_until(lambda: Transfer.objects.count() == before + 1, 'the transfer was not saved')
        saved = Transfer.objects.latest('id')
        self.assertEqual((saved.from_account_id, saved.to_account_id, saved.amount), (self.hdfc.pk, self.fund.pk, 5000))
        self.assertEqual(saved.date, timezone.localdate() - timedelta(days=1))

    def test_the_cutoff_chips_set_the_select(self):
        page = self.new_page(self.user)
        self.open(page, reverse('transfer-create'))
        page.click('[data-often-to="%s"]' % self.fund.pk)
        page.click('#allocAdd')
        page.fill('#allocRows [data-f="amount"]', '1000')                          # (the cut-off is asked once a fund has an amount)
        page.click('#allocCutoffBox [data-chip-value="after"]')
        self.assertEqual(page.input_value('#allocCutoff'), 'after')

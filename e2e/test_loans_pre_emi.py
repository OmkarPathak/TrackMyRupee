"""Pre-EMI interest in a real browser: a loan the lender pays out in stages, with interest only until the full EMI starts.

The guided "I took a loan" setup, the Add Loan form, and the loan's own page (setting it up on a loan that exists, the
month-by-month list, correcting a month, deleting one, adding a later stage), on a desktop and on a phone. Also the
report that a loan added for the past had no EMIs: what each way of adding it does about them."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from e2e.loan_helpers import make_loan
from e2e.test_loans_guided_and_phone import Base as FlowBase

D = Decimal
CARD = '#pre-emi-card'


def submit(page):
    page.locator('form button[type="submit"]:visible').first.click()


class StagedFixture(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('staged')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 800000)
        self.other = make_account(self.user, 'ICICI Savings', 'SAVINGS_ACCOUNT', 5000)
        self.today = timezone.localdate()

    def balance(self, account=None):
        account = account or self.bank
        account.refresh_from_db()
        return account.balance

    def staged_loan(self, days_ago=80, emi_in=70, paid=1000000, auto=True, name='Plot Loan'):
        from expenses.models import LoanDisbursement
        loan = make_loan(self.user, name, 4000000, 240, '12', days_ago=days_ago, loan_type='HOME')
        loan.pre_emi_enabled = True
        loan.emi_start_date = self.today + timedelta(days=emi_in)
        loan.pre_emi_day = 5
        loan.pre_emi_account = self.bank if auto else None
        loan.save()
        if paid:
            LoanDisbursement.objects.create(loan=loan, account=self.bank, amount=D(paid), date=loan.start_date)
        return loan

    def interest_rows(self, loan):
        from expenses.models import LoanRepayment
        return list(LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False).order_by('date'))

    def open_loan(self, loan, phone=False):
        page = self.new_page(self.user, phone=phone)
        self.open(page, reverse('loan-detail', kwargs={'pk': loan.uuid}))
        page.wait_for_selector(CARD)
        return page


class GuidedSetupTests(FlowBase):
    def setUp(self):
        super().setUp()
        self.other = make_account(self.user, 'ICICI Savings', 'SAVINGS_ACCOUNT', 5000)

    def stage_basics(self, page, form, **extra):
        self.basics(form, **extra)
        page.click('[data-chip-value="STAGES"]')
        self.set_select(page, 'select[name="loan_received_account"]', str(self.bank.pk))

    def stage_step(self, page, form, *, first='1000000', day='5', emi_in=70, auto=True):
        form.locator('input[name="first_payout_amount"]').fill(first)
        form.locator('input[name="pre_emi_day"]').fill(day)
        form.locator('input[name="emi_start_date"]').fill((self.today + timedelta(days=emi_in)).isoformat())
        self.set_select(page, 'select[name="pre_emi_account"]', str(self.bank.pk))
        if not auto:
            form.locator('input[name="pre_emi_auto"]').uncheck()

    def test_choosing_in_stages_adds_a_step_and_all_at_once_does_not(self):
        page = self.new_page(self.user)
        form = self.start_flow(page)
        self.assertIn('1 of 4', page.inner_text('#stepCounterBadge'))
        page.click('[data-chip-value="STAGES"]')
        page.wait_for_function("document.querySelector('#stepCounterBadge').innerText.includes('of 5')")
        page.click('[data-chip-value="ALL"]')
        page.wait_for_function("document.querySelector('#stepCounterBadge').innerText.includes('of 4')")

    def test_a_loan_paid_out_in_stages_is_created_with_its_first_stage_and_settings(self):
        from expenses.models import LoanRepayment, RecurringTransaction
        page = self.new_page(self.user)
        form = self.start_flow(page)
        self.stage_basics(page, form, name='Plot Loan', principal='4000000', rate='12', months='240', start=self.today - timedelta(days=80))
        self.next(page, form)
        self.stage_step(page, form)
        self.next(page, form)
        self.set_select(page, 'select[name="payment_account"]', str(self.bank.pk))
        self.to_review(page, form, steps=2)
        text = self.review_text(page, 'loan', 'Payout and pre-EMI', 'First payout', 'Interest only until')
        self.confirm(page)
        loan = self.made('Plot Loan')
        self.assertTrue(loan.pre_emi_enabled)
        self.assertEqual((loan.pre_emi_day, loan.pre_emi_account_id, loan.emi_start_date), (5, self.bank.pk, self.today + timedelta(days=70)))
        self.assertEqual([d.amount for d in loan.disbursements.all()], [D('1000000.00')])
        spent = sum((r.amount for r in LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False)), D('0'))
        self.assertEqual(self.balance(), D('500000') + D('1000000') - spent)
        self.assertEqual(RecurringTransaction.objects.get(loan=loan).start_date, loan.emi_start_date)
        rows = LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False)
        self.assertGreaterEqual(rows.count(), 2)

    def test_the_loan_page_shows_the_interest_that_was_added(self):
        page = self.new_page(self.user)
        form = self.start_flow(page)
        self.stage_basics(page, form, name='Plot Loan', principal='4000000', rate='12', months='240', start=self.today - timedelta(days=80))
        self.next(page, form)
        self.stage_step(page, form)
        self.next(page, form)
        self.set_select(page, 'select[name="payment_account"]', str(self.bank.pk))
        self.to_review(page, form, steps=2)
        self.confirm(page)
        loan = self.made('Plot Loan')
        self.open(page, reverse('loan-detail', kwargs={'pk': loan.uuid}))
        card = page.inner_text(CARD)
        self.assertIn('Pre-EMI interest', card)
        self.assertIn('Interest only', card)
        self.assertIn('Paid so far', card)
        self.assertIn('25%', page.inner_html('#money-received-card'))

    def test_a_stage_step_with_nothing_filled_in_is_refused(self):
        page = self.new_page(self.user)
        form = self.start_flow(page)
        self.stage_basics(page, form)
        self.next(page, form)
        form.locator('input[name="pre_emi_day"]').fill('5')
        self.next(page, form)
        self.next(page, form)
        self.next(page, form)
        self.confirm(page, expect_redirect=False)
        page.wait_for_timeout(1200)
        from expenses.models import Loan
        self.assertEqual(Loan.objects.filter(user=self.user).count(), 0)
        self.assertIn('Enter the amount paid out so far', page.inner_text('body'))

    def test_a_staged_loan_cannot_also_be_mid_tenure(self):
        page = self.new_page(self.user)
        form = self.start_flow(page)
        self.stage_basics(page, form)
        self.next(page, form)
        self.stage_step(page, form)
        self.next(page, form)
        self.next(page, form)
        form.locator('input[name="mid_tenure"]').check()
        form.locator('input[name="opening_paid_principal"]').fill('1000')
        self.next(page, form)
        self.confirm(page, expect_redirect=False)
        page.wait_for_timeout(1200)
        from expenses.models import Loan
        self.assertEqual(Loan.objects.filter(user=self.user).count(), 0)

    def test_the_interest_can_be_left_for_you_to_record(self):
        page = self.new_page(self.user)
        form = self.start_flow(page)
        self.stage_basics(page, form, name='Plot Loan', principal='4000000', rate='12', months='240', start=self.today - timedelta(days=80))
        self.next(page, form)
        self.stage_step(page, form, auto=False)
        self.next(page, form)
        self.set_select(page, 'select[name="payment_account"]', str(self.bank.pk))
        self.to_review(page, form, steps=2)
        self.confirm(page)
        loan = self.made('Plot Loan')
        self.assertTrue(loan.pre_emi_enabled)
        self.assertIsNone(loan.pre_emi_account_id)
        from expenses.models import LoanRepayment
        self.assertEqual(LoanRepayment.objects.filter(loan=loan).count(), 0)


class PastEmiReportTests(FlowBase):
    """A friend added a loan and the EMIs from before were not there."""

    def go_to_review(self, page, form, historical):
        self.basics(form, name='Old Loan', principal='600000', rate='10', months='36', start=self.today - timedelta(days=150))
        form.locator('input[name="record_loan_received"]').uncheck()
        self.next(page, form)
        self.set_select(page, 'select[name="payment_account"]', str(self.bank.pk))
        if historical:
            form.locator('input[name="create_historical_entries"]').check()
        self.to_review(page, form, steps=2)

    def test_the_review_warns_that_past_emis_are_left_out_and_says_how_to_add_them(self):
        page = self.new_page(self.user)
        form = self.start_flow(page)
        self.go_to_review(page, form, historical=False)
        text = self.review_text(page, 'loan', 'Past EMIs', 'Not added')
        self.confirm(page)
        self.assertEqual(self.made('Old Loan').repayments.count(), 0)

    def test_with_the_option_on_the_review_counts_them_and_they_are_added(self):
        page = self.new_page(self.user)
        form = self.start_flow(page)
        self.go_to_review(page, form, historical=True)
        text = self.review_text(page, 'loan', 'Past EMIs', 'added now')
        self.assertNotIn('Not added', text)
        self.confirm(page)
        loan = self.made('Old Loan')
        self.assertGreaterEqual(loan.repayments.count(), 4)
        self.assertLess(loan.remaining_principal, D('600000.00'))

    def test_the_add_loan_form_says_it_does_not_add_past_emis(self):
        from expenses.models import Loan
        page = self.new_page(self.user)
        self.open(page, reverse('loan-create') + '?quick=1')
        page.fill('#id_name', 'Old Plain')
        page.fill('#id_initial_principal', '120000')
        page.fill('#id_interest_rate', '12')
        page.fill('#id_duration_months', '24')
        page.fill('#id_start_date', (self.today - timedelta(days=200)).isoformat())
        submit(page)
        self.wait_until(lambda: Loan.objects.filter(name='Old Plain').exists(), 'not saved')
        page.wait_for_selector('text=does not add the EMIs paid since then')
        self.assertEqual(Loan.objects.get(name='Old Plain').repayments.count(), 0)


class AddLoanFormTests(StagedFixture):
    def open_form(self):
        page = self.new_page(self.user)
        self.open(page, reverse('loan-create') + '?quick=1')
        page.fill('#id_name', 'Plot Loan')
        page.fill('#id_initial_principal', '4000000')
        page.fill('#id_interest_rate', '12')
        page.fill('#id_duration_months', '240')
        return page

    def test_the_stage_settings_appear_only_for_in_stages(self):
        page = self.open_form()
        self.assertFalse(page.locator('#staged-block').is_visible())
        page.click('[data-chip-value="STAGES"]')
        self.assertTrue(page.locator('#staged-block').is_visible())
        self.assertTrue(page.locator('#id_first_payout_amount').is_visible())
        self.assertTrue(page.locator('#id_emi_start_date').is_visible())
        page.click('[data-chip-value="ALL"]')
        self.assertFalse(page.locator('#staged-block').is_visible())

    def test_a_loan_paid_out_in_stages_is_saved(self):
        from expenses.models import Loan
        page = self.open_form()
        page.fill('#id_start_date', (self.today - timedelta(days=75)).isoformat())
        page.click('[data-chip-value="STAGES"]')
        page.fill('#id_first_payout_amount', '1000000')
        page.fill('#id_emi_start_date', (self.today + timedelta(days=60)).isoformat())
        self.set_select(page, '#id_received_account', str(self.bank.pk))
        self.set_select(page, '#id_pre_emi_account', str(self.bank.pk))
        submit(page)
        self.wait_until(lambda: Loan.objects.filter(name='Plot Loan').exists(), 'not saved')
        loan = Loan.objects.get(name='Plot Loan')
        self.assertTrue(loan.pre_emi_enabled)
        self.assertEqual([d.amount for d in loan.disbursements.all()], [D('1000000.00')])
        spent = sum((r.amount for r in self.interest_rows(loan)), D('0'))
        self.assertEqual(self.balance(), D('1800000.00') - spent)
        self.assertGreaterEqual(len(self.interest_rows(loan)), 2)

    def test_the_received_account_is_asked_for_even_when_the_loan_is_old(self):
        page = self.open_form()
        page.fill('#id_start_date', (self.today - timedelta(days=400)).isoformat())      # (the form switches "add the amount" off for an old loan)
        page.click('[data-chip-value="STAGES"]')
        self.assertTrue(page.locator('#received-account-row').is_visible())
        self.assertFalse(page.locator('#id_record_received').is_visible())

    def test_a_missing_emi_start_date_is_shown_as_an_error_and_nothing_is_saved(self):
        from expenses.models import Loan
        page = self.open_form()
        page.click('[data-chip-value="STAGES"]')
        page.fill('#id_first_payout_amount', '1000000')
        self.set_select(page, '#id_received_account', str(self.bank.pk))
        self.set_select(page, '#id_pre_emi_account', str(self.bank.pk))
        submit(page)
        page.wait_for_selector('text=Enter the date the full EMI starts')
        self.assertFalse(Loan.objects.filter(name='Plot Loan').exists())
        self.assertTrue(page.locator('#staged-block').is_visible())            # (the settings stay open with what was typed)
        self.assertEqual(page.input_value('#id_first_payout_amount').replace(',', ''), '1000000')

    def test_turning_off_the_monthly_posting_hides_the_account(self):
        page = self.open_form()
        page.click('[data-chip-value="STAGES"]')
        self.assertTrue(page.locator('#pre-emi-account-row').is_visible())
        page.locator('#id_pre_emi_auto').uncheck()
        self.assertFalse(page.locator('#pre-emi-account-row').is_visible())

    def test_all_at_once_still_records_the_whole_loan(self):
        from expenses.models import Loan
        page = self.open_form()
        page.fill('#id_start_date', self.today.isoformat())
        self.set_select(page, '#id_received_account', str(self.bank.pk))
        submit(page)
        self.wait_until(lambda: Loan.objects.filter(name='Plot Loan').exists(), 'not saved')
        loan = Loan.objects.get(name='Plot Loan')
        self.assertFalse(loan.pre_emi_enabled)
        self.assertEqual([d.amount for d in loan.disbursements.all()], [D('4000000.00')])

    def test_the_phone_layout_shows_the_settings_without_sideways_scrolling(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('loan-create') + '?quick=1')
        page.click('[data-chip-value="STAGES"]')
        self.assertTrue(page.locator('#staged-block').is_visible())
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), page.evaluate('window.innerWidth') + 1)


class LoanPageTests(StagedFixture):
    def test_the_card_lists_the_months_with_their_amounts(self):
        loan = self.staged_loan()
        page = self.open_loan(loan)
        rows = page.locator(f'{CARD} [data-pre-emi-period]')
        self.assertGreaterEqual(rows.count(), 2)
        self.assertEqual(len(self.interest_rows(loan)), page.locator(f'{CARD} [data-pre-emi-period][data-posted="1"]').count())
        self.assertIn('Interest only', page.inner_text(f'{CARD} [data-pre-emi-status]'))
        self.assertIn('25%', page.inner_html('#money-received-card'))

    def test_the_posted_interest_came_out_of_the_account_and_left_the_loan_balance_alone(self):
        loan = self.staged_loan()
        before = self.balance()
        self.open_loan(loan)
        spent = sum((r.amount for r in self.interest_rows(loan)), D('0'))
        self.assertGreater(spent, 0)
        self.assertEqual(self.balance(), before - spent)
        loan.refresh_from_db()
        self.assertEqual(loan.remaining_principal, D('1000000.00'))          # (all of what has been paid out so far)

    def test_the_interest_figure_is_the_days_each_amount_was_out(self):
        loan = self.staged_loan(days_ago=80)
        self.open_loan(loan)
        first = self.interest_rows(loan)[0]
        start = loan.start_date
        days = (first.pre_emi_period_end - start).days
        expected = (D('1000000') * D('12') / 100 / 365 * days).quantize(D('0.01'))
        self.assertEqual(first.amount, expected)

    def test_a_month_is_corrected_to_the_banks_figure(self):
        loan = self.staged_loan()
        page = self.open_loan(loan)
        row = self.interest_rows(loan)[0]
        before = self.balance()
        page.click(f'{CARD} [data-pre-emi-period="{row.pre_emi_period_end.isoformat()}"] [data-pre-emi-edit]')
        page.wait_for_selector('#preEmiRecordModal.show')
        page.wait_for_timeout(400)
        self.assertEqual(page.input_value('#preEmiRecordModal input[name="period_end"]'), row.pre_emi_period_end.isoformat())
        page.fill('#preEmiRecordModal input[name="amount"]', '12345.67')
        page.click('#preEmiRecordModal button[type="submit"]')
        self.wait_until(lambda: [r.amount for r in self.interest_rows(loan)][0] == D('12345.67'), 'not corrected')
        self.assertEqual(self.interest_rows(loan)[0].date, row.date)                      # (it keeps the day it was paid)
        self.assertEqual(len(self.interest_rows(loan)), len({r.pre_emi_period_end for r in self.interest_rows(loan)}))      # (replaced, not doubled)
        self.assertEqual(self.balance(), before + row.amount - D('12345.67'))
        page.wait_for_load_state('load')
        self.assertIn('12,345.67', page.inner_text(CARD))

    def test_a_corrected_month_stays_as_corrected_after_reloading(self):
        loan = self.staged_loan()
        page = self.open_loan(loan)
        row = self.interest_rows(loan)[0]
        page.click(f'{CARD} [data-pre-emi-period="{row.pre_emi_period_end.isoformat()}"] [data-pre-emi-edit]')
        page.wait_for_selector('#preEmiRecordModal.show')
        page.wait_for_timeout(400)
        page.fill('#preEmiRecordModal input[name="amount"]', '777.00')
        page.click('#preEmiRecordModal button[type="submit"]')
        self.wait_until(lambda: self.interest_rows(loan)[0].amount == D('777.00'), 'not corrected')
        self.open(page, reverse('loan-detail', kwargs={'pk': loan.uuid}))
        self.open(page, reverse('loan-detail', kwargs={'pk': loan.uuid}))
        self.assertEqual(self.interest_rows(loan)[0].amount, D('777.00'))

    def test_a_deleted_month_is_taken_out_of_the_account_and_not_added_again(self):
        loan = self.staged_loan()
        page = self.open_loan(loan)
        rows = self.interest_rows(loan)
        gone = rows[0]
        before = self.balance()
        page.click(f'{CARD} [data-pre-emi-period="{gone.pre_emi_period_end.isoformat()}"] button[data-bs-target="#deleteModal"]')
        page.wait_for_selector('#deleteModal.show')
        page.click('#deleteModalConfirmBtn')
        self.wait_until(lambda: len(self.interest_rows(loan)) == len(rows) - 1, 'not deleted')
        self.assertEqual(self.balance(), before + gone.amount)
        self.open(page, reverse('loan-detail', kwargs={'pk': loan.uuid}))
        self.assertEqual(len(self.interest_rows(loan)), len(rows) - 1)         # (opening the page again did not add it back)

    def test_a_later_stage_raises_the_next_estimate(self):
        loan = self.staged_loan(days_ago=40, emi_in=80)
        page = self.open_loan(loan)
        before = page.inner_text(f'{CARD} [data-pre-emi-next]')
        page.click('button[data-bs-target="#disbursementModal"]')
        page.wait_for_selector('#disbursementModal.show')
        page.wait_for_timeout(400)
        self.set_select(page, '#disbursementModal select[name="account"]', str(self.bank.pk))
        page.fill('#disbursementModal input[name="amount"]', '1500000')
        page.fill('#disbursementModal input[name="date"]', (self.today - timedelta(days=5)).isoformat())
        page.click('#disbursementModal button[type="submit"]')
        page.wait_for_selector(f'{CARD} [data-pre-emi-next]')
        after = page.inner_text(f'{CARD} [data-pre-emi-next]')
        self.assertNotEqual(before, after)
        self.assertIn('62%', page.inner_html('#money-received-card'))           # 25 lakh of 40 lakh

    def test_a_month_the_loan_does_not_have_is_refused(self):
        loan = self.staged_loan()
        page = self.open_loan(loan)
        page.evaluate("document.querySelector('#preEmiRecordModal input[name=\"period_end\"]').value = '2020-01-17'")
        page.evaluate("document.querySelector('#preEmiRecordModal input[name=\"amount\"]').value = '100'")
        before = len(self.interest_rows(loan))
        self.set_select(page, '#preEmiRecordModal select[name="account"]', str(self.bank.pk))
        page.evaluate("document.querySelector('#preEmiRecordModal form').submit()")
        page.wait_for_selector('text=Could not record the interest')
        self.assertEqual(len(self.interest_rows(loan)), before)

    def test_setting_it_up_on_a_loan_that_exists_adds_the_months_already_due(self):
        from expenses.models import LoanDisbursement
        loan = make_loan(self.user, 'Old Plot', 4000000, 240, '12', days_ago=80, loan_type='HOME')
        LoanDisbursement.objects.create(loan=loan, account=self.bank, amount=D('1000000'), date=loan.start_date)
        page = self.open_loan(loan)
        self.assertEqual(page.locator(f'{CARD} [data-pre-emi-period]').count(), 0)
        page.click('[data-pre-emi-setup]')
        page.wait_for_selector('#preEmiSetupModal.show')
        page.wait_for_timeout(400)
        page.fill('#preEmiSetupModal input[name="emi_start_date"]', (self.today + timedelta(days=60)).isoformat())
        self.set_select(page, '#preEmiSetupModal select[name="pre_emi_account"]', str(self.bank.pk))
        page.click('#preEmiSetupModal button[type="submit"]:has-text("Save")')
        self.wait_until(lambda: len(self.interest_rows(loan)) >= 2, 'months not added')
        page.wait_for_load_state('load')
        self.assertIn('Interest only', page.inner_text(CARD))
        self.assertIn('Pre-EMI interest is on until', page.inner_text('body'))

    def test_setting_it_up_with_a_date_before_the_loan_is_refused(self):
        from expenses.models import Loan
        loan = make_loan(self.user, 'Old Plot', 4000000, 240, '12', days_ago=80, loan_type='HOME')
        page = self.open_loan(loan)
        page.click('[data-pre-emi-setup]')
        page.wait_for_selector('#preEmiSetupModal.show')
        page.wait_for_timeout(400)
        page.fill('#preEmiSetupModal input[name="emi_start_date"]', (self.today - timedelta(days=200)).isoformat())
        self.set_select(page, '#preEmiSetupModal select[name="pre_emi_account"]', str(self.bank.pk))
        page.click('#preEmiSetupModal button[type="submit"]:has-text("Save")')
        page.wait_for_selector('text=Could not set up pre-EMI interest')
        self.assertFalse(Loan.objects.get(pk=loan.pk).pre_emi_enabled)

    def change_settings(self, loan, press):
        """Press, and say which button shows it is working while the answer is on its way."""
        page = self.open_loan(loan)
        page.click('[data-pre-emi-change]')
        page.wait_for_selector('#preEmiSetupModal.show')
        page.wait_for_timeout(400)
        page.fill('#preEmiSetupModal input[name="pre_emi_day"]', '7')
        page.evaluate("""() => document.addEventListener('submit', () => { window.sent = [...document.querySelectorAll('#preEmiSetupModal button[type=submit]')]
            .filter(b => b.querySelector('.spinner-border')).map(b => b.hasAttribute('data-pre-emi-off') ? 'off' : 'save');
            sessionStorage.setItem('sent', window.sent.join()); })""")
        press(page)
        page.wait_for_function("sessionStorage.getItem('sent') !== null")
        page.wait_for_load_state('load')
        return page.evaluate("sessionStorage.getItem('sent')")

    def test_saving_shows_on_the_save_button(self):
        from expenses.models import Loan
        loan = self.staged_loan()
        self.assertEqual(self.change_settings(loan, lambda page: page.click('#preEmiSetupModal button[type="submit"]:has-text("Save")')), 'save')
        self.wait_until(lambda: Loan.objects.get(pk=loan.pk).pre_emi_day == 7, 'not saved')

    def test_enter_in_a_field_saves_and_never_turns_it_off(self):
        from expenses.models import Loan
        loan = self.staged_loan()
        self.change_settings(loan, lambda page: page.press('#preEmiSetupModal input[name="pre_emi_day"]', 'Enter'))
        self.wait_until(lambda: Loan.objects.get(pk=loan.pk).pre_emi_day == 7, 'not saved')
        self.assertTrue(Loan.objects.get(pk=loan.pk).pre_emi_enabled)

    def test_turning_it_off_keeps_what_was_added(self):
        loan = self.staged_loan()
        page = self.open_loan(loan)
        kept = len(self.interest_rows(loan))
        page.click('[data-pre-emi-change]')
        page.wait_for_selector('#preEmiSetupModal.show')
        page.wait_for_timeout(400)
        page.click('[data-pre-emi-off]')
        from expenses.models import Loan
        self.wait_until(lambda: not Loan.objects.get(pk=loan.pk).pre_emi_enabled, 'not turned off')
        page.wait_for_load_state('load')
        self.assertEqual(len(self.interest_rows(loan)), kept)
        self.assertEqual(page.locator('[data-pre-emi-setup]').count(), 1)       # (offered again)

    def test_without_an_account_nothing_is_added_by_itself_but_months_can_be_recorded(self):
        loan = self.staged_loan(auto=False)
        page = self.open_loan(loan)
        self.assertEqual(self.interest_rows(loan), [])
        self.assertIn("not posted by itself", page.inner_text(CARD))
        first = page.locator(f'{CARD} [data-pre-emi-edit]').first
        first.click()
        page.wait_for_selector('#preEmiRecordModal.show')
        page.wait_for_timeout(400)
        self.set_select(page, '#preEmiRecordModal select[name="account"]', str(self.bank.pk))
        page.fill('#preEmiRecordModal input[name="amount"]', '9000')
        page.click('#preEmiRecordModal button[type="submit"]')
        self.wait_until(lambda: len(self.interest_rows(loan)) == 1, 'not recorded')
        self.assertEqual(self.interest_rows(loan)[0].amount, D('9000.00'))

    def test_a_loan_without_it_looks_as_it_did(self):
        loan = make_loan(self.user, 'Plain', 500000, 60, '9.5', days_ago=60, loan_type='CAR')
        page = self.open_loan(loan)
        self.assertEqual(page.locator(f'{CARD} [data-pre-emi-period]').count(), 0)
        self.assertEqual(page.locator(f'{CARD} [data-pre-emi-status]').count(), 0)
        self.assertEqual(page.locator('#money-received-card .progress').count(), 0)

    def test_the_interest_shows_in_the_accounts_activity_as_a_loan_payment(self):
        loan = self.staged_loan()
        page = self.open_loan(loan)
        self.open(page, reverse('account-detail', kwargs={'pk': self.bank.uuid}))
        text = page.inner_text('body')
        self.assertIn('Plot Loan', text)

    def test_the_phone_shows_the_card_and_its_buttons(self):
        loan = self.staged_loan()
        page = self.open_loan(loan, phone=True)
        self.assertTrue(page.locator(CARD).is_visible())
        page.click('[data-bs-target="#fold-preemi"]')          # (on a phone the section is a row that opens in place)
        page.wait_for_timeout(500)
        self.assertTrue(page.locator('[data-pre-emi-change]').is_visible())
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), page.evaluate('window.innerWidth') + 1)
        page.locator(f'{CARD} [data-pre-emi-edit]').first.click()
        page.wait_for_selector('#preEmiRecordModal.show')
        self.assertTrue(page.locator('#preEmiRecordModal input[name="amount"]').is_visible())

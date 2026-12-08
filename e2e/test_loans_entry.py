"""Every way of adding a loan lands in the guided setup; the one-screen form stays one click away; the setup lets the
loan's currency be chosen."""
from django.urls import reverse

from e2e.test_loans_guided_and_phone import Base


class EntryTests(Base):
    def test_the_new_loan_button_on_the_loans_page_opens_the_guided_setup(self):
        page = self.new_page(self.user)
        self.open(page, reverse('loan-list'))
        page.locator('a[href$="/loans/add/"]:visible').first.click()
        page.wait_for_selector('#stepCounterBadge')
        self.assertIn('/flows/loan', page.url)

    def test_the_sidebar_add_loan_button_opens_the_guided_setup(self):
        page = self.new_page(self.user)
        self.open(page, reverse('loan-list'))
        page.locator('.btn-sidebar-add[title="Add Loan"]').first.click()
        page.wait_for_selector('#stepCounterBadge')
        self.assertIn('/flows/loan', page.url)

    def test_the_quick_add_link_opens_the_one_screen_form_and_it_saves(self):
        from expenses.models import Loan
        page = self.new_page(self.user)
        form = self.start_flow(page)
        page.click('[data-quick-add-loan]')
        page.wait_for_selector('#id_name')
        self.assertIn('/loans/add', page.url)
        page.fill('#id_name', 'Quick Loan')
        page.fill('#id_initial_principal', '50000')
        page.fill('#id_interest_rate', '10')
        page.fill('#id_duration_months', '12')
        page.locator('form button[type="submit"]:visible').first.click()
        self.wait_until(lambda: Loan.objects.filter(user=self.user, name='Quick Loan').exists(), 'quick loan not saved')

    def test_the_currency_starts_as_the_profile_currency(self):
        page = self.new_page(self.user)
        self.start_flow(page)
        self.assertEqual(page.input_value('select[name="currency"]'), '₹')

    def test_a_loan_in_another_currency_is_created_in_it(self):
        from expenses.models import RecurringTransaction
        page = self.new_page(self.user)
        form = self.start_flow(page)
        self.basics(form, name='Dollar Loan', principal='20000', rate='6', months='24')
        self.set_select(page, 'select[name="currency"]', '$')
        form.locator('input[name="record_loan_received"]').uncheck()
        self.next(page, form)
        self.set_select(page, 'select[name="payment_account"]', str(self.bank.pk))
        self.to_review(page, form, steps=2)
        self.confirm(page)
        loan = self.made('Dollar Loan')
        self.assertEqual(loan.currency, '$')
        self.assertEqual(RecurringTransaction.objects.get(loan=loan).currency, '$')

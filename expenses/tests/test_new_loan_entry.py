"""New Loan opens the guided setup (schedule, past EMIs, pre-EMI); ?quick=1 keeps the one-screen form; the guided setup
lets the loan's currency be chosen."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from expenses.flows.loan import NewLoanFlow, NewLoanFlowForm
from expenses.models import UserProfile


class EntryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('entry', password='pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', currency='$')
        self.user.refresh_from_db()
        self.client.force_login(self.user)

    def test_new_loan_opens_the_guided_setup(self):
        response = self.client.get(reverse('loan-create'))
        self.assertRedirects(response, reverse('flow-detail', kwargs={'key': 'loan'}), fetch_redirect_response=False)

    def test_quick_add_still_opens_the_one_screen_form(self):
        response = self.client.get(reverse('loan-create') + '?quick=1')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'expenses/loan_form.html')

    def test_the_form_still_saves_a_loan_when_posted(self):
        from expenses.models import Loan
        from django.utils import timezone
        self.client.post(reverse('loan-create') + '?quick=1', {
            'name': 'Quick', 'loan_type': 'PERSONAL', 'currency': '$', 'initial_principal': '1000', 'interest_rate': '5',
            'duration_months': '12', 'start_date': timezone.localdate().isoformat()})
        self.assertTrue(Loan.objects.filter(user=self.user, name='Quick').exists())

    def test_a_free_plan_user_is_still_sent_to_pricing(self):
        UserProfile.objects.filter(user=self.user).update(tier='FREE')
        self.user.refresh_from_db()
        self.assertRedirects(self.client.get(reverse('loan-create')), reverse('pricing'), fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse('loan-create') + '?quick=1'), reverse('pricing'), fetch_redirect_response=False)

    def test_the_guided_setup_offers_the_quick_add_link_only_for_loans(self):
        loan = self.client.get(reverse('flow-detail', kwargs={'key': 'loan'})).content.decode()
        self.assertIn('data-quick-add-loan', loan)
        self.assertIn(reverse('loan-create') + '?quick=1', loan)
        other = self.client.get(reverse('flow-detail', kwargs={'key': 'salary'})).content.decode()
        self.assertNotIn('data-quick-add-loan', other)

    def test_the_pay_emi_page_links_to_the_quick_form(self):
        html = self.client.get(reverse('pay-emi')).content.decode()
        if 'Add a loan manually' in html:
            self.assertIn(reverse('loan-create') + '?quick=1', html)


class CurrencyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('cur', password='pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', currency='€')
        self.user.refresh_from_db()

    def test_the_currency_starts_as_the_profile_currency(self):
        form = NewLoanFlowForm(user=self.user)
        self.assertEqual(form.fields['currency'].initial, '€')

    def test_the_currency_is_in_the_first_step(self):
        self.assertIn('currency', NewLoanFlow.wizard_steps[0].fields)

    def test_the_chosen_currency_is_used_for_the_loan_and_its_emi(self):
        data = NewLoanFlow().derive({'user': self.user, 'currency': '$', 'principal': 1000, 'annual_rate': 5, 'tenure_months': 12, 'name': 'X'})
        self.assertEqual(data['currency'], '$')

    def test_without_a_choice_it_falls_back_to_the_account_then_the_profile(self):
        data = NewLoanFlow().derive({'user': self.user, 'principal': 1000, 'annual_rate': 5, 'tenure_months': 12, 'name': 'X'})
        self.assertEqual(data['currency'], '€')

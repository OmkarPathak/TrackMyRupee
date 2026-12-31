"""What the pages give static/js/moments.js to work with, and the line a finished loan earns."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone, translation

from expenses.models import Account, Expense, Loan, LoanInterestRate, LoanRepayment, RecurringTransaction, UserProfile

D = Decimal


class MomentsMarkupTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('moments', password='pw')
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE', has_seen_tutorial=True, tier='PRO', is_lifetime=True)
        self.today = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='BANK', balance=D(50000), currency='₹')
        self.client.force_login(self.user)

    def loan(self, frequency='MONTHLY', paid_days_ago=2, paid=D(90000)):
        start = self.today - timedelta(days=300)
        loan = Loan.objects.create(user=self.user, name='Bike loan', loan_type='PERSONAL', initial_principal=D(90000), duration_months=12,
                                   start_date=start, currency='₹', repayment_type='EMI')
        LoanInterestRate.objects.create(loan=loan, interest_rate=D(9), effective_date=start)
        if frequency:
            RecurringTransaction.objects.create(user=self.user, transaction_type='LOAN', loan=loan, account=self.bank, amount=D(7870), description=f'EMI {loan.pk}',
                                                frequency=frequency, start_date=start, next_due_date=self.today + timedelta(days=20), currency='₹')
        LoanRepayment.objects.create(loan=loan, from_account=self.bank, amount=paid, principal_portion=paid, interest_portion=0,
                                     date=self.today - timedelta(days=paid_days_ago))
        return loan

    def page(self, loan):
        return self.client.get(reverse('loan-detail', args=[loan.uuid]), follow=True).content.decode()

    def test_a_finished_loan_gives_its_emi_back(self):
        html = self.page(self.loan())
        self.assertIn('₹7,870 a month is yours again.', html)
        self.assertIn('class="tmr-done"', html)
        self.assertIn('data-is-done="1"', html)

    def test_no_line_when_it_would_not_be_true(self):
        for case in ({'paid': D(80000)}, {'frequency': None}, {'frequency': 'YEARLY'}, {'paid_days_ago': 60}):
            with self.subTest(case):
                html = self.page(self.loan(**case))
                self.assertNotIn('id="loan-freed"', html)
                self.assertEqual('class="tmr-done"' in html, 'paid' not in case)

    def test_home_marks_its_figures_and_rows(self):
        expense = Expense.objects.create(user=self.user, amount=D(500), base_amount=D(500), currency='₹', account=self.bank, description='Tea',
                                         category='Food', date=self.today)
        html = self.client.get(reverse('home'), follow=True).content.decode()
        self.assertIn(f'data-moments="{self.user.pk}:home"', html)
        self.assertIn(f'data-row="e{expense.pk}"', html)
        self.assertIn('data-roll="stat-spent"', html)

    def test_only_a_credit_card_can_be_cleared(self):
        card = Account.objects.create(user=self.user, name='Card', account_type='CREDIT_CARD', balance=D(-900), currency='₹')
        self.assertContains(self.client.get(reverse('account-detail', args=[card.uuid])), 'data-is-done="0"')
        self.assertNotContains(self.client.get(reverse('account-detail', args=[self.bank.uuid])), 'data-done')

    def test_the_new_words_are_translated(self):
        for language, start in (('hi', 'हर महीने'), ('mr', 'दर महिन्याला')):
            with translation.override(language):
                text = translation.gettext('%(cur)s%(amount)s a month is yours again.')
                self.assertTrue(text.startswith(start), text)

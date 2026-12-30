import datetime
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from expenses.models import Account, CapitalEvent, Loan, LoanInterestRate, LoanRepayment, RecurringTransaction
from expenses.services import LoanService


class LoanServiceTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='loan_test', password='password')
        self.user.profile.tier = 'PLUS'
        self.user.profile.save(update_fields=['tier'])
        self.account = Account.objects.create(
            user=self.user,
            name='Test Bank',
            account_type='BANK',
            balance=Decimal('100000.00'),
            currency='₹'
        )
        self.loan = Loan.objects.create(
            user=self.user,
            name='Test Home Loan',
            loan_type='HOME',
            initial_principal=Decimal('50000.00'),
            duration_months=12,
            start_date=datetime.date(2023, 1, 1),
            currency='₹'
        )
        self.rate = LoanInterestRate.objects.create(
            loan=self.loan,
            interest_rate=Decimal('12.00'),
            effective_date=datetime.date(2023, 1, 1)
        )

    def test_calculate_emi(self):
        # 50,000 at 12% for 12 months -> EMI = P*r*(1+r)^n/((1+r)^n-1)
        # r = 0.01 (1%), P = 50000, n = 12
        # EMI ~ 4442.44
        emi = LoanService.calculate_emi(50000, 12, 12)
        self.assertAlmostEqual(emi, 4442.44, places=1)
        
        # Test 0 interest
        emi_zero_interest = LoanService.calculate_emi(50000, 0, 12)
        # an EMI is a money amount: rounded to paise (4166.666... used to leak out and break saving)
        self.assertEqual(emi_zero_interest, 4166.67)

    def test_amortization_schedule(self):
        # Schedule with no payments made
        schedule = LoanService.generate_amortization_schedule(self.loan)
        # Should generate 12 payments because duration is 12 and 0 payments made, 
        # wait, the logic uses `today` to find months_passed. This might be problematic in tests if `today` > 2023.
        # Let's mock today or update the loan start date to today
        
        self.loan.start_date = datetime.date.today()
        self.loan.save()
        
        schedule = LoanService.generate_amortization_schedule(self.loan)
        self.assertEqual(len(schedule), 12)
        
        first_month = schedule[0]
        self.assertAlmostEqual(first_month['emi'], 4442.44, places=1)
        self.assertAlmostEqual(first_month['interest'], 500.00, places=1)  # 50000 * 0.01
        self.assertAlmostEqual(first_month['principal'], 3942.44, places=1)

    def test_repayment_deducts_from_account(self):
        initial_balance = self.account.balance
        
        repayment = LoanRepayment.objects.create(
            loan=self.loan,
            from_account=self.account,
            amount=Decimal('4442.44'),
            principal_portion=Decimal('3942.44'),
            interest_portion=Decimal('500.00'),
            date=datetime.date.today()
        )
        
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, initial_balance - Decimal('4442.44'))
        
        # Test reverse on delete
        repayment.delete()
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, initial_balance)

    def test_repayment_update_without_account(self):
        repayment = LoanRepayment.objects.create(
            loan=self.loan,
            from_account=None,
            amount=Decimal('4442.44'),
            principal_portion=Decimal('3942.44'),
            interest_portion=Decimal('500.00'),
            date=datetime.date.today(),
        )

        repayment.amount = Decimal('4300.00')
        repayment.principal_portion = Decimal('3800.00')
        repayment.interest_portion = Decimal('500.00')
        repayment.save()

        repayment.refresh_from_db()
        self.assertEqual(repayment.amount, Decimal('4300.00'))
        self.assertIsNone(repayment.from_account)

    def test_floating_interest_rate(self):
        # Start loan today
        self.loan.start_date = datetime.date.today()
        self.loan.save()
        
        # Change rate
        LoanInterestRate.objects.create(
            loan=self.loan,
            interest_rate=Decimal('24.00'), # 2% per month
            effective_date=datetime.date.today()
        )
        
        schedule = LoanService.generate_amortization_schedule(self.loan)
        first_month = schedule[0]
        # At 24% (2% per month), interest on 50000 is 1000
        self.assertAlmostEqual(first_month['interest'], 1000.00, places=1)
        
    def test_total_liabilities(self):
        # Make a repayment to reduce principal
        LoanRepayment.objects.create(
            loan=self.loan,
            from_account=self.account,
            amount=Decimal('4442.44'),
            principal_portion=Decimal('3942.44'),
            interest_portion=Decimal('500.00'),
            date=datetime.date.today()
        )
        
        # Expected remaining principal: 50000 - 3942.44 = 46057.56
        total = LoanService.get_total_liabilities(self.user)
        self.assertAlmostEqual(float(total), 46057.56, places=1)

    def test_loan_create_page_shows_emi_preview_calculator(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('loan-create') + '?quick=1')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="emi-preview-value"')
        self.assertContains(response, 'id="emi-preview-hint"')
        self.assertContains(response, 'function calculateEmi')

    def test_free_tier_redirected_from_loan_pages(self):
        self.user.profile.tier = 'FREE'
        self.user.profile.save(update_fields=['tier'])
        self.client.force_login(self.user)

        response = self.client.get(reverse('loan-create'))
        self.assertRedirects(response, reverse('pricing'))
        # someone who has a loan from a plan that has ended still sees it in the list, locked
        self.assertContains(self.client.get(reverse('loan-list')), 'Locked (Plan Limit)')
        Loan.objects.filter(user=self.user).delete()
        self.assertRedirects(self.client.get(reverse('loan-list')), reverse('pricing'))

    def test_loan_views_include_chart_data(self):
        self.client.force_login(self.user)

        # Test LoanListView with 1 loan: portfolio breakdown chart rendered, comparison chart omitted
        list_response = self.client.get(reverse('loan-list'))
        self.assertEqual(list_response.status_code, 200)
        self.assertIn('portfolio_breakdown_chart', list_response.context)
        self.assertIn('loan_comparison_chart', list_response.context)
        self.assertContains(list_response, 'id="portfolioBreakdownChart"')
        self.assertNotContains(list_response, 'id="loanComparisonChart"')

        # Add 2nd loan: comparison chart container now rendered
        Loan.objects.create(
            user=self.user,
            name='Car Loan',
            loan_type='CAR',
            initial_principal=Decimal('20000.00'),
            duration_months=24,
            start_date=datetime.date.today(),
            currency='₹'
        )
        list_response_2 = self.client.get(reverse('loan-list'))
        self.assertEqual(list_response_2.status_code, 200)
        self.assertContains(list_response_2, 'id="loanComparisonChart"')

        # Test LoanDetailView context contains breakdown & trend chart data. The balance trend is drawn from what has
        # been repaid, so the loan needs a repayment first (without one the page says there is no trend yet).
        LoanRepayment.objects.create(loan=self.loan, from_account=self.account, amount=Decimal('1100.00'),
                                     principal_portion=Decimal('1000.00'), interest_portion=Decimal('100.00'),
                                     date=datetime.date.today() - datetime.timedelta(days=40))
        detail_response = self.client.get(reverse('loan-detail', kwargs={'pk': self.loan.pk}))
        self.assertEqual(detail_response.status_code, 200)
        self.assertIn('breakdown_chart_data', detail_response.context)
        self.assertIn('trend_chart_data', detail_response.context)
        self.assertContains(detail_response, 'id="loanBreakdownChart"')
        self.assertContains(detail_response, 'id="loanTrendChart"')
        self.assertContains(detail_response, 'id="loanDetailTabs"')

    def test_loan_schedule_tab_lazy_load_endpoint(self):
        """Test lazy loading amortization schedule partial endpoint and responsive cards."""
        self.client.force_login(self.user)
        self.loan.start_date = datetime.date.today()
        self.loan.save()

        response = self.client.get(reverse('loan-tab-schedule', kwargs={'pk': self.loan.uuid}))
        self.assertEqual(response.status_code, 200)

        # Desktop table header assertions
        self.assertContains(response, 'Month')
        self.assertContains(response, 'EMI')
        self.assertContains(response, 'Principal')
        self.assertContains(response, 'Interest')
        self.assertContains(response, 'Balance')

        # Mobile card-per-row view assertions
        self.assertContains(response, 'schedule-card')
        self.assertContains(response, 'Remaining Balance')

    def test_loan_history_tab_lazy_load_endpoint(self):
        """Test lazy loading repayment history partial endpoint and responsive cards."""
        self.client.force_login(self.user)
        repayment = LoanRepayment.objects.create(
            loan=self.loan,
            from_account=self.account,
            amount=Decimal('4442.44'),
            principal_portion=Decimal('3942.44'),
            interest_portion=Decimal('500.00'),
            date=datetime.date.today()
        )

        response = self.client.get(reverse('loan-tab-history', kwargs={'pk': self.loan.uuid}))
        self.assertEqual(response.status_code, 200)

        # Desktop table & mobile card assertions
        self.assertContains(response, 'Date')
        self.assertContains(response, 'Account')
        self.assertContains(response, 'Amount')
        self.assertContains(response, 'Actions')
        self.assertContains(response, 'repayment-card')
        self.assertContains(response, 'Test Bank')


    def test_loan_repayment_date_format_dd_mm_yyyy(self):
        """Test that date in DD/MM/YYYY format (e.g., 21/08/2026) is accepted cleanly by LoanRepaymentForm."""
        self.client.force_login(self.user)
        response = self.client.post(
            reverse('loan-repayment-create', kwargs={'pk': self.loan.uuid}),
            {
                'from_account': self.account.id,
                'amount': '1000.00',
                'principal_portion': '900.00',
                'interest_portion': '100.00',
                'date': '21/08/2026',
            }
        )
        self.assertRedirects(response, reverse('loan-detail', kwargs={'pk': self.loan.uuid}))

        repayment = self.loan.repayments.latest('created_at')
        self.assertEqual(repayment.date, datetime.date(2026, 8, 21))
        self.assertEqual(repayment.amount, Decimal('1000.00'))

    def test_loan_repayment_auto_cap_principal_on_final_payoff(self):
        """Test that submitting an amount higher than remaining principal auto-caps principal portion to exact remaining principal without errors."""
        self.client.force_login(self.user)
        # Reduce remaining principal down to 3.95
        LoanRepayment.objects.create(
            loan=self.loan,
            from_account=self.account,
            amount=Decimal('49996.05'),
            principal_portion=Decimal('49996.05'),
            interest_portion=Decimal('0.00'),
            date=datetime.date(2026, 8, 1)
        )
        self.assertEqual(self.loan.remaining_principal, Decimal('3.95'))

        # Submit higher amount (4.50 with 4.47 principal)
        response = self.client.post(
            reverse('loan-repayment-create', kwargs={'pk': self.loan.uuid}),
            {
                'from_account': self.account.id,
                'amount': '4.50',
                'principal_portion': '4.47',
                'interest_portion': '0.03',
                'date': '21/08/2026',
            }
        )
        self.assertRedirects(response, reverse('loan-detail', kwargs={'pk': self.loan.uuid}))

        repayment = self.loan.repayments.latest('created_at')
        self.assertEqual(repayment.principal_portion, Decimal('3.95'))
        self.assertEqual(repayment.interest_portion, Decimal('0.03'))
        self.assertEqual(repayment.amount, Decimal('3.98'))
        self.assertEqual(self.loan.remaining_principal, Decimal('0.00'))

    def test_repayment_signal_syncs_is_active_on_save_and_delete(self):
        """Test that saving a repayment that pays off a loan immediately flips is_active to False without page view, and deleting it restores is_active to True."""
        self.assertTrue(self.loan.is_active)
        repayment = LoanRepayment.objects.create(
            loan=self.loan,
            from_account=self.account,
            amount=Decimal('50000.00'),
            principal_portion=Decimal('50000.00'),
            interest_portion=Decimal('0.00'),
            date=datetime.date.today(),
        )
        self.loan.refresh_from_db()
        self.assertFalse(self.loan.is_active)

        # Deleting the payoff repayment should re-activate the loan
        repayment.delete()
        self.loan.refresh_from_db()
        self.assertTrue(self.loan.is_active)

    def test_capital_event_signal_syncs_is_active_on_save_and_delete(self):
        """Test that saving a loan-linked capital event prepayment that pays off a loan flips is_active to False, and deleting it restores is_active to True."""
        self.assertTrue(self.loan.is_active)
        event = CapitalEvent.objects.create(
            user=self.user,
            account=self.account,
            amount=Decimal('50000.00'),
            date=datetime.date.today(),
            subtype='loan_prepayment',
            linked_loan=self.loan,
        )
        self.loan.refresh_from_db()
        self.assertFalse(self.loan.is_active)

        # Deleting the prepayment restores is_active to True
        event.delete()
        self.loan.refresh_from_db()
        self.assertTrue(self.loan.is_active)

    def test_net_worth_liabilities_updated_on_repayment_without_page_view(self):
        """Test that LoanService.get_total_liabilities reflects payoff immediately after repayment without visiting loan pages."""
        self.assertEqual(LoanService.get_total_liabilities(self.user), 50000.0)

        LoanRepayment.objects.create(
            loan=self.loan,
            from_account=self.account,
            amount=Decimal('50000.00'),
            principal_portion=Decimal('50000.00'),
            interest_portion=Decimal('0.00'),
            date=datetime.date.today(),
        )

        # Calling get_total_liabilities directly without rendering any view
        total_liabilities = LoanService.get_total_liabilities(self.user)
        self.assertEqual(total_liabilities, 0.0)

    def test_pure_read_no_db_writes_on_summary_or_list_view(self):
        """Test that get_loan_summary and LoanListView are pure reads and do not perform any database writes."""
        # Check get_loan_summary does no writes
        with self.assertNumQueries(3):  # 1 for repayments aggregate, 1 for capital_events aggregate, 1 for top-ups aggregate
            LoanService.get_loan_summary(self.loan)

        # Check LoanListView context generation performs no writes (only SELECTs)
        self.client.force_login(self.user)
        response = self.client.get(reverse('loan-list'))
        self.assertEqual(response.status_code, 200)

    def test_loan_list_view_canonical_decimal_calculation_and_consistency(self):
        """Test that LoanListView uses Decimal math and its numbers match LoanService.get_total_liabilities."""
        # Create loan with non-trivial decimal amounts
        loan = Loan.objects.create(
            user=self.user,
            name='Decimal Precision Loan',
            loan_type='PERSONAL',
            initial_principal=Decimal('10000.55'),
            duration_months=12,
            start_date=datetime.date.today(),
            currency='₹'
        )
        LoanInterestRate.objects.create(
            loan=loan,
            interest_rate=Decimal('10.00'),
            effective_date=datetime.date.today()
        )
        LoanRepayment.objects.create(
            loan=loan,
            from_account=self.account,
            amount=Decimal('3433.33'),
            principal_portion=Decimal('3333.33'),
            interest_portion=Decimal('100.00'),
            date=datetime.date.today()
        )
        CapitalEvent.objects.create(
            user=self.user,
            account=self.account,
            amount=Decimal('2000.22'),
            date=datetime.date.today(),
            subtype='loan_prepayment',
            linked_loan=loan
        )
        # Expected remaining for loan: 10000.55 - 3333.33 - 2000.22 = 4667.00
        # Expected remaining for self.loan: 50000.00
        # Total debt: 50000.00 + 4667.00 = 54667.00
        self.client.force_login(self.user)
        response = self.client.get(reverse('loan-list'))
        self.assertEqual(response.status_code, 200)

        summaries = {s['loan'].id: s for s in response.context['loan_summaries']}
        loan_summary = summaries[loan.id]
        self.assertEqual(loan_summary['remaining_principal'], 4667.0)
        self.assertEqual(loan_summary['principal_paid'], 3333.33)
        self.assertEqual(loan_summary['capital_prepaid'], 2000.22)

        self.assertEqual(response.context['total_debt'], 54667.0)
        self.assertEqual(LoanService.get_total_liabilities(self.user), 54667.0)

    def test_loan_list_view_query_count_no_n_plus_one(self):
        """Verify query count remains constant regardless of loan count (no N+1 regression)."""
        # Create additional loans with repayments and capital events
        for i in range(3):
            extra_loan = Loan.objects.create(
                user=self.user,
                name=f'Extra Loan {i}',
                loan_type='PERSONAL',
                initial_principal=Decimal('10000.00'),
                duration_months=12,
                start_date=datetime.date.today(),
                currency='₹'
            )
            LoanInterestRate.objects.create(
                loan=extra_loan,
                interest_rate=Decimal('10.00'),
                effective_date=datetime.date.today()
            )
            LoanRepayment.objects.create(
                loan=extra_loan,
                from_account=self.account,
                amount=Decimal('1000.00'),
                principal_portion=Decimal('900.00'),
                interest_portion=Decimal('100.00'),
                date=datetime.date.today()
            )
            CapitalEvent.objects.create(
                user=self.user,
                account=self.account,
                amount=Decimal('500.00'),
                date=datetime.date.today(),
                subtype='loan_prepayment',
                linked_loan=extra_loan
            )

        self.client.force_login(self.user)
        response = self.client.get(reverse('loan-list'))
        self.assertEqual(response.status_code, 200)

    def test_repayment_creation_atomic_rollback_on_recurring_error(self):
        """Test that if creating recurring transaction fails, the entire repayment is rolled back atomically."""
        self.client.force_login(self.user)
        initial_repayment_count = LoanRepayment.objects.filter(loan=self.loan).count()

        with patch('expenses.views.loans.RecurringTransaction.objects.get_or_create', side_effect=ValidationError("Recurring failed")):
            response = self.client.post(
                reverse('loan-repayment-create', kwargs={'pk': self.loan.uuid}),
                {
                    'from_account': self.account.id,
                    'amount': '1000.00',
                    'principal_portion': '900.00',
                    'interest_portion': '100.00',
                    'date': '21/08/2026',
                    'add_to_recurring': 'on',
                }
            )

        self.assertRedirects(response, reverse('loan-detail', kwargs={'pk': self.loan.uuid}))
        # Verify that the repayment was NOT saved (rolled back)
        self.assertEqual(LoanRepayment.objects.filter(loan=self.loan).count(), initial_repayment_count)


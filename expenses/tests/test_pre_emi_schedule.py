"""The EMI and the schedule of a loan paid out in stages: they start on the date the full EMI starts, run over the months
left of the term, and are worked out on the money actually paid out (not the whole sanctioned amount)."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.flows.loan import NewLoanFlow
from expenses.models import Loan, LoanDisbursement, LoanTopUp
from expenses.services import LoanService, _add_months
from expenses.tests.test_pre_emi import Base

D = Decimal


class BasisTests(Base):
    """start 10 Jan 2026, 240-month tenure counted from the full EMI on 5 Apr 2026, 40 lakh sanctioned, 10 lakh paid out"""

    def test_the_tenure_counts_from_the_full_emi_date(self):
        """A 240 month tenure is 240 EMIs, whenever the full EMI starts: the interest-only months are not part of it."""
        self.assertEqual(LoanService.staged_emi_months(date(2026, 1, 10), 240, date(2026, 4, 5)), 240)
        self.assertEqual(LoanService.staged_emi_months(date(2026, 1, 10), 240, date(2026, 1, 10)), 240)
        self.assertEqual(LoanService.staged_emi_months(date(2026, 1, 10), 12, date(2030, 1, 1)), 12)

    def test_there_is_always_at_least_one_emi(self):
        self.assertEqual(LoanService.staged_emi_months(date(2026, 1, 10), 0, date(2030, 1, 1)), 1)

    def test_before_the_full_emi_starts_the_basis_is_the_money_paid_out(self):
        loan = self.staged_loan()
        basis = LoanService.emi_basis(loan, today=date(2026, 2, 1))
        self.assertTrue(basis['staged'])
        self.assertEqual(basis['principal'], D('1000000.00'))
        self.assertEqual(basis['undisbursed'], D('3000000.00'))
        self.assertEqual((basis['months'], basis['first_date']), (240, date(2026, 4, 5)))

    def test_a_later_stage_raises_the_basis(self):
        loan = self.staged_loan()
        LoanDisbursement.objects.create(loan=loan, account=self.bank, amount=D('1500000'), date=date(2026, 2, 20))
        loan = Loan.objects.get(pk=loan.pk)
        self.assertEqual(LoanService.emi_basis(loan, today=date(2026, 3, 1))['principal'], D('2500000.00'))

    def test_a_deleted_stage_does_not_count(self):
        loan = self.staged_loan()
        extra = LoanDisbursement.objects.create(loan=loan, account=self.bank, amount=D('1500000'), date=date(2026, 2, 20))
        LoanDisbursement.objects.filter(pk=extra.pk).update(is_deleted=True)
        self.assertEqual(LoanService.emi_basis(Loan.objects.get(pk=loan.pk), today=date(2026, 3, 1))['principal'], D('1000000.00'))

    def test_a_loan_fully_paid_out_is_on_the_whole_amount(self):
        loan = self.staged_loan(first=D('4000000'))
        basis = LoanService.emi_basis(loan, today=date(2026, 2, 1))
        self.assertEqual((basis['principal'], basis['undisbursed']), (D('4000000.00'), D('0.00')))

    def test_a_loan_with_no_payout_recorded_falls_back_to_what_is_owed(self):
        loan = self.staged_loan(first=None)
        self.assertEqual(LoanService.emi_basis(loan, today=date(2026, 2, 1))['principal'], D('4000000.00'))

    def test_a_top_up_is_not_counted_as_undisbursed(self):
        loan = self.staged_loan(first=D('4000000'))
        LoanTopUp.objects.create(loan=loan, amount=D('500000'), date=date(2026, 2, 1))
        loan = Loan.objects.get(pk=loan.pk)
        basis = LoanService.emi_basis(loan, today=date(2026, 2, 1))
        self.assertEqual(basis['undisbursed'], D('0.00'))
        self.assertEqual(basis['principal'], D('4500000.00'))

    def test_once_the_full_emi_has_started_the_months_count_down_from_its_date(self):
        loan = self.staged_loan(first=D('4000000'))
        basis = LoanService.emi_basis(loan, today=date(2026, 7, 20))
        self.assertEqual((basis['months'], basis['first_date']), (240 - 4, date(2026, 8, 5)))          # (the EMIs of Apr, May, Jun and Jul 5 are already due)

    def test_the_emi_due_today_counts_as_paid_but_not_the_one_due_tomorrow(self):
        loan = self.staged_loan(first=D('4000000'))
        self.assertEqual(LoanService.emi_basis(loan, today=date(2026, 7, 5))['first_date'], date(2026, 8, 5))
        self.assertEqual(LoanService.emi_basis(loan, today=date(2026, 7, 4))['first_date'], date(2026, 7, 5))

    def test_a_loan_paid_out_at_once_is_unchanged(self):
        loan = Loan.objects.create(user=self.user, name='Car', loan_type='CAR', initial_principal=D('500000'), duration_months=60,
                                   start_date=date(2026, 1, 10), currency='₹')
        basis = LoanService.emi_basis(loan, today=date(2026, 3, 20))
        self.assertEqual((basis['staged'], basis['months'], basis['first_date'], basis['principal']),
                         (False, 58, date(2026, 4, 10), D('500000.00')))          # (10 Feb and 10 Mar have gone by)

    def test_months_left_and_the_suggested_emi_use_the_basis(self):
        loan = self.staged_loan()
        self.assertEqual(LoanService.months_left(loan, date(2026, 2, 1)), 240)
        suggestion = LoanService.suggest_emi(loan, date(2026, 2, 1))
        self.assertEqual(suggestion['months'], 240)
        self.assertEqual(suggestion['remaining'], D('1000000.00'))
        self.assertEqual(suggestion['emi'], D(str(LoanService.calculate_emi(D('1000000'), D('12'), 240))).quantize(D('0.01')))


class ScheduleTests(Base):
    def loan_for_today(self, first=D('1000000'), emi_in=70):
        today = timezone.localdate()
        return self.staged_loan(start=today - timedelta(days=20), emi_start=today + timedelta(days=emi_in), first=first)

    def test_the_schedule_starts_on_the_full_emi_date_and_runs_the_months_left(self):
        loan = self.loan_for_today()
        schedule = LoanService.generate_amortization_schedule(loan)
        expected = LoanService.staged_emi_months(loan.start_date, loan.total_duration_months, loan.emi_start_date)
        self.assertEqual(len(schedule), expected)
        self.assertEqual(schedule[0]['date'], loan.emi_start_date)
        self.assertEqual(schedule[1]['date'], _add_months(loan.emi_start_date, 1))

    def test_the_schedule_pays_back_exactly_the_money_paid_out(self):
        loan = self.loan_for_today()
        schedule = LoanService.generate_amortization_schedule(loan)
        self.assertAlmostEqual(sum(row['principal'] for row in schedule), 1000000.0, delta=1)
        self.assertEqual(schedule[-1]['balance'], 0)

    def test_the_emi_is_on_the_money_paid_out(self):
        loan = self.loan_for_today()
        schedule = LoanService.generate_amortization_schedule(loan)
        months = len(schedule)
        self.assertEqual(schedule[0]['emi'], float(D(str(LoanService.calculate_emi(D('1000000'), D('12'), months))).quantize(D('0.01'))))

    def test_the_emi_grows_with_the_stages(self):
        small = LoanService.generate_amortization_schedule(self.loan_for_today())[0]['emi']
        full = LoanService.generate_amortization_schedule(self.loan_for_today(first=D('4000000')))[0]['emi']
        self.assertGreater(full, small * 3.9)

    def test_only_the_money_paid_out_is_owed(self):
        loan = Loan.objects.get(pk=self.loan_for_today().pk)
        summary = LoanService.get_loan_summary(loan)
        self.assertEqual((summary['remaining_principal'], summary['undisbursed']), (1000000.0, 3000000.0))

    def test_the_extra_emi_saving_uses_the_basis(self):
        loan = self.loan_for_today(first=D('4000000'))
        savings = LoanService.calculate_extra_emi_savings(loan)
        self.assertIsNotNone(savings)
        self.assertGreater(savings['months_saved'], 0)


    def test_the_schedule_tab_lists_the_emis_from_the_full_emi_date(self):
        loan = self.loan_for_today()
        html = self.client.get(reverse('loan-tab-schedule', kwargs={'pk': loan.uuid})).content.decode()
        self.assertIn(loan.emi_start_date.strftime('%b %Y'), html)


class FlowTests(Base):
    def derived(self, **extra):
        data = {'user': self.user, 'principal': D('4000000'), 'annual_rate': D('12'), 'tenure_months': 240,
                'start_date': date(2026, 1, 10), 'name': 'Plot', 'loan_payout': 'STAGES', 'emi_start_date': date(2026, 4, 5)}
        data.update(extra)
        return NewLoanFlow().derive(data)

    def test_the_flows_emi_is_for_the_months_after_the_full_emi_date(self):
        data = self.derived()
        self.assertEqual(data['emi_tenure'], 240)

    def test_a_loan_paid_out_at_once_keeps_the_whole_tenure(self):
        data = self.derived(loan_payout='ALL', emi_start_date=None)
        self.assertEqual(data['emi_tenure'], 240)

    def test_the_recurring_emi_is_worked_out_on_the_first_payout_over_those_months(self):
        steps = NewLoanFlow().plan(self.derived(create_repayment_schedule=True, payment_account=self.bank, first_payout_amount=D('1000000')))
        emi_step = next(s for s in steps if s.key == 'emi')
        expected = D(str(LoanService.calculate_repayment(D('1000000'), D('12'), 240, 'EMI')))
        self.assertEqual(D(str(emi_step.fields['amount'])), expected)

    def test_the_headline_and_the_review_card_use_the_same_months(self):
        flow = NewLoanFlow()
        preview = flow.preview(self.user, {'principal': D('4000000'), 'annual_rate': D('12'), 'tenure_months': 240,
                                           'start_date': date(2026, 1, 10), 'loan_payout': 'STAGES', 'emi_start_date': date(2026, 4, 5),
                                           'first_payout_amount': D('1000000'), 'create_repayment_schedule': False})
        self.assertEqual(preview['headline'], LoanService.calculate_repayment(D('1000000'), D('12'), 240, 'EMI'))


class EmiCardTests(Base):
    def page(self, loan):
        return self.client.get(reverse('loan-detail', kwargs={'pk': loan.uuid}))

    def staged_with_schedule(self, emi_start, first):
        from expenses.models import RecurringTransaction
        today = timezone.localdate()
        loan = self.staged_loan(start=today - timedelta(days=100), emi_start=emi_start, first=first)
        RecurringTransaction.objects.create(user=self.user, transaction_type='LOAN', amount=D('37000'), currency='₹', account=self.bank,
                                            loan=loan, frequency='MONTHLY', start_date=emi_start, description='Loan EMI: Home')
        return loan

    def test_no_new_emi_is_offered_before_the_full_emi_starts(self):
        today = timezone.localdate()
        loan = self.staged_with_schedule(today + timedelta(days=30), D('1000000'))
        self.assertIsNone(self.page(loan).context['emi_card']['suggestion'])

    def test_the_emi_is_offered_once_it_has_started_if_it_differs(self):
        today = timezone.localdate()
        loan = self.staged_with_schedule(today - timedelta(days=10), D('1000000'))
        card = self.page(loan).context['emi_card']
        self.assertIsNotNone(card['suggestion'])
        self.assertTrue(card['offer'])


class BankStatementTests(Base):
    """An HDFC account: 63,79,974 sanctioned for 180 months from 30 Sep 2026, 17,94,616 paid out so far, the first
    installment on 1 Oct 2026, 8.45%. The bank's EMI is 17,620 and its last installment is on 30 Sep 2041."""

    def flow_data(self):
        return NewLoanFlow().derive({
            'user': self.user, 'principal': D('6379974'), 'annual_rate': D('8.45'), 'tenure_months': 180, 'start_date': date(2026, 9, 30),
            'name': 'HDFC', 'loan_payout': 'STAGES', 'emi_start_date': date(2026, 10, 1), 'first_payout_amount': D('1794616'),
            'create_repayment_schedule': True, 'payment_account': self.bank})

    def test_there_are_180_emis(self):
        self.assertEqual(LoanService.staged_emi_months(date(2026, 9, 30), 180, date(2026, 10, 1)), 180)

    def test_the_emi_is_the_banks(self):
        emi_step = next(s for s in NewLoanFlow().plan(self.flow_data()) if s.key == 'emi')
        self.assertEqual(D(str(emi_step.fields['amount'])).quantize(D('1')), D('17620'))

    def test_the_review_headline_is_the_banks_emi_too(self):
        preview = NewLoanFlow().preview(self.user, {
            'principal': D('6379974'), 'annual_rate': D('8.45'), 'tenure_months': 180, 'start_date': date(2026, 9, 30),
            'loan_payout': 'STAGES', 'emi_start_date': date(2026, 10, 1), 'first_payout_amount': D('1794616'), 'create_repayment_schedule': False})
        self.assertEqual(round(preview['headline']), 17620)

    def test_the_schedule_is_the_banks_before_any_emi_is_due(self):
        loan = Loan.objects.create(user=self.user, name='HDFC', loan_type='HOME', initial_principal=D('6379974'), duration_months=180,
                                   start_date=date(2026, 9, 30), currency='₹', pre_emi_enabled=True, emi_start_date=date(2026, 10, 1),
                                   pre_emi_day=5, pre_emi_account=self.bank)
        from expenses.models import LoanInterestRate
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('8.45'), effective_date=date(2026, 9, 30))
        LoanDisbursement.objects.create(loan=loan, account=self.bank, amount=D('1794616'), date=date(2026, 9, 30))
        basis = LoanService.emi_basis(loan, today=date(2026, 9, 30))
        self.assertEqual((basis['months'], basis['first_date'], basis['principal']), (180, date(2026, 10, 1), D('1794616.00')))
        self.assertEqual(round(LoanService.calculate_emi(basis['principal'], D('8.45'), basis['months'])), 17620)


class PostingTests(Base):
    """The recurring EMI of a loan paid out in stages splits each payment on the money paid out by then."""

    def hdfc(self):
        from expenses.models import LoanInterestRate, RecurringTransaction
        loan = Loan.objects.create(user=self.user, name='HDFC', loan_type='HOME', initial_principal=D('6379974'), duration_months=180,
                                   start_date=date(2026, 9, 30), currency='₹', pre_emi_enabled=True, emi_start_date=date(2026, 10, 1),
                                   pre_emi_day=5)
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('8.45'), effective_date=date(2026, 9, 30))
        LoanDisbursement.objects.create(loan=loan, account=self.bank, amount=D('1794616'), date=date(2026, 9, 30))
        rt = RecurringTransaction.objects.create(
            user=self.user, transaction_type='LOAN', amount=D('17619.74'), currency='₹', account=self.bank, loan=loan,
            frequency='MONTHLY', start_date=date(2026, 10, 1), description='Loan EMI: HDFC')
        return loan, rt

    def test_schedule_stays_active_and_interest_is_on_money_paid_out(self):
        from expenses.models import LoanRepayment
        from expenses.views.mixins import process_user_recurring_transactions
        loan, rt = self.hdfc()
        process_user_recurring_transactions(self.user)
        rt.refresh_from_db()
        self.assertTrue(rt.is_active)
        first = LoanRepayment.objects.filter(loan=loan, pre_emi_period_end__isnull=True).order_by('date').first()
        if first:   # today is past the first EMI date
            self.assertEqual(first.interest_portion.quantize(D('1')), D('12637'))
            self.assertGreater(first.principal_portion, 0)

    def test_the_first_emi_posts_even_when_the_last_pre_emi_interest_is_dated_the_same_day(self):
        from expenses.models import LoanRepayment
        from expenses.pre_emi import PreEmiService
        from expenses.views.mixins import process_user_recurring_transactions
        loan, rt = self.hdfc()
        loan.pre_emi_account = self.bank
        loan.save()
        PreEmiService.post_due(loan)
        self.assertTrue(LoanRepayment.objects.filter(loan=loan, date=date(2026, 10, 1), pre_emi_period_end__isnull=False).exists())
        process_user_recurring_transactions(self.user)
        self.assertTrue(LoanRepayment.objects.filter(loan=loan, date=date(2026, 10, 1), pre_emi_period_end__isnull=True,
                                                     amount=D('17619.74')).exists())


class ScheduleDatesTests(Base):
    def test_a_31st_does_not_drift_to_the_28th_after_february(self):
        from expenses.models import LoanInterestRate
        loan = Loan.objects.create(user=self.user, name='Car', loan_type='CAR', initial_principal=D('120000'), duration_months=60,
                                   start_date=timezone.localdate() - timedelta(days=1), currency='₹')
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('9'), effective_date=loan.start_date)
        rows = LoanService.generate_amortization_schedule(loan)
        self.assertEqual(rows[1]['date'], _add_months(rows[0]['date'], 1))
        self.assertEqual(rows[5]['date'], _add_months(rows[0]['date'], 5))


class LongInterestOnlyStretchTests(Base):
    """63,79,974 sanctioned, 17,94,616 paid out, 5 Nov 2026 start, the full EMI only from 9 Jan 2029, 180 months: the bank's
    EMI of 17,620 is 180 EMIs at 8.45%, and after the rate went to 8.7% it kept the EMI and ran 184 months."""

    def loan(self):
        from expenses.models import LoanInterestRate
        loan = Loan.objects.create(user=self.user, name='Commercial', loan_type='OTHER', initial_principal=D('6379974'), duration_months=180,
                                   start_date=date(2026, 11, 5), currency='₹', pre_emi_enabled=True, emi_start_date=date(2029, 1, 9),
                                   pre_emi_day=5, pre_emi_account=self.bank)
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('8.45'), effective_date=date(2026, 11, 5))
        LoanDisbursement.objects.create(loan=loan, account=self.bank, amount=D('1794616'), date=date(2026, 11, 5))
        return loan

    def test_the_emi_is_the_banks_and_the_loan_runs_180_emis_from_the_full_emi_date(self):
        loan = self.loan()
        basis = LoanService.emi_basis(loan, today=date(2026, 12, 9))
        self.assertEqual((basis['months'], basis['first_date']), (180, date(2029, 1, 9)))
        self.assertEqual(round(LoanService.calculate_emi(basis['principal'], D('8.45'), basis['months'])), 17620)

    def test_keeping_the_emi_after_the_rate_rise_runs_about_184_months(self):
        loan = self.loan()
        basis = LoanService.emi_basis(loan, today=date(2026, 12, 9))
        n = LoanService.months_to_repay(basis['principal'], D('8.7'), D('17620'))
        self.assertIn(n, (185, 186))               # (the bank says 184: its figure includes EMIs already paid)


class TenureFromInTheFlowTests(Base):
    def derive(self, **extra):
        data = {'user': self.user, 'principal': D('6379974'), 'annual_rate': D('8.45'), 'tenure_months': 180, 'start_date': date(2026, 11, 5),
                'name': 'L', 'loan_payout': 'STAGES', 'emi_start_date': date(2029, 1, 9), 'first_payout_amount': D('1794616'),
                'create_repayment_schedule': False}
        data.update(extra)
        return NewLoanFlow().derive(data)

    def test_the_first_emi_is_the_default_and_the_loan_start_is_a_choice(self):
        self.assertEqual(self.derive()['emi_tenure'], 180)
        self.assertEqual(self.derive(tenure_from='EMI')['emi_tenure'], 180)
        self.assertEqual(self.derive(tenure_from='START')['emi_tenure'], 154)

    def test_the_review_headline_follows_the_choice(self):
        base = {'principal': D('6379974'), 'annual_rate': D('8.45'), 'tenure_months': 180, 'start_date': date(2026, 11, 5),
                'loan_payout': 'STAGES', 'emi_start_date': date(2029, 1, 9), 'first_payout_amount': D('1794616'), 'create_repayment_schedule': False}
        self.assertEqual(round(NewLoanFlow().preview(self.user, {**base, 'tenure_from': 'EMI'})['headline']), 17620)
        self.assertEqual(round(NewLoanFlow().preview(self.user, {**base, 'tenure_from': 'START'})['headline']), 19129)

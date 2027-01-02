"""Pre-EMI interest: a loan the lender pays out in stages costs interest only, on what has been paid out so far, until the
full EMI starts. The estimate, the monthly posting, the corrections, and the three places it is set up (the guided
"I took a loan" setup, the Add Loan form and the loan's own page)."""
import re
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, Loan, LoanDisbursement, LoanInterestRate, LoanRepayment, RecurringTransaction, UserProfile
from expenses.pre_emi import PreEmiService

D = Decimal


def daily(amount, rate, days):
    return D(amount) * D(rate) / 100 / 365 * days


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('pre-emi', password='x')
        UserProfile.objects.filter(user=self.user).update(
            tier='PRO', subscription_end_date=timezone.now() + timedelta(days=30), currency='₹', has_seen_tutorial=True, consent_granted=True)
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('500000'), currency='₹')

    def staged_loan(self, *, start=date(2026, 1, 10), emi_start=date(2026, 4, 5), day=5, rate='12', auto=True, first=D('1000000')):
        loan = Loan.objects.create(
            user=self.user, name='Home', loan_type='HOME', initial_principal=D('4000000'), duration_months=240, start_date=start,
            currency='₹', pre_emi_enabled=True, emi_start_date=emi_start, pre_emi_day=day, pre_emi_account=self.bank if auto else None)
        LoanInterestRate.objects.create(loan=loan, interest_rate=D(rate), effective_date=start)
        if first:
            LoanDisbursement.objects.create(loan=loan, account=self.bank, amount=first, date=start)
        return loan

    def balance(self):
        self.bank.refresh_from_db()
        return self.bank.balance


class EstimateTests(Base):
    def test_a_period_costs_the_days_each_amount_was_out(self):
        loan = self.staged_loan()
        periods = PreEmiService.periods(loan, today=date(2026, 1, 1))
        self.assertEqual([(p.start, p.end) for p in periods], [(date(2026, 1, 10), date(2026, 2, 5)), (date(2026, 2, 5), date(2026, 3, 5)), (date(2026, 3, 5), date(2026, 4, 5))])
        self.assertEqual([p.amount for p in periods], [D('8547.95'), D('9205.48'), D('10191.78')])

    def test_a_later_payout_raises_the_interest_from_the_day_it_arrives(self):
        loan = self.staged_loan()
        LoanDisbursement.objects.create(loan=loan, account=self.bank, amount=D('500000'), date=date(2026, 2, 20))
        feb = PreEmiService.periods(loan, today=date(2026, 1, 1))[1]
        expected = daily(1000000, 12, 15) + daily(1500000, 12, 13)         # 5-19 Feb on 10 lakh, 20 Feb - 4 Mar on 15 lakh
        self.assertEqual(feb.amount, expected.quantize(D('0.01')))

    def test_a_rate_change_applies_from_its_effective_date(self):
        loan = self.staged_loan()
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('9'), effective_date=date(2026, 2, 20))
        feb = PreEmiService.periods(loan, today=date(2026, 1, 1))[1]
        expected = daily(1000000, 12, 15) + daily(1000000, 9, 13)
        self.assertEqual(feb.amount, expected.quantize(D('0.01')))

    def test_the_last_period_ends_on_the_day_the_full_emi_starts(self):
        loan = self.staged_loan(emi_start=date(2026, 3, 20))
        last = PreEmiService.periods(loan, today=date(2026, 1, 1))[-1]
        self.assertEqual((last.start, last.end), (date(2026, 3, 5), date(2026, 3, 20)))
        self.assertEqual(last.amount, daily(1000000, 12, 15).quantize(D('0.01')))

    def test_a_bill_day_after_the_month_ends_falls_on_its_last_day(self):
        loan = self.staged_loan(start=date(2026, 1, 31), emi_start=date(2026, 4, 30), day=31)
        ends = [p.end for p in PreEmiService.periods(loan, today=date(2026, 1, 1))]
        self.assertEqual(ends, [date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30)])

    def test_nothing_is_charged_before_any_money_is_paid_out(self):
        loan = self.staged_loan(first=None)
        self.assertEqual(PreEmiService.periods(loan), [])
        self.assertEqual(PreEmiService.post_due(loan, today=date(2026, 6, 1)), 0)

    def test_a_loan_without_pre_emi_has_no_summary(self):
        loan = Loan.objects.create(user=self.user, name='Plain', initial_principal=D('1000'), duration_months=12, start_date=date(2026, 1, 1))
        self.assertIsNone(PreEmiService.summary(loan))
        self.assertEqual(PreEmiService.periods(loan), [])

    def test_the_summary_counts_paid_out_and_the_next_bill(self):
        loan = self.staged_loan()
        PreEmiService.post_due(loan, today=date(2026, 2, 10))
        summary = PreEmiService.summary(loan, today=date(2026, 2, 10))
        self.assertEqual((summary['paid_out'], summary['sanctioned'], summary['paid_out_percent']), (D('1000000'), D('4000000'), 25))
        self.assertEqual(summary['paid_total'], D('8547.95'))
        self.assertEqual(summary['next'].end, date(2026, 3, 5))
        self.assertFalse(summary['finished'])


class PostingTests(Base):
    def interest_rows(self, loan):
        return list(LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False).order_by('date'))

    def test_the_months_wait_while_the_paying_account_is_closed(self):
        from expenses import account_closing
        loan = self.staged_loan()
        PreEmiService.post_due(loan, today=date(2026, 2, 5))
        self.bank.refresh_from_db()
        account_closing.close(self.bank, date(2026, 2, 6), correct=True)
        self.assertEqual(PreEmiService.post_due(loan, today=date(2026, 3, 10)), 0)
        self.assertEqual(self.balance(), 0)
        account_closing.reopen(self.bank)
        self.assertEqual(PreEmiService.post_due(loan, today=date(2026, 3, 10)), 1)
        self.assertEqual(len(self.interest_rows(loan)), 2)

    def test_a_bill_is_posted_once_its_day_has_come_and_not_before(self):
        loan = self.staged_loan()
        self.assertEqual(PreEmiService.post_due(loan, today=date(2026, 2, 4)), 0)
        self.assertEqual(PreEmiService.post_due(loan, today=date(2026, 2, 5)), 1)
        row = self.interest_rows(loan)[0]
        self.assertEqual((row.date, row.amount, row.principal_portion, row.interest_portion, row.from_account_id), (date(2026, 2, 5), D('8547.95'), D('0.00'), D('8547.95'), self.bank.pk))

    def test_the_money_comes_out_of_the_account_and_no_principal_is_paid(self):
        loan = self.staged_loan()
        before = self.balance()
        PreEmiService.post_due(loan, today=date(2026, 2, 10))
        self.assertEqual(self.balance(), before - D('8547.95'))
        loan.refresh_from_db()
        self.assertEqual(loan.remaining_principal, D('1000000.00'))          # (all of what has been paid out so far)

    def test_posting_again_adds_nothing(self):
        loan = self.staged_loan()
        PreEmiService.post_due(loan, today=date(2026, 3, 10))
        self.assertEqual(PreEmiService.post_due(loan, today=date(2026, 3, 10)), 0)
        self.assertEqual(len(self.interest_rows(loan)), 2)

    def test_all_the_months_already_due_are_posted_together(self):
        loan = self.staged_loan()
        self.assertEqual(PreEmiService.post_due(loan, today=date(2026, 6, 1)), 3)
        self.assertEqual([r.amount for r in self.interest_rows(loan)], [D('8547.95'), D('9205.48'), D('10191.78')])
        self.assertTrue(PreEmiService.summary(loan, today=date(2026, 6, 1))['finished'])

    def test_a_deleted_month_is_not_added_again(self):
        loan = self.staged_loan()
        PreEmiService.post_due(loan, today=date(2026, 2, 10))
        before = self.balance()
        self.interest_rows(loan)[0].delete()
        self.assertEqual(self.balance(), before + D('8547.95'))
        self.assertEqual(PreEmiService.post_due(loan, today=date(2026, 2, 12)), 0)
        self.assertEqual(self.interest_rows(loan), [])

    def test_nothing_is_posted_without_an_account_to_pay_from(self):
        loan = self.staged_loan(auto=False)
        self.assertEqual(PreEmiService.post_due(loan, today=date(2026, 6, 1)), 0)
        self.assertEqual(self.interest_rows(loan), [])

    def test_a_loan_that_is_off_posts_nothing(self):
        loan = self.staged_loan()
        Loan.objects.filter(pk=loan.pk).update(pre_emi_enabled=False)
        loan.refresh_from_db()
        self.assertEqual(PreEmiService.post_due(loan, today=date(2026, 6, 1)), 0)

    def test_every_loan_of_a_user_is_posted(self):
        first, second = self.staged_loan(), self.staged_loan()
        self.assertEqual(PreEmiService.post_due_for_user(self.user, today=date(2026, 2, 10)), 2)
        self.assertEqual((len(self.interest_rows(first)), len(self.interest_rows(second))), (1, 1))

    def test_a_month_recorded_early_is_not_posted_a_second_time(self):
        loan = self.staged_loan()
        PreEmiService.record(loan, date(2026, 2, 5), D('9000.00'), self.bank, date(2026, 2, 5))
        PreEmiService.post_due(loan, today=date(2026, 2, 10))
        rows = self.interest_rows(loan)
        self.assertEqual([r.amount for r in rows], [D('9000.00')])


class CorrectionTests(Base):
    def test_a_posted_month_is_corrected_to_the_banks_figure(self):
        loan = self.staged_loan()
        PreEmiService.post_due(loan, today=date(2026, 2, 10))
        before = self.balance()
        PreEmiService.record(loan, date(2026, 2, 5), D('8600.00'), self.bank, date(2026, 2, 6))
        rows = LoanRepayment.active.filter(loan=loan, pre_emi_period_end=date(2026, 2, 5))
        self.assertEqual([(r.amount, r.date) for r in rows], [(D('8600.00'), date(2026, 2, 6))])
        self.assertEqual(self.balance(), before + D('8547.95') - D('8600.00'))

    def test_a_corrected_month_is_not_changed_by_later_postings(self):
        loan = self.staged_loan()
        PreEmiService.post_due(loan, today=date(2026, 2, 10))
        PreEmiService.record(loan, date(2026, 2, 5), D('8600.00'), self.bank)
        PreEmiService.post_due(loan, today=date(2026, 3, 10))
        self.assertEqual([r.amount for r in LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False).order_by('date')], [D('8600.00'), D('9205.48')])

    def test_a_month_can_be_recorded_in_another_account(self):
        loan = self.staged_loan()
        other = Account.objects.create(user=self.user, name='Other', account_type='SAVINGS_ACCOUNT', balance=D('1000'), currency='₹')
        PreEmiService.record(loan, date(2026, 2, 5), D('500.00'), other)
        other.refresh_from_db()
        self.assertEqual(other.balance, D('500.00'))


class LoanFormTests(Base):
    def data(self, **extra):
        data = {'name': 'Plot Loan', 'loan_type': 'HOME', 'currency': '₹', 'initial_principal': '4000000', 'interest_rate': '12',
                'duration_months': '240', 'start_date': (timezone.localdate() - timedelta(days=75)).isoformat(),
                'payout': 'STAGES', 'first_payout_amount': '1000000', 'received_account': str(self.bank.pk),
                'emi_start_date': (timezone.localdate() + timedelta(days=60)).isoformat(), 'pre_emi_day': '5',
                'pre_emi_auto': 'on', 'pre_emi_account': str(self.bank.pk)}
        data.update(extra)
        return {k: v for k, v in data.items() if v is not None}

    def create(self, **extra):
        return self.client.post(reverse('loan-create'), self.data(**extra), follow=True)

    def test_the_first_stage_is_recorded_and_the_loan_is_set_up_for_pre_emi(self):
        self.create()
        loan = Loan.objects.get(name='Plot Loan')
        self.assertTrue(loan.pre_emi_enabled)
        self.assertEqual((loan.pre_emi_day, loan.pre_emi_account_id), (5, self.bank.pk))
        self.assertEqual([d.amount for d in loan.disbursements.all()], [D('1000000.00')])
        spent = sum((r.amount for r in LoanRepayment.active.filter(loan=loan)), D('0'))
        self.assertEqual(self.balance(), D('1500000.00') - spent)           # the first stage only (not the whole 40 lakh), less the interest paid

    def test_the_months_already_due_are_added_as_the_loan_is_created(self):
        self.create()
        loan = Loan.objects.get(name='Plot Loan')
        rows = LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False)
        self.assertGreaterEqual(rows.count(), 2)                          # a loan that began 75 days ago has had two bill days
        self.assertTrue(all(r.principal_portion == 0 and r.interest_portion == r.amount for r in rows))

    def test_without_auto_posting_no_account_is_kept_and_nothing_is_posted(self):
        self.create(pre_emi_auto=None, pre_emi_account=None)
        loan = Loan.objects.get(name='Plot Loan')
        self.assertTrue(loan.pre_emi_enabled)
        self.assertIsNone(loan.pre_emi_account_id)
        self.assertEqual(LoanRepayment.objects.filter(loan=loan).count(), 0)

    def test_all_at_once_is_unchanged(self):
        self.client.post(reverse('loan-create'), self.data(payout='ALL', first_payout_amount=None, emi_start_date=None, pre_emi_day=None,
                                                           record_received='on', start_date=timezone.localdate().isoformat()), follow=True)
        loan = Loan.objects.get(name='Plot Loan')
        self.assertFalse(loan.pre_emi_enabled)
        self.assertEqual([d.amount for d in loan.disbursements.all()], [D('4000000.00')])

    def test_each_missing_or_wrong_stage_setting_is_refused(self):
        cases = {
            'first_payout_amount': (dict(first_payout_amount=None), 'first_payout_amount'),
            'more than the loan': (dict(first_payout_amount='5000000'), 'first_payout_amount'),
            'no emi date': (dict(emi_start_date=None), 'emi_start_date'),
            'emi before start': (dict(emi_start_date='2020-01-01'), 'emi_start_date'),
            'no day': (dict(pre_emi_day=None), 'pre_emi_day'),
            'no pay account': (dict(pre_emi_account=''), 'pre_emi_account'),
            'no received account': (dict(received_account=''), 'received_account'),
        }
        for label, (extra, field) in cases.items():
            with self.subTest(label):
                response = self.client.post(reverse('loan-create'), self.data(**extra))
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context['form'].errors)
                self.assertFalse(Loan.objects.filter(name='Plot Loan').exists())

    def test_the_day_must_be_a_day_of_a_month(self):
        for bad in ('0', '32'):
            response = self.client.post(reverse('loan-create'), self.data(pre_emi_day=bad))
            self.assertIn('pre_emi_day', response.context['form'].errors)

    def test_the_form_offers_the_choice_with_its_settings(self):
        html = self.client.get(reverse('loan-create') + '?quick=1').content.decode()
        for needle in ('data-chip-value="ALL"', 'data-chip-value="STAGES"', 'id="staged-block"', 'name="emi_start_date"', 'name="pre_emi_day"', 'name="first_payout_amount"'):
            self.assertIn(needle, html)

    def test_editing_a_loan_does_not_offer_it(self):
        loan = self.staged_loan()
        html = self.client.get(reverse('loan-edit', kwargs={'pk': loan.uuid})).content.decode()
        self.assertNotIn('id="staged-block"', html)


class PastLoanNoticeTests(Base):
    """A friend added a loan from the Loans page and found no EMIs for the months since it began."""

    def create(self, start):
        return self.client.post(reverse('loan-create'), {
            'name': 'Old', 'loan_type': 'PERSONAL', 'currency': '₹', 'initial_principal': '120000', 'interest_rate': '12',
            'duration_months': '24', 'start_date': start.isoformat(), 'payout': 'ALL'}, follow=True)

    def test_the_form_adds_no_past_emis_and_says_so(self):
        response = self.create(timezone.localdate() - timedelta(days=200))
        loan = Loan.objects.get(name='Old')
        self.assertEqual(LoanRepayment.objects.filter(loan=loan).count(), 0)
        self.assertEqual(RecurringTransaction.objects.filter(loan=loan).count(), 0)
        self.assertContains(response, 'does not add the EMIs paid since then')

    def test_a_recent_loan_gets_no_notice(self):
        response = self.create(timezone.localdate() - timedelta(days=5))
        self.assertNotContains(response, 'does not add the EMIs paid since then')


class FlowTests(Base):
    def commit(self, **extra):
        page = self.client.get(reverse('flow-detail', kwargs={'key': 'loan'})).content.decode()
        key = re.search(r'name="idempotency_key" value="([^"]+)"', page).group(1)
        payload = {'loan_type': 'HOME', 'repayment_type': 'EMI', 'name': 'Flow Loan', 'principal': '4000000', 'annual_rate': '12',
                   'tenure_months': '240', 'start_date': (timezone.localdate() - timedelta(days=75)).isoformat(),
                   'loan_payout': 'STAGES', 'first_payout_amount': '1000000', 'loan_received_account': str(self.bank.pk),
                   'pre_emi_auto': 'on', 'pre_emi_day': '5', 'pre_emi_account': str(self.bank.pk),
                   'emi_start_date': (timezone.localdate() + timedelta(days=60)).isoformat(),
                   'create_repayment_schedule': 'on', 'payment_account': str(self.bank.pk), 'repayment_frequency': 'MONTHLY',
                   'repayment_is_active': 'on', 'idempotency_key': key}
        payload.update(extra)
        payload = {k: v for k, v in payload.items() if v is not None}
        return self.client.post(reverse('flow-commit', kwargs={'key': 'loan'}), payload, HTTP_HX_REQUEST='true')

    def test_the_first_stage_pre_emi_settings_and_the_emi_start_are_created(self):
        response = self.commit()
        self.assertEqual(response.status_code, 204)
        loan = Loan.objects.get(name='Flow Loan')
        self.assertTrue(loan.pre_emi_enabled)
        self.assertEqual((loan.pre_emi_day, loan.pre_emi_account_id, loan.emi_start_date), (5, self.bank.pk, timezone.localdate() + timedelta(days=60)))
        self.assertEqual([d.amount for d in loan.disbursements.all()], [D('1000000.00')])
        emi = RecurringTransaction.objects.get(loan=loan)
        self.assertEqual(emi.start_date, loan.emi_start_date)             # the EMI begins when the interest-only stretch ends

    def test_the_months_already_due_are_added(self):
        self.commit()
        loan = Loan.objects.get(name='Flow Loan')
        self.assertGreaterEqual(LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False).count(), 2)

    def test_an_explicit_repayment_start_still_wins(self):
        self.commit(repayment_start_date=(timezone.localdate() + timedelta(days=90)).isoformat())
        loan = Loan.objects.get(name='Flow Loan')
        self.assertEqual(RecurringTransaction.objects.get(loan=loan).start_date, timezone.localdate() + timedelta(days=90))

    def test_the_stage_settings_are_checked(self):
        cases = {
            'first_payout_amount': dict(first_payout_amount=None), 'emi_start_date': dict(emi_start_date=None),
            'emi before start': dict(emi_start_date='2020-01-01'), 'pre_emi_day': dict(pre_emi_day=None),
            'pre_emi_account': dict(pre_emi_account=''), 'too much': dict(first_payout_amount='9000000'),
            'mid_tenure': dict(mid_tenure='on', opening_paid_principal='1000'),
        }
        for label, extra in cases.items():
            with self.subTest(label):
                response = self.commit(**extra)
                self.assertEqual(response.status_code, 200)
                self.assertFalse(Loan.objects.filter(name='Flow Loan').exists())

    def test_all_at_once_is_unchanged(self):
        self.commit(loan_payout='ALL', record_loan_received='on', loan_received_account=str(self.bank.pk), first_payout_amount=None,
                    emi_start_date=None, pre_emi_day=None, pre_emi_auto=None, pre_emi_account='')
        loan = Loan.objects.get(name='Flow Loan')
        self.assertFalse(loan.pre_emi_enabled)
        self.assertEqual([d.amount for d in loan.disbursements.all()], [D('4000000.00')])

    def test_the_review_describes_the_interest_only_stretch(self):
        form = {'loan_type': 'HOME', 'repayment_type': 'EMI', 'name': 'Flow Loan', 'principal': '4000000', 'annual_rate': '12', 'tenure_months': '240',
                'start_date': timezone.localdate().isoformat(), 'loan_payout': 'STAGES', 'first_payout_amount': '1000000',
                'loan_received_account': str(self.bank.pk), 'pre_emi_auto': 'on', 'pre_emi_day': '5', 'pre_emi_account': str(self.bank.pk),
                'emi_start_date': (timezone.localdate() + timedelta(days=60)).isoformat(), 'create_repayment_schedule': 'on',
                'payment_account': str(self.bank.pk), 'repayment_frequency': 'MONTHLY', 'repayment_is_active': 'on'}
        html = self.client.post(reverse('flow-preview', kwargs={'key': 'loan'}), form, HTTP_HX_REQUEST='true').content.decode()
        self.assertIn('Interest only until', html)
        self.assertIn('First payout', html)
        self.assertIn('added to Bank', html)
        self.assertIn('Payout and pre-EMI', html)

    def test_the_stage_step_is_left_out_of_the_review_for_a_loan_paid_out_at_once(self):
        form = {'loan_type': 'HOME', 'repayment_type': 'EMI', 'name': 'Flow Loan', 'principal': '4000000', 'annual_rate': '12', 'tenure_months': '240',
                'start_date': timezone.localdate().isoformat(), 'loan_payout': 'ALL', 'record_loan_received': 'on',
                'loan_received_account': str(self.bank.pk), 'create_repayment_schedule': 'on', 'payment_account': str(self.bank.pk),
                'repayment_frequency': 'MONTHLY', 'repayment_is_active': 'on'}
        html = self.client.post(reverse('flow-preview', kwargs={'key': 'loan'}), form, HTTP_HX_REQUEST='true').content.decode()
        self.assertNotIn('Payout and pre-EMI', html)


class PastEmiTests(Base):
    """The guided setup and the EMIs that were due before the loan was added (the friend's report)."""

    def commit(self, **extra):
        page = self.client.get(reverse('flow-detail', kwargs={'key': 'loan'})).content.decode()
        key = re.search(r'name="idempotency_key" value="([^"]+)"', page).group(1)
        payload = {'loan_type': 'PERSONAL', 'repayment_type': 'EMI', 'name': 'Old Loan', 'principal': '600000', 'annual_rate': '10',
                   'tenure_months': '36', 'start_date': (timezone.localdate() - timedelta(days=150)).isoformat(),
                   'loan_payout': 'ALL', 'create_repayment_schedule': 'on', 'payment_account': str(self.bank.pk),
                   'repayment_frequency': 'MONTHLY', 'repayment_is_active': 'on', 'idempotency_key': key}
        payload.update(extra)
        return self.client.post(reverse('flow-commit', kwargs={'key': 'loan'}), payload, HTTP_HX_REQUEST='true')

    def preview(self, **extra):
        payload = {'loan_type': 'PERSONAL', 'repayment_type': 'EMI', 'name': 'Old Loan', 'principal': '600000', 'annual_rate': '10',
                   'tenure_months': '36', 'start_date': (timezone.localdate() - timedelta(days=150)).isoformat(), 'loan_payout': 'ALL',
                   'create_repayment_schedule': 'on', 'payment_account': str(self.bank.pk), 'repayment_frequency': 'MONTHLY',
                   'repayment_is_active': 'on'}
        payload.update(extra)
        return self.client.post(reverse('flow-preview', kwargs={'key': 'loan'}), payload, HTTP_HX_REQUEST='true').content.decode()

    def test_past_emis_are_added_only_when_asked_for(self):
        self.commit()
        loan = Loan.objects.get(name='Old Loan')
        self.assertEqual(LoanRepayment.objects.filter(loan=loan).count(), 0)
        Loan.objects.all().delete()
        self.commit(create_historical_entries='on')
        loan = Loan.objects.get(name='Old Loan')
        self.assertGreaterEqual(LoanRepayment.objects.filter(loan=loan).count(), 4)
        self.assertLess(loan.remaining_principal, D('600000.00'))

    def test_the_review_says_the_past_emis_are_left_out_and_how_to_add_them(self):
        html = self.preview()
        self.assertIn('Past EMIs', html)
        self.assertIn('Not added:', html)

    def test_the_review_says_how_many_past_emis_will_be_added(self):
        html = self.preview(create_historical_entries='on')
        self.assertIn('Past EMIs', html)
        self.assertIn('already due, added now', html)
        self.assertNotIn('Not added:', html)

    def test_a_loan_that_starts_today_has_no_past_emi_line(self):
        html = self.preview(start_date=(timezone.localdate() + timedelta(days=3)).isoformat())
        self.assertNotIn('Past EMIs', html)


class LoanPageTests(Base):
    def page(self, loan):
        return self.client.get(reverse('loan-detail', kwargs={'pk': loan.uuid}))

    def test_the_card_shows_the_progress_the_interest_paid_and_the_next_bill(self):
        loan = self.staged_loan(start=timezone.localdate() - timedelta(days=45), emi_start=timezone.localdate() + timedelta(days=80))
        response = self.page(loan)
        html = response.content.decode()
        self.assertIn('id="pre-emi-card"', html)
        self.assertIn('data-pre-emi-status', html)
        self.assertIn('25%', html)                                          # ₹10 lakh of ₹40 lakh paid out
        self.assertGreaterEqual(LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False).count(), 1)    # (opening the page posts what is due)

    def test_a_loan_without_it_offers_to_set_it_up(self):
        loan = Loan.objects.create(user=self.user, name='Plain', initial_principal=D('100000'), duration_months=12, start_date=date(2026, 1, 1))
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('10'), effective_date=date(2026, 1, 1))
        html = self.page(loan).content.decode()
        self.assertIn('data-pre-emi-setup', html)
        self.assertNotIn('data-pre-emi-period', html)

    def test_setting_it_up_adds_the_months_already_due(self):
        loan = Loan.objects.create(user=self.user, name='Plain', initial_principal=D('4000000'), duration_months=240, start_date=timezone.localdate() - timedelta(days=80), currency='₹')
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('12'), effective_date=loan.start_date)
        LoanDisbursement.objects.create(loan=loan, account=self.bank, amount=D('1000000'), date=loan.start_date)
        response = self.client.post(reverse('loan-pre-emi-setup', kwargs={'pk': loan.uuid}), {
            'emi_start_date': (timezone.localdate() + timedelta(days=50)).isoformat(), 'pre_emi_day': '5', 'pre_emi_auto': 'on', 'pre_emi_account': str(self.bank.pk)}, follow=True)
        loan.refresh_from_db()
        self.assertTrue(loan.pre_emi_enabled)
        self.assertGreaterEqual(LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False).count(), 2)
        self.assertContains(response, 'Pre-EMI interest is on until the full EMI starts')

    def test_setting_it_up_with_a_wrong_date_is_refused(self):
        loan = self.staged_loan()
        Loan.objects.filter(pk=loan.pk).update(pre_emi_enabled=False)
        response = self.client.post(reverse('loan-pre-emi-setup', kwargs={'pk': loan.uuid}), {
            'emi_start_date': '2020-01-01', 'pre_emi_day': '5', 'pre_emi_auto': 'on', 'pre_emi_account': str(self.bank.pk)}, follow=True)
        loan.refresh_from_db()
        self.assertFalse(loan.pre_emi_enabled)
        self.assertContains(response, 'Could not set up pre-EMI interest')

    def test_turning_it_off_keeps_the_interest_already_added(self):
        loan = self.staged_loan()
        PreEmiService.post_due(loan, today=date(2026, 2, 10))
        self.client.post(reverse('loan-pre-emi-setup', kwargs={'pk': loan.uuid}), {'action': 'off'}, follow=True)
        loan.refresh_from_db()
        self.assertFalse(loan.pre_emi_enabled)
        self.assertEqual(LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False).count(), 1)

    def test_a_month_is_corrected_from_the_page(self):
        loan = self.staged_loan(start=timezone.localdate() - timedelta(days=45), emi_start=timezone.localdate() + timedelta(days=80))
        self.page(loan)                                                      # (posts what is due)
        row = LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False).order_by('date').first()
        self.client.post(reverse('loan-pre-emi-record', kwargs={'pk': loan.uuid}), {
            'period_end': row.pre_emi_period_end.isoformat(), 'amount': '1234.56', 'account': str(self.bank.pk), 'paid_on': row.date.isoformat()}, follow=True)
        rows = LoanRepayment.active.filter(loan=loan, pre_emi_period_end=row.pre_emi_period_end)
        self.assertEqual([r.amount for r in rows], [D('1234.56')])

    def test_a_month_that_is_not_one_of_the_loans_is_refused(self):
        loan = self.staged_loan()
        response = self.client.post(reverse('loan-pre-emi-record', kwargs={'pk': loan.uuid}), {
            'period_end': '2026-02-17', 'amount': '100', 'account': str(self.bank.pk), 'paid_on': '2026-02-17'}, follow=True)
        self.assertContains(response, 'Could not record the interest')
        self.assertFalse(LoanRepayment.objects.filter(loan=loan, pre_emi_period_end=date(2026, 2, 17)).exists())

    def test_the_amount_must_be_more_than_zero(self):
        loan = self.staged_loan()
        response = self.client.post(reverse('loan-pre-emi-record', kwargs={'pk': loan.uuid}), {
            'period_end': '2026-02-05', 'amount': '0', 'account': str(self.bank.pk), 'paid_on': '2026-02-05'}, follow=True)
        self.assertContains(response, 'Could not record the interest')

    def test_another_users_loan_is_out_of_reach(self):
        other = User.objects.create_user('other', password='x')
        loan = Loan.objects.create(user=other, name='Theirs', initial_principal=D('1000'), duration_months=12, start_date=date(2026, 1, 1))
        response = self.client.post(reverse('loan-pre-emi-setup', kwargs={'pk': loan.uuid}), {
            'emi_start_date': '2026-06-01', 'pre_emi_day': '5', 'pre_emi_auto': 'on', 'pre_emi_account': str(self.bank.pk)})
        self.assertIn(response.status_code, (403, 404))
        loan.refresh_from_db()
        self.assertFalse(loan.pre_emi_enabled)

    def test_the_cron_command_posts_for_every_user(self):
        loan = self.staged_loan(start=timezone.localdate() - timedelta(days=45), emi_start=timezone.localdate() + timedelta(days=80))
        from django.core.management import call_command
        call_command('process_recurring_transactions', verbosity=0)
        self.assertGreaterEqual(LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False).count(), 1)

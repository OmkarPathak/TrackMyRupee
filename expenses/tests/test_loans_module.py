"""Behavioural tests for Loans: the maths (EMI, interest, schedule, savings), repayments and their
balance effects, loan lifecycle, forms, every view, the posting engine's rate handling, and plan gates."""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from dateutil.relativedelta import relativedelta
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.tests.clock import pin_today
from expenses.forms import LoanForm, LoanInterestRateForm, LoanRepaymentForm
from expenses.models import (
    Account,
    CapitalEvent,
    FinancialAuditLog,
    FXRate,
    Loan,
    LoanInterestRate,
    LoanRepayment,
    LoanTopUp,
    RecurringTransaction,
    UserProfile,
)
from expenses.services import LoanService
from expenses.views.mixins import process_user_recurring_transactions
from finance_tracker.plans import get_limit

D = Decimal


def today():
    return timezone.localdate()


def seed_fx():
    for (src, dst), rate in {('USD', 'INR'): '80', ('INR', 'USD'): '0.0125'}.items():
        FXRate.objects.update_or_create(from_currency=src, to_currency=dst, as_of_date=today(),
                                        defaults={'rate': D(rate), 'source': 'test'})
    cache.clear()


class LoanBase(TestCase):
    tier = 'PRO'

    def setUp(self):
        self.user = self.make_user('loan-user', self.tier)
        self.client.force_login(self.user)
        self.cash = Account.objects.create(user=self.user, name='Cash', account_type='CASH_WALLET',
                                           balance=D('100000.00'), currency='₹')
        cache.clear()

    def make_user(self, name, tier='PRO', currency='₹'):
        user = User.objects.create_user(username=name, password='pass')
        profile, _ = UserProfile.objects.get_or_create(user=user, defaults={'currency': currency})
        profile.tier = tier
        profile.currency = currency
        profile.save()
        user.refresh_from_db()
        return user

    def loan(self, principal='100000', rate='12', months=12, started=None, user=None, **kw):
        values = dict(user=user or self.user, name=kw.pop('name', 'Home'), loan_type='HOME',
                      initial_principal=D(str(principal)), duration_months=months,
                      start_date=started or today() - relativedelta(months=2), is_active=True)
        values.update(kw)
        loan = Loan.objects.create(**values)
        if rate is not None:
            LoanInterestRate.objects.create(loan=loan, interest_rate=D(str(rate)), effective_date=loan.start_date)
        return loan

    def pay(self, loan, principal, interest='0', when=None, account='default'):
        return LoanRepayment.objects.create(
            loan=loan, from_account=self.cash if account == 'default' else account, date=when or today(),
            amount=D(str(principal)) + D(str(interest)), principal_portion=D(str(principal)),
            interest_portion=D(str(interest)))

    def prepay(self, loan, amount, subtype='loan_prepayment', **kw):
        return CapitalEvent.objects.create(user=loan.user, date=today(), amount=D(str(amount)), subtype=subtype,
                                           currency='₹', linked_loan=loan, **kw)

    def bal(self, account):
        account.refresh_from_db()
        return account.balance

    def messages(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]


# ---------------------------------------------------------------------------
# Maths
# ---------------------------------------------------------------------------
class TestLoanMath(LoanBase):
    def test_emi_known_values(self):
        self.assertEqual(LoanService.calculate_emi(50000, 12, 12), 4442.44)
        self.assertEqual(LoanService.calculate_emi(120000, 14, 12), 10774.45)   # the guide's example
        self.assertEqual(LoanService.calculate_emi(1000000, 10.5, 60), 21493.9)

    def test_emi_times_months_pays_back_principal_plus_interest(self):
        emi = D(str(LoanService.calculate_emi(100000, 12, 12)))
        self.assertEqual(emi, D('8884.88'))
        self.assertGreater(emi * 12, D('100000'))
        self.assertLess(emi * 12 - D('100000'), D('7000'))

    def test_zero_rate_emi_is_rounded_to_paise(self):
        self.assertEqual(LoanService.calculate_emi(100000, 0, 3), 33333.33)
        self.assertEqual(LoanService.calculate_emi(12000, 0, 12), 1000.0)

    def test_emi_degenerate_inputs(self):
        for args in ((0, 10, 12), (-5, 10, 12), (1000, 10, 0), (1000, 10, -1), (None, 10, 12)):
            self.assertEqual(LoanService.calculate_emi(*args), 0.0, args)

    def test_repayment_by_type(self):
        self.assertEqual(LoanService.calculate_repayment(120000, 12, 12, 'EMI'), 10661.85)
        self.assertEqual(LoanService.calculate_repayment(120000, 12, 12, 'INTEREST_ONLY'), 1200.0)
        self.assertEqual(LoanService.calculate_repayment(120000, 12, 12, 'BULLET'), 1200.0)
        self.assertEqual(LoanService.calculate_repayment(120000, 12, 12, 'WHATEVER'), 10661.85)
        self.assertEqual(LoanService.calculate_repayment(0, 12, 12, 'INTEREST_ONLY'), 0.0)

    def test_period_interest_month_based_matches_the_emi_rate(self):
        self.assertEqual(LoanService.period_interest(100000, 12, 'MONTHLY'), D('1000.00'))
        self.assertEqual(LoanService.period_interest(100000, 12, 'QUARTERLY'), D('3000.00'))
        self.assertEqual(LoanService.period_interest(100000, 12, 'SEMIANNUALLY'), D('6000.00'))
        self.assertEqual(LoanService.period_interest(100000, 12, 'YEARLY'), D('12000.00'))
        self.assertEqual(LoanService.period_interest(0, 12), D('0.00'))
        self.assertEqual(LoanService.period_interest(100000, 0), D('0.00'))

    def test_period_interest_day_based(self):
        self.assertEqual(LoanService.period_interest(365000, 10, 'DAILY'), D('100.00'))
        self.assertEqual(LoanService.period_interest(365000, 10, 'WEEKLY'), D('700.00'))
        self.assertEqual(LoanService.period_interest(365000, 10, 'BIWEEKLY'), D('1400.00'))

    def test_period_interest_rounds_half_up(self):
        self.assertEqual(LoanService.period_interest(D('1000.05'), 12, 'MONTHLY'), D('10.00'))   # 10.0005
        self.assertEqual(LoanService.period_interest(D('100.50'), 12, 'MONTHLY'), D('1.01'))     # 1.005

    def test_rate_on_uses_the_rate_in_force_on_the_date(self):
        rates = [(date(2026, 1, 1), D('10')), (date(2026, 6, 1), D('12')), (date(2027, 1, 1), D('9'))]
        for on, expected in ((date(2026, 1, 1), '10'), (date(2026, 5, 31), '10'), (date(2026, 6, 1), '12'),
                             (date(2026, 12, 31), '12'), (date(2027, 1, 1), '9'), (date(2030, 1, 1), '9')):
            self.assertEqual(LoanService.rate_on(rates, on), D(expected), on)

    def test_rate_on_ignores_future_rates_and_falls_back_to_the_earliest(self):
        self.assertEqual(LoanService.rate_on([(date(2030, 1, 1), D('7'))], date(2026, 1, 1)), D('7'))
        self.assertEqual(LoanService.rate_on([(date(2030, 1, 1), D('7')), (date(2031, 1, 1), D('8'))], date(2026, 1, 1)), D('7'))
        self.assertEqual(LoanService.rate_on([], date(2026, 1, 1)), D('0.00'))

    def test_rate_on_accepts_model_rows_in_any_order(self):
        loan = self.loan(rate=None)
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('9'), effective_date=date(2026, 6, 1))
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('11'), effective_date=date(2026, 1, 1))
        self.assertEqual(LoanService.rate_on(loan.interest_rates.all(), date(2026, 3, 1)), D('11'))
        self.assertEqual(LoanService.rate_on(loan.interest_rates.all(), date(2026, 7, 1)), D('9'))

    def test_current_rate_does_not_use_a_scheduled_future_rate(self):
        loan = self.loan(rate='12')
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('24'), effective_date=today() + timedelta(days=30))
        self.assertEqual(LoanService.current_rate(loan), D('12'))
        self.assertEqual(LoanService.current_rate(loan, today() + timedelta(days=31)), D('24'))

    def test_base_rate(self):
        seed_fx()
        self.assertEqual(LoanService.base_rate(self.user, '₹'), D('1'))
        self.assertEqual(LoanService.base_rate(self.user, '$'), D('80'))
        with patch('expenses.services.get_exchange_rate', side_effect=RuntimeError('down')):
            self.assertEqual(LoanService.base_rate(self.user, '€'), D('1'))


class TestLoanSummary(LoanBase):
    def test_remaining_principal_combines_everything(self):
        loan = self.loan('100000', opening_paid_principal=D('10000'))
        self.pay(loan, 3000, 1000)
        self.prepay(loan, 20000, 'loan_down_payment')
        self.prepay(loan, 5000, 'loan_prepayment')
        s = LoanService.get_loan_summary(Loan.objects.get(pk=loan.pk))
        self.assertEqual((s['principal_paid'], s['capital_prepaid'], s['opening_paid_principal'], s['interest_paid'],
                          s['total_paid'], s['remaining_principal']), (3000.0, 5000.0, 10000.0, 1000.0, 4000.0, 82000.0))
        self.assertEqual(Loan.objects.get(pk=loan.pk).remaining_principal, D('82000.00'))

    def test_only_loan_related_subtypes_reduce_principal(self):
        loan = self.loan('100000')
        self.prepay(loan, 9000, 'large_purchase')
        self.prepay(loan, 9000, 'other')
        self.assertEqual(Loan.objects.get(pk=loan.pk).remaining_principal, D('100000.00'))

    def test_remaining_never_goes_negative(self):
        loan = self.loan('1000')
        self.prepay(loan, 5000)
        self.assertEqual(Loan.objects.get(pk=loan.pk).remaining_principal, D('0.00'))

    def test_annotated_totals_match_the_property(self):
        from expenses.models import annotate_loan_principal_totals
        loan = self.loan('100000', opening_paid_principal=D('500'))
        self.pay(loan, 4000, 100)
        self.prepay(loan, 1000)
        annotated = annotate_loan_principal_totals(Loan.objects.filter(pk=loan.pk)).get()
        self.assertEqual(annotated.remaining_principal, Loan.objects.get(pk=loan.pk).remaining_principal)

    def test_total_liabilities_are_converted_to_the_base_currency(self):
        seed_fx()
        self.loan('100000', name='INR loan')
        self.loan('1000', name='USD loan', currency='$')
        self.loan('5000', name='closed', is_active=False)
        self.assertEqual(LoanService.get_total_liabilities(self.user), 180000.0)    # 100000 + 1000 * 80

    def test_total_liabilities_ignore_other_users(self):
        other = self.make_user('other-liab')
        self.loan('999999', user=other)
        self.loan('1000')
        self.assertEqual(LoanService.get_total_liabilities(self.user), 1000.0)

    def test_summary_is_cached_on_the_object(self):
        loan = self.loan()
        first = LoanService.get_loan_summary(loan)
        self.assertIs(LoanService.get_loan_summary(loan), first)


class TestAmortizationSchedule(LoanBase):
    def schedule(self, loan):
        return LoanService.generate_amortization_schedule(Loan.objects.get(pk=loan.pk))

    @pin_today()      # "two months ago" plus two months is today only if no month is cut short: not on the 31st
    def test_covers_the_remaining_term_and_clears_the_balance(self):
        loan = self.loan('100000', '12', 12, started=today() - relativedelta(months=2))
        rows = self.schedule(loan)
        self.assertEqual(len(rows), 10)                                  # 12 months, 2 gone
        self.assertEqual(rows[-1]['balance'], 0.0)
        self.assertAlmostEqual(sum(r['principal'] for r in rows), 100000.0, delta=0.1)
        self.assertEqual(rows[0]['date'], today() + relativedelta(months=1))     # (today's EMI is the second of the 2 gone)

    def test_first_row_interest_and_split(self):
        rows = self.schedule(self.loan('100000', '12', 12, started=today()))
        emi = LoanService.calculate_emi(100000, 12, 12)
        self.assertEqual((rows[0]['emi'], rows[0]['interest'], rows[0]['principal']), (emi, 1000.0, round(emi - 1000, 2)))
        self.assertEqual(len(rows), 12)

    def test_emi_is_constant_except_the_last_payment(self):
        rows = self.schedule(self.loan('100000', '12', 12, started=today()))
        self.assertEqual({r['emi'] for r in rows[:-1]}, {rows[0]['emi']})
        self.assertAlmostEqual(rows[-1]['emi'], rows[0]['emi'], delta=0.1)

    def test_interest_falls_and_principal_rises(self):
        rows = self.schedule(self.loan('100000', '12', 12, started=today()))
        interests = [r['interest'] for r in rows]
        self.assertEqual(interests, sorted(interests, reverse=True))
        principals = [r['principal'] for r in rows]
        self.assertEqual(principals, sorted(principals))

    def test_a_loan_that_has_not_started_yet_has_its_full_term(self):
        """Regression: a loan starting in 3 months showed 15 rows for a 12-month term."""
        loan = self.loan('100000', '12', 12, started=today() + relativedelta(months=3))
        rows = self.schedule(loan)
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0]['date'], loan.start_date + relativedelta(months=1))

    def test_part_paid_loan_schedules_only_the_remaining_balance(self):
        loan = self.loan('100000', '12', 12, started=today() - relativedelta(months=2))
        self.pay(loan, 30000, 0)
        self.prepay(loan, 20000)
        rows = self.schedule(loan)
        self.assertAlmostEqual(sum(r['principal'] for r in rows), 50000.0, delta=0.1)

    def test_zero_rate(self):
        rows = self.schedule(self.loan('12000', '0', 12, started=today()))
        self.assertEqual({r['interest'] for r in rows}, {0.0})
        self.assertEqual({r['principal'] for r in rows}, {1000.0})

    def test_no_rate_row_means_zero_interest(self):
        rows = self.schedule(self.loan('12000', None, 12, started=today()))
        self.assertEqual({r['interest'] for r in rows}, {0.0})

    def test_a_loan_past_its_term_but_still_owing_shows_one_final_payment(self):
        loan = self.loan('100000', '12', 6, started=today() - relativedelta(months=10))
        rows = self.schedule(loan)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['balance'], 0.0)
        self.assertAlmostEqual(rows[0]['principal'], 100000.0, delta=0.1)

    def test_paid_off_loan_has_no_schedule(self):
        loan = self.loan('1000', '12', 12)
        self.pay(loan, 1000)
        self.assertEqual(self.schedule(loan), [])

    def test_uses_the_rate_in_force_today_not_a_future_one(self):
        loan = self.loan('100000', '12', 12, started=today())
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('24'), effective_date=today() + relativedelta(months=6))
        self.assertEqual(self.schedule(loan)[0]['interest'], 1000.0)

    def test_picks_up_a_rate_change_that_has_taken_effect(self):
        loan = self.loan('100000', '12', 12, started=today() - relativedelta(months=3))
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('24'), effective_date=today() - relativedelta(months=1))
        self.assertEqual(self.schedule(loan)[0]['interest'], 2000.0)

    def test_interest_only_loan_pays_interest_then_the_principal_at_the_end(self):
        """Regression: bullet and interest-only loans were shown as amortising."""
        for repayment_type in ('INTEREST_ONLY', 'BULLET'):
            loan = self.loan('120000', '12', 6, started=today(), repayment_type=repayment_type, name=repayment_type)
            rows = self.schedule(loan)
            self.assertEqual(len(rows), 6, repayment_type)
            self.assertEqual({r['principal'] for r in rows[:-1]}, {0.0}, repayment_type)
            self.assertEqual({r['balance'] for r in rows[:-1]}, {120000.0}, repayment_type)
            self.assertEqual({r['interest'] for r in rows}, {1200.0}, repayment_type)
            self.assertEqual((rows[-1]['principal'], rows[-1]['emi'], rows[-1]['balance']), (120000.0, 121200.0, 0.0), repayment_type)
            self.assertEqual(rows[0]['emi'], 1200.0, repayment_type)

    def test_month_labels_roll_over_the_year(self):
        loan = self.loan('1200', '0', 12, started=date(today().year, 11, 15) if today() > date(today().year, 11, 15) else today())
        rows = self.schedule(loan)
        self.assertEqual(len({r['month'] for r in rows}), len(rows))


class TestExtraEmiSavings(LoanBase):
    def test_one_extra_emi_a_year_saves_interest_and_time(self):
        loan = self.loan('1000000', '10', 120, started=today())
        result = LoanService.calculate_extra_emi_savings(loan)
        self.assertEqual(result['emi'], LoanService.calculate_emi(1000000, 10, 120))
        self.assertEqual(result['normal_months'], 120)
        self.assertLess(result['extra_months'], 120)
        self.assertEqual(result['months_saved'], result['normal_months'] - result['extra_months'])
        self.assertGreater(result['interest_saved'], 0)
        self.assertEqual(result['years_saved'], round(result['months_saved'] / 12, 1))
        self.assertAlmostEqual(result['normal_interest'], float(D(str(result['emi'])) * 120 - D('1000000')), delta=5)

    def test_nothing_to_report_when_paid_off_past_term_or_not_an_emi_loan(self):
        paid = self.loan('1000', '12', 12)
        self.pay(paid, 1000)
        self.assertIsNone(LoanService.calculate_extra_emi_savings(paid))
        self.assertIsNone(LoanService.calculate_extra_emi_savings(self.loan('1000', '12', 3, started=today() - relativedelta(months=10), name='old')))
        self.assertIsNone(LoanService.calculate_extra_emi_savings(self.loan('1000', '12', 12, started=today(), repayment_type='BULLET', name='b')))

    def test_a_loan_that_has_not_started_uses_its_full_term(self):
        loan = self.loan('100000', '12', 12, started=today() + relativedelta(months=3))
        self.assertEqual(LoanService.calculate_extra_emi_savings(loan)['normal_months'], 12)


# ---------------------------------------------------------------------------
# Repayment model and loan lifecycle
# ---------------------------------------------------------------------------
class TestRepaymentModel(LoanBase):
    def build(self, loan, **kw):
        values = dict(loan=loan, from_account=self.cash, date=today(), amount=D('5000'),
                      principal_portion=D('4000'), interest_portion=D('1000'))
        values.update(kw)
        return LoanRepayment(**values)

    def test_a_valid_repayment_debits_the_account(self):
        loan = self.loan()
        self.build(loan).save()
        self.assertEqual(self.bal(self.cash), D('95000.00'))

    def test_rules(self):
        loan = self.loan()
        cases = [dict(amount=D('0'), principal_portion=D('0'), interest_portion=D('0')),
                 dict(amount=D('-5'), principal_portion=D('-5'), interest_portion=D('0')),
                 dict(principal_portion=D('-1'), interest_portion=D('5001')),
                 dict(interest_portion=D('-1'), principal_portion=D('5001')),
                 dict(principal_portion=D('3000')),                                 # 3000 + 1000 != 5000
                 dict(amount=D('150000'), principal_portion=D('149000'))]            # more than the principal
        for overrides in cases:
            with self.subTest(overrides=overrides), self.assertRaises(ValidationError):
                self.build(loan, **overrides).save()
        self.assertEqual(LoanRepayment.objects.count(), 0)
        self.assertEqual(self.bal(self.cash), D('100000.00'))

    def test_principal_cannot_exceed_what_is_left_after_prepayments_and_opening_paid(self):
        loan = self.loan('100000', opening_paid_principal=D('90000'))
        self.prepay(loan, 5000)
        with self.assertRaises(ValidationError):
            self.build(loan, amount=D('6000'), principal_portion=D('6000'), interest_portion=D('0')).save()   # only 5,000 left
        self.build(loan, amount=D('5000'), principal_portion=D('5000'), interest_portion=D('0')).save()

    def test_the_account_must_belong_to_the_loan_owner(self):
        other = self.make_user('other-repay')
        theirs = Account.objects.create(user=other, name='T', account_type='CASH_WALLET', balance=10, currency='₹')
        with self.assertRaises(ValidationError):
            self.build(self.loan(), from_account=theirs).save()

    def test_no_account_means_no_balance_change(self):
        self.build(self.loan(), from_account=None).save()
        self.assertEqual(self.bal(self.cash), D('100000.00'))

    def test_update_applies_the_difference_and_account_moves(self):
        bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('50000'), currency='₹')
        loan = self.loan()
        r = self.build(loan)
        r.save()
        r.amount, r.principal_portion = D('7000'), D('6000')
        r.save()
        self.assertEqual(self.bal(self.cash), D('93000.00'))
        r.from_account = bank
        r.save()
        self.assertEqual((self.bal(self.cash), self.bal(bank)), (D('100000.00'), D('43000.00')))

    def test_delete_restores_the_balance(self):
        r = self.build(self.loan())
        r.save()
        r.delete()
        self.assertEqual(self.bal(self.cash), D('100000.00'))

    def test_foreign_currency_loan(self):
        seed_fx()
        loan = self.loan('1000', currency='$', name='usd')
        r = LoanRepayment(loan=loan, from_account=self.cash, date=today(), amount=D('50'),
                          principal_portion=D('40'), interest_portion=D('10'))
        r.save()
        self.assertEqual((r.exchange_rate, r.base_amount), (D('80'), D('4000.00')))
        self.assertEqual(self.bal(self.cash), D('96000.00'))          # $50 -> ₹4,000
        r.delete()
        self.assertEqual(self.bal(self.cash), D('100000.00'))

    def test_audit_log_on_create_and_update(self):
        r = self.build(self.loan())
        r.save()
        r.amount, r.principal_portion = D('6000'), D('5000')
        r.save()
        logs = FinancialAuditLog.objects.filter(model_name='LoanRepayment', object_id=r.id).order_by('timestamp', 'id')
        self.assertEqual([x.action for x in logs], ['CREATE', 'UPDATE'])

    def test_deleting_a_loan_removes_its_repayments_and_gives_the_money_back(self):
        loan = self.loan()
        self.pay(loan, 4000, 1000)
        self.pay(loan, 4000, 1000, when=today() - timedelta(days=30))
        self.prepay(loan, 100)
        loan.delete()
        self.assertEqual(LoanRepayment.objects.count(), 0)
        self.assertEqual(self.bal(self.cash), D('100000.00'))
        self.assertIsNone(CapitalEvent.objects.get().linked_loan)      # the event stays, unlinked

    def test_deleting_a_loan_removes_its_recurring_schedule(self):
        loan = self.loan()
        RecurringTransaction.objects.create(user=self.user, transaction_type='LOAN', amount=D('5000'), currency='₹',
                                            account=self.cash, loan=loan, frequency='MONTHLY', start_date=today(), description='emi')
        loan.delete()
        self.assertEqual(RecurringTransaction.objects.count(), 0)


class TestLoanLifecycle(LoanBase):
    def active(self, loan):
        loan.refresh_from_db()
        return loan.is_active

    def test_paying_off_the_principal_closes_the_loan_and_deleting_the_payment_reopens_it(self):
        loan = self.loan('5000')
        r = self.pay(loan, 5000)
        self.assertFalse(self.active(loan))
        r.delete()
        self.assertTrue(self.active(loan))

    def test_a_prepayment_can_close_and_reopen_it(self):
        loan = self.loan('5000')
        e = self.prepay(loan, 5000)
        self.assertFalse(self.active(loan))
        e.delete()
        self.assertTrue(self.active(loan))

    def test_part_payment_keeps_it_open(self):
        loan = self.loan('5000')
        self.pay(loan, 4999)
        self.assertTrue(self.active(loan))

    def test_opening_paid_principal_counts_towards_closing(self):
        loan = self.loan('5000', opening_paid_principal=D('4000'))
        self.pay(loan, 1000)
        self.assertFalse(self.active(loan))

    def test_closed_loans_do_not_count_as_liabilities(self):
        loan = self.loan('5000')
        self.pay(loan, 5000)
        self.assertEqual(LoanService.get_total_liabilities(self.user), 0.0)


class TestPlanQuota(LoanBase):
    tier = 'PLUS'

    def test_quotas_match_the_guide(self):
        self.assertEqual((get_limit('FREE', 'loans'), get_limit('PLUS', 'loans'), get_limit('PRO', 'loans')), (0, 1, -1))

    def test_plus_has_room_for_one_active_loan(self):
        profile = self.user.profile
        self.assertTrue(profile.can_add_loan())
        self.loan()
        self.assertFalse(profile.can_add_loan())

    def test_closing_a_loan_frees_its_slot(self):
        """Regression: closed loans kept using up the quota forever."""
        loan = self.loan('1000')
        self.pay(loan, 1000)
        self.assertFalse(Loan.objects.get(pk=loan.pk).is_active)
        self.assertTrue(self.user.profile.can_add_loan())

    def test_pro_is_unlimited(self):
        profile = self.user.profile
        profile.tier = 'PRO'
        profile.save()
        for i in range(4):
            self.loan(name=f'L{i}')
        self.assertTrue(profile.can_add_loan())


# ---------------------------------------------------------------------------
# Forms
# ---------------------------------------------------------------------------
class TestLoanForms(LoanBase):
    def data(self, **overrides):
        data = {'name': 'Car loan', 'loan_type': 'CAR', 'initial_principal': '500000', 'duration_months': '60',
                'start_date': today().isoformat(), 'currency': '₹', 'interest_rate': '9.5'}
        data.update(overrides)
        return data

    def form(self, **overrides):
        return LoanForm(self.data(**overrides), user=self.user)

    def test_valid_and_required(self):
        self.assertTrue(self.form().is_valid())
        form = LoanForm({}, user=self.user)
        self.assertFalse(form.is_valid())
        for field in ('name', 'initial_principal', 'duration_months', 'start_date', 'interest_rate'):
            self.assertIn(field, form.errors)

    def test_principal_must_be_positive(self):
        for bad in ('0', '-1', 'abc', '1.234'):
            self.assertIn('initial_principal', self.form(initial_principal=bad).errors, bad)

    def test_duration_bounds(self):
        for bad in ('0', '-6', '601', 'x'):
            self.assertIn('duration_months', self.form(duration_months=bad).errors, bad)
        for ok in ('1', '600'):
            self.assertTrue(self.form(duration_months=ok).is_valid(), ok)

    def test_rate_bounds(self):
        for bad in ('-0.01', '100.01', '250', 'x'):
            self.assertIn('interest_rate', self.form(interest_rate=bad).errors, bad)
        for ok in ('0', '100', '8.75'):
            self.assertTrue(self.form(interest_rate=ok).is_valid(), ok)

    def test_loan_type_and_currency_must_be_known(self):
        self.assertIn('loan_type', self.form(loan_type='GOLD').errors)
        self.assertIn('currency', self.form(currency='XXX').errors)
        for code, _label in Loan.LOAN_TYPES:
            self.assertTrue(self.form(loan_type=code).is_valid(), code)

    def test_editing_shows_the_latest_rate(self):
        loan = self.loan(rate='9')
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('11'), effective_date=today())
        self.assertEqual(LoanForm(instance=loan, user=self.user).fields['interest_rate'].initial, D('11'))

    def test_rate_update_form(self):
        valid = LoanInterestRateForm({'interest_rate': '9.5', 'effective_date': today().isoformat()})
        self.assertTrue(valid.is_valid())
        for bad in ('-1', '101', 'x', ''):
            self.assertFalse(LoanInterestRateForm({'interest_rate': bad, 'effective_date': today().isoformat()}).is_valid(), bad)
        self.assertFalse(LoanInterestRateForm({'interest_rate': '9', 'effective_date': ''}).is_valid())


class TestRepaymentForm(LoanBase):
    def form(self, loan, **data):
        payload = {'from_account': str(self.cash.id), 'date': today().isoformat()}
        payload.update(data)
        return LoanRepaymentForm(payload, user=self.user, loan=loan)

    def valid(self, loan, **data):
        form = self.form(loan, **data)
        self.assertTrue(form.is_valid(), dict(form.errors))
        return form.cleaned_data

    def test_initial_suggestion_is_the_emi_split(self):
        loan = self.loan('100000', '12', 12, started=today())
        form = LoanRepaymentForm(user=self.user, loan=loan)
        self.assertEqual(form.fields['amount'].initial, LoanService.calculate_emi(100000, 12, 12))
        self.assertEqual(form.fields['interest_portion'].initial, 1000.0)
        self.assertEqual(form.fields['principal_portion'].initial, round(LoanService.calculate_emi(100000, 12, 12) - 1000, 2))

    def test_amount_only_is_split_automatically(self):
        loan = self.loan('100000', '12')
        cleaned = self.valid(loan, amount='5000')
        self.assertEqual((cleaned['amount'], cleaned['interest_portion'], cleaned['principal_portion']),
                         (D('5000.00'), D('1000.00'), D('4000.00')))

    def test_an_amount_below_the_interest_is_all_interest(self):
        cleaned = self.valid(self.loan('100000', '12'), amount='400')
        self.assertEqual((cleaned['interest_portion'], cleaned['principal_portion']), (D('400.00'), D('0.00')))

    def test_explicit_split_must_add_up(self):
        loan = self.loan()
        self.valid(loan, amount='5000', principal_portion='4000', interest_portion='1000')
        form = self.form(loan, amount='5000', principal_portion='3000', interest_portion='1000')
        self.assertFalse(form.is_valid())
        self.assertIn('amount', form.errors)

    def test_one_portion_fills_in_the_other(self):
        loan = self.loan()
        cleaned = self.valid(loan, amount='5000', principal_portion='4500')
        self.assertEqual(cleaned['interest_portion'], D('500.00'))
        cleaned = self.valid(loan, amount='5000', interest_portion='700')
        self.assertEqual(cleaned['principal_portion'], D('4300.00'))

    def test_negative_values_are_rejected(self):
        loan = self.loan()
        for data in ({'amount': '0'}, {'amount': '-5'}, {'amount': '5000', 'principal_portion': '-1', 'interest_portion': '5001'},
                     {'amount': '5000', 'principal_portion': '5001', 'interest_portion': '-1'}):
            self.assertFalse(self.form(loan, **data).is_valid(), data)

    def test_paying_off_in_full_caps_the_principal_to_what_is_left(self):
        loan = self.loan('1000', '12')
        cleaned = self.valid(loan, amount='1500', principal_portion='1400', interest_portion='100')
        self.assertEqual((cleaned['principal_portion'], cleaned['interest_portion'], cleaned['amount']),
                         (D('1000.00'), D('100.00'), D('1100.00')))

    def test_the_cap_includes_opening_paid_principal(self):
        loan = self.loan('100000', '0', opening_paid_principal=D('90000'))
        cleaned = self.valid(loan, amount='15000', principal_portion='15000', interest_portion='0')
        self.assertEqual(cleaned['principal_portion'], D('10000.00'))

    def test_future_dates_are_rejected(self):
        loan = self.loan()
        self.assertFalse(self.form(loan, amount='5000', date=(today() + timedelta(days=20)).isoformat()).is_valid())
        self.assertTrue(self.form(loan, amount='5000', date=(today() + timedelta(days=1)).isoformat()).is_valid())

    def test_several_date_formats_are_understood(self):
        loan = self.loan()
        for text in ('2026-03-05', '05/03/2026', '05-03-2026'):
            self.assertTrue(self.form(loan, amount='5000', date=text).is_valid(), text)

    def test_recurring_needs_a_frequency(self):
        loan = self.loan()
        self.assertFalse(self.form(loan, amount='5000', add_to_recurring='on', recurring_frequency='').is_valid())
        self.assertTrue(self.form(loan, amount='5000', add_to_recurring='on', recurring_frequency='MONTHLY').is_valid())

    def test_account_must_be_own_and_active(self):
        other = self.make_user('other-repay-form')
        theirs = Account.objects.create(user=other, name='T', account_type='CASH_WALLET', balance=10, currency='₹')
        self.assertFalse(self.form(self.loan(), amount='5000', from_account=str(theirs.id)).is_valid())


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------
class TestLoanAccessAndList(LoanBase):
    url = reverse('loan-list')

    def test_login_required(self):
        self.client.logout()
        for name, kwargs in (('loan-list', {}), ('loan-create', {})):
            self.assertEqual(self.client.get(reverse(name, kwargs=kwargs)).status_code, 302)

    def test_free_plan_is_sent_to_pricing_from_every_loan_page(self):
        free = self.make_user('free-loans', tier='FREE')
        self.client.force_login(free)
        loan = self.loan(user=free)
        for name, kwargs in (('loan-create', {}), ('loan-detail', {'pk': loan.pk}),
                             ('loan-edit', {'pk': loan.pk}), ('loan-tab-schedule', {'pk': loan.pk}),
                             ('loan-tab-history', {'pk': loan.pk})):
            with self.subTest(page=name):
                self.assertRedirects(self.client.get(reverse(name, kwargs=kwargs)), reverse('pricing'), fetch_redirect_response=False)
        # what they already have is listed (locked) and can be deleted; with nothing there, the list goes to the plans too
        self.assertEqual(self.client.get(reverse('loan-list')).status_code, 200)
        self.client.post(reverse('loan-delete', kwargs={'pk': loan.pk}))
        self.assertFalse(Loan.objects.filter(pk=loan.pk).exists())
        self.assertRedirects(self.client.get(reverse('loan-list')), reverse('pricing'), fetch_redirect_response=False)

    def ctx(self, **params):
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200)
        return response.context

    def test_status_filter_and_counts(self):
        active = self.loan(name='active')
        closed = self.loan('100', name='closed')
        self.pay(closed, 100)
        names = lambda **p: [s['loan'].name for s in self.ctx(**p)['loan_summaries']]
        self.assertEqual(names(), ['active'])
        self.assertEqual(names(status='inactive'), ['closed'])
        self.assertEqual(set(names(status='all')), {'active', 'closed'})
        self.assertEqual(names(status='garbage'), ['active'])
        ctx = self.ctx()
        self.assertEqual((ctx['active_count'], ctx['inactive_count'], ctx['all_count']), (1, 1, 2))

    def test_only_own_loans_and_newest_first(self):
        old = self.loan(name='old', started=today() - relativedelta(months=5))
        new = self.loan(name='new', started=today() - relativedelta(months=1))
        other = self.make_user('other-loan-list')
        self.loan(name='secret', user=other)
        self.assertEqual([s['loan'].name for s in self.ctx()['loan_summaries']], ['new', 'old'])
        self.assertNotContains(self.client.get(self.url), 'secret')

    def test_card_numbers_and_progress(self):
        loan = self.loan('100000', opening_paid_principal=D('10000'))
        self.pay(loan, 20000, 3000)
        self.prepay(loan, 10000)
        s = self.ctx()['loan_summaries'][0]
        self.assertEqual((s['principal_paid'], s['capital_prepaid'], s['opening_paid'], s['interest_paid'],
                          s['total_paid'], s['remaining_principal']), (20000.0, 10000.0, 10000.0, 3000.0, 23000.0, 60000.0))
        self.assertEqual(s['progress'], 40.0)

    def test_portfolio_totals(self):
        a = self.loan('100000', name='a')
        self.pay(a, 20000, 2000)
        b = self.loan('50000', name='b', opening_paid_principal=D('10000'))
        self.prepay(b, 5000)
        ctx = self.ctx()
        totals = ctx['portfolio_totals']
        self.assertEqual(totals['tot_principal_paid'], 20000 + 5000 + 10000)
        self.assertEqual(totals['tot_interest_paid'], 2000)
        self.assertEqual(totals['tot_remaining_debt'], 80000 + 35000)
        self.assertEqual(ctx['total_debt'], 115000.0)
        self.assertEqual(totals['paid_pct'], round(35000 / 150000 * 100, 1))
        self.assertEqual(round(totals['paid_pct'] + totals['remaining_pct'], 1), 100.0)
        self.assertEqual(ctx['portfolio_breakdown_chart']['values'], [35000, 2000, 115000])
        chart = ctx['loan_comparison_chart']
        self.assertEqual(sorted(chart['principal_paid']), [15000, 20000])

    def test_portfolio_converts_foreign_loans_to_the_base_currency(self):
        seed_fx()
        self.loan('100000', name='inr')
        self.loan('1000', name='usd', currency='$')
        ctx = self.ctx()
        self.assertEqual(ctx['total_debt'], 180000.0)
        self.assertEqual(ctx['portfolio_totals']['tot_remaining_debt'], 180000.0)
        cards = {s['loan'].name: s['remaining_principal'] for s in ctx['loan_summaries']}
        self.assertEqual(cards['usd'], 1000.0)               # each card stays in its own currency

    def test_empty_portfolio(self):
        ctx = self.ctx()
        self.assertEqual((ctx['total_debt'], ctx['portfolio_totals']['paid_pct'], ctx['portfolio_totals']['remaining_pct']), (0.0, 0.0, 0.0))

    def test_htmx_partial(self):
        partial = [t.name for t in self.client.get(self.url, HTTP_HX_REQUEST='true').templates]
        self.assertIn('expenses/partials/_loan_list_partial.html', partial)
        self.assertNotIn('expenses/loan_list.html', partial)


class TestLoanCreateEditDelete(LoanBase):
    def payload(self, **overrides):
        data = {'name': 'Car loan', 'loan_type': 'CAR', 'initial_principal': '500000', 'duration_months': '60',
                'start_date': today().isoformat(), 'currency': '₹', 'interest_rate': '9.5'}
        data.update(overrides)
        return data

    def test_create_makes_the_loan_and_its_first_rate(self):
        response = self.client.post(reverse('loan-create'), self.payload())
        self.assertRedirects(response, reverse('loan-list'))
        loan = Loan.objects.get()
        self.assertEqual((loan.user, loan.name, loan.loan_type, loan.initial_principal, loan.duration_months,
                          loan.currency, loan.repayment_type, loan.is_active),
                         (self.user, 'Car loan', 'CAR', D('500000.00'), 60, '₹', 'EMI', True))
        rate = loan.interest_rates.get()
        self.assertEqual((rate.interest_rate, rate.effective_date), (D('9.50'), loan.start_date))
        self.assertIn('Loan created successfully!', self.messages(response))

    def test_create_rejects_bad_input(self):
        for override in ({'initial_principal': '0'}, {'initial_principal': '-5'}, {'duration_months': '0'},
                         {'duration_months': '9999'}, {'interest_rate': '-1'}, {'interest_rate': '150'}, {'name': ''}):
            with self.subTest(override=override):
                self.assertEqual(self.client.post(reverse('loan-create'), self.payload(**override)).status_code, 200)
        self.assertEqual(Loan.objects.count(), 0)

    def test_create_is_blocked_at_the_plan_quota(self):
        plus = self.make_user('plus-loans', tier='PLUS')
        self.client.force_login(plus)
        self.loan(user=plus)
        response = self.client.post(reverse('loan-create'), self.payload())
        self.assertRedirects(response, reverse('pricing'), fetch_redirect_response=False)
        self.assertEqual(Loan.objects.filter(user=plus).count(), 1)

    def test_edit_updates_fields_and_the_only_rate(self):
        loan = self.loan('100000', '12', started=today() - relativedelta(months=3))
        response = self.client.post(reverse('loan-edit', kwargs={'pk': loan.pk}), self.payload(
            name='Renamed', initial_principal='150000', interest_rate='10', start_date=(today() - relativedelta(months=6)).isoformat()))
        self.assertRedirects(response, reverse('loan-list'))
        loan.refresh_from_db()
        self.assertEqual((loan.name, loan.initial_principal), ('Renamed', D('150000.00')))
        rate = loan.interest_rates.get()
        self.assertEqual((rate.interest_rate, rate.effective_date), (D('10.00'), loan.start_date))
        self.assertIn('Loan updated successfully!', self.messages(response))

    def test_edit_leaves_a_rate_history_alone(self):
        loan = self.loan('100000', '12')
        later = LoanInterestRate.objects.create(loan=loan, interest_rate=D('15'), effective_date=today())
        self.client.post(reverse('loan-edit', kwargs={'pk': loan.pk}), self.payload(interest_rate='9'))
        later.refresh_from_db()
        self.assertEqual(later.interest_rate, D('15.00'))
        self.assertEqual(loan.interest_rates.count(), 2)

    def test_edit_reopens_a_closed_loan_when_the_principal_goes_up(self):
        """Regression: editing never re-checked whether the loan was still open."""
        loan = self.loan('1000')
        self.pay(loan, 1000)
        self.assertFalse(Loan.objects.get(pk=loan.pk).is_active)
        self.client.post(reverse('loan-edit', kwargs={'pk': loan.pk}), self.payload(initial_principal='5000', start_date=loan.start_date.isoformat()))
        self.assertTrue(Loan.objects.get(pk=loan.pk).is_active)

    def test_edit_closes_a_loan_when_the_principal_drops_to_what_is_paid(self):
        loan = self.loan('5000')
        self.pay(loan, 1000)
        self.client.post(reverse('loan-edit', kwargs={'pk': loan.pk}), self.payload(initial_principal='1000', start_date=loan.start_date.isoformat()))
        self.assertFalse(Loan.objects.get(pk=loan.pk).is_active)

    def test_other_users_loans_are_404_everywhere(self):
        other = self.make_user('other-loan-edit')
        theirs = self.loan(user=other)
        for name in ('loan-edit', 'loan-detail', 'loan-tab-schedule', 'loan-tab-history'):
            self.assertEqual(self.client.get(reverse(name, kwargs={'pk': theirs.pk})).status_code, 404, name)
        self.assertEqual(self.client.post(reverse('loan-edit', kwargs={'pk': theirs.pk}), self.payload()).status_code, 404)
        self.assertEqual(self.client.post(reverse('loan-delete', kwargs={'pk': theirs.pk})).status_code, 404)
        self.assertEqual(self.client.post(reverse('loan-repayment-create', kwargs={'pk': theirs.pk}), {}).status_code, 404)
        self.assertEqual(self.client.post(reverse('loan-rate-update', kwargs={'pk': theirs.pk}), {}).status_code, 404)
        self.assertTrue(Loan.objects.filter(pk=theirs.pk).exists())

    def test_delete_removes_the_loan_gives_money_back_and_says_so(self):
        loan = self.loan()
        self.pay(loan, 4000, 1000)
        self.assertEqual(self.bal(self.cash), D('95000.00'))
        response = self.client.post(reverse('loan-delete', kwargs={'pk': loan.pk}))
        self.assertRedirects(response, reverse('loan-list'))
        self.assertFalse(Loan.objects.filter(pk=loan.pk).exists())
        self.assertEqual(self.bal(self.cash), D('100000.00'))
        self.assertIn('Loan deleted successfully.', self.messages(response))

    def test_opening_the_delete_url_does_not_crash_and_deletes_nothing(self):
        """Regression: GET /loans/<id>/delete/ raised TemplateDoesNotExist."""
        loan = self.loan()
        response = self.client.get(reverse('loan-delete', kwargs={'pk': loan.pk}))
        self.assertRedirects(response, reverse('loan-detail', kwargs={'pk': loan.uuid}), fetch_redirect_response=False)
        self.assertTrue(Loan.objects.filter(pk=loan.pk).exists())

    def test_delete_by_uuid(self):
        loan = self.loan()
        self.client.post(reverse('loan-delete', kwargs={'pk': loan.uuid}))
        self.assertFalse(Loan.objects.filter(pk=loan.pk).exists())


class TestLoanDetail(LoanBase):
    def detail(self, loan):
        response = self.client.get(reverse('loan-detail', kwargs={'pk': loan.pk}))
        self.assertEqual(response.status_code, 200)
        return response.context

    def test_summary_schedule_and_history(self):
        loan = self.loan('100000', '12', 12, started=today() - relativedelta(months=2))
        self.pay(loan, 8000, 1000, when=today() - timedelta(days=30))
        self.pay(loan, 8100, 900)
        ctx = self.detail(loan)
        self.assertEqual(ctx['summary']['principal_paid'], 16100.0)
        self.assertEqual([r.principal_portion for r in ctx['repayments']], [D('8100.00'), D('8000.00')])   # newest first
        self.assertEqual(len(ctx['schedule']), 10)
        self.assertIsNotNone(ctx['extra_emi_savings'])

    def test_breakdown_chart_adds_up_to_the_loan(self):
        loan = self.loan('100000', opening_paid_principal=D('5000'))
        self.pay(loan, 10000, 500)
        self.prepay(loan, 15000)
        labels_values = self.detail(loan)['breakdown_chart_data']['values']
        principal_paid, interest_paid, remaining = labels_values
        self.assertEqual((principal_paid, interest_paid, remaining), (30000.0, 500.0, 70000.0))
        self.assertEqual(principal_paid + remaining, 100000.0)

    def test_linked_capital_events_are_listed_with_their_total(self):
        loan = self.loan('100000')
        self.prepay(loan, 15000, 'loan_down_payment')
        self.prepay(loan, 1000, 'other')
        ctx = self.detail(loan)
        self.assertEqual(len(ctx['linked_capital_events']), 2)
        self.assertEqual(ctx['linked_capital_total'], 16000.0)

    def test_amortization_chart_for_an_open_loan_joins_history_and_future(self):
        loan = self.loan('100000', '12', 12, started=today() - relativedelta(months=2))
        self.pay(loan, 8000, 1000, when=today() - timedelta(days=30))
        chart = self.detail(loan)['amortization_chart_data']
        self.assertFalse(chart['is_historical'])
        self.assertEqual(chart['history_count'], 1)
        self.assertEqual(len(chart['labels']), 1 + 10)
        self.assertEqual(chart['balance'][-1], 0.0)
        self.assertEqual(chart['balance'][0], 92000.0)

    def test_a_paid_off_loan_shows_its_history_only(self):
        loan = self.loan('1000', '12', 12)
        self.pay(loan, 1000, 10)
        ctx = self.detail(loan)
        self.assertEqual(ctx['schedule'], [])
        self.assertTrue(ctx['amortization_chart_data']['is_historical'])
        self.assertEqual(ctx['amortization_chart_data']['balance'][-1], 0.0)
        self.assertIsNone(ctx['extra_emi_savings'])

    def test_empty_loan_has_a_schedule_but_no_history(self):
        ctx = self.detail(self.loan('100000', '12', 12, started=today()))
        self.assertEqual(len(ctx['schedule']), 12)
        self.assertEqual(ctx['amortization_chart_data']['history_count'], 0)

    def test_trend_text(self):
        loan = self.loan('100000', '12', 12, started=today() - relativedelta(months=4))
        for m in (3, 2, 1):
            self.pay(loan, 5000, 100, when=today() - relativedelta(months=m))
        text = self.detail(loan)['trend_summary_text']
        self.assertIn('95,000', text)
        self.assertIn('85,000', text)

    def test_tabs_render(self):
        loan = self.loan()
        self.pay(loan, 1000, 10)
        sched = self.client.get(reverse('loan-tab-schedule', kwargs={'pk': loan.pk}))
        hist = self.client.get(reverse('loan-tab-history', kwargs={'pk': loan.pk}))
        self.assertEqual((sched.status_code, hist.status_code), (200, 200))
        self.assertEqual(len(hist.context['repayments']), 1)
        self.assertTrue(sched.context['schedule'])


class TestRepaymentViews(LoanBase):
    def post(self, loan, **overrides):
        data = {'from_account': str(self.cash.id), 'amount': '5000', 'principal_portion': '4000',
                'interest_portion': '1000', 'date': today().isoformat()}
        data.update(overrides)
        return self.client.post(reverse('loan-repayment-create', kwargs={'pk': loan.pk}), data)

    def test_record_a_repayment(self):
        loan = self.loan()
        response = self.post(loan)
        self.assertRedirects(response, reverse('loan-detail', kwargs={'pk': loan.uuid}), fetch_redirect_response=False)
        r = loan.repayments.get()
        self.assertEqual((r.amount, r.principal_portion, r.interest_portion, r.from_account), (D('5000'), D('4000'), D('1000'), self.cash))
        self.assertEqual(self.bal(self.cash), D('95000.00'))
        self.assertIn('Repayment recorded successfully!', self.messages(response))

    def test_amount_only_is_split_with_the_loans_interest(self):
        loan = self.loan('100000', '12')
        self.post(loan, principal_portion='', interest_portion='')
        r = loan.repayments.get()
        self.assertEqual((r.interest_portion, r.principal_portion), (D('1000.00'), D('4000.00')))

    def test_invalid_repayments_are_refused_with_a_message(self):
        loan = self.loan()
        for override in ({'amount': '0'}, {'amount': '5000', 'principal_portion': '3000'},
                         {'date': (today() + timedelta(days=30)).isoformat()}, {'date': 'garbage'}):
            with self.subTest(override=override):
                response = self.post(loan, **override)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(any('Error recording repayment' in m for m in self.messages(response)))
        self.assertEqual(loan.repayments.count(), 0)
        self.assertEqual(self.bal(self.cash), D('100000.00'))

    def test_cannot_pay_from_someone_elses_account(self):
        other = self.make_user('other-repay-view')
        theirs = Account.objects.create(user=other, name='T', account_type='CASH_WALLET', balance=10, currency='₹')
        self.post(self.loan(), from_account=str(theirs.id))
        self.assertEqual(LoanRepayment.objects.count(), 0)

    def test_paying_the_last_of_the_principal_closes_the_loan(self):
        loan = self.loan('1000', '0')
        self.post(loan, amount='1000', principal_portion='1000', interest_portion='0')
        self.assertFalse(Loan.objects.get(pk=loan.pk).is_active)

    def test_conversion_failure_is_reported_and_nothing_is_saved(self):
        loan = self.loan('1000', currency='$')
        with patch('expenses.models.get_exchange_rate', side_effect=RuntimeError('fx down')):
            response = self.post(loan, amount='50', principal_portion='40', interest_portion='10')
        self.assertTrue(any('currency conversion failed' in m for m in self.messages(response)))
        self.assertEqual(LoanRepayment.objects.count(), 0)

    def test_make_recurring_creates_one_schedule(self):
        loan = self.loan()
        response = self.post(loan, add_to_recurring='on', recurring_frequency='MONTHLY')
        rt = RecurringTransaction.objects.get()
        self.assertEqual((rt.transaction_type, rt.loan, rt.amount, rt.frequency, rt.account, rt.start_date, rt.description),
                         ('LOAN', loan, D('5000.00'), 'MONTHLY', self.cash, today(), 'Loan EMI: Home'))
        self.assertIn('Recurring loan repayment created.', self.messages(response))

    def test_make_recurring_twice_with_identical_details_makes_one(self):
        loan = self.loan()
        self.post(loan, add_to_recurring='on', recurring_frequency='MONTHLY')
        self.post(loan, add_to_recurring='on', recurring_frequency='MONTHLY', principal_portion='3999', interest_portion='1001')
        self.assertEqual(RecurringTransaction.objects.count(), 1)

    def test_make_recurring_collision_on_another_account_is_a_warning_not_a_500(self):
        """Regression: IntegrityError from the schedule uniqueness rule escaped as a 500."""
        loan = self.loan()
        bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('50000'), currency='₹')
        self.post(loan, add_to_recurring='on', recurring_frequency='MONTHLY')
        response = self.post(loan, add_to_recurring='on', recurring_frequency='MONTHLY', from_account=str(bank.id))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(loan.repayments.count(), 2)                      # the payment itself was recorded
        self.assertEqual(RecurringTransaction.objects.count(), 1)
        self.assertTrue(any('identical recurring repayment already exists' in m for m in self.messages(response)))

    def test_delete_a_repayment(self):
        loan = self.loan()
        r = self.pay(loan, 4000, 1000)
        url = reverse('loan-repayment-delete', kwargs={'pk': r.pk})
        response = self.client.post(url)
        self.assertRedirects(response, reverse('loan-detail', kwargs={'pk': loan.uuid}), fetch_redirect_response=False)
        self.assertFalse(LoanRepayment.objects.filter(pk=r.pk).exists())
        self.assertEqual(self.bal(self.cash), D('100000.00'))
        self.assertIn('Repayment deleted successfully.', self.messages(response))

    def test_opening_the_repayment_delete_url_does_not_crash(self):
        r = self.pay(self.loan(), 4000, 1000)
        response = self.client.get(reverse('loan-repayment-delete', kwargs={'pk': r.pk}))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(LoanRepayment.objects.filter(pk=r.pk).exists())

    def test_repayment_delete_next_param_only_same_site(self):
        loan = self.loan()
        r1, r2 = self.pay(loan, 100), self.pay(loan, 100, when=today() - timedelta(days=3))
        self.assertEqual(self.client.post(reverse('loan-repayment-delete', kwargs={'pk': r1.pk}) + '?next=/loans/').url, '/loans/')
        self.assertEqual(self.client.post(reverse('loan-repayment-delete', kwargs={'pk': r2.pk}) + '?next=https://evil.example/').url,
                         reverse('loan-detail', kwargs={'pk': loan.uuid}))

    def test_other_users_repayment_cannot_be_deleted(self):
        other = self.make_user('other-repay-del')
        theirs_loan = self.loan(user=other)
        theirs = LoanRepayment.objects.create(loan=theirs_loan, date=today(), amount=D('10'), principal_portion=D('10'), interest_portion=D('0'))
        self.assertEqual(self.client.post(reverse('loan-repayment-delete', kwargs={'pk': theirs.pk})).status_code, 404)
        self.assertTrue(LoanRepayment.objects.filter(pk=theirs.pk).exists())


class TestRateUpdates(LoanBase):
    def update(self, loan, **data):
        payload = {'interest_rate': '9.5', 'effective_date': today().isoformat()}
        payload.update(data)
        return self.client.post(reverse('loan-rate-update', kwargs={'pk': loan.pk}), payload)

    def test_add_a_rate(self):
        loan = self.loan(rate='12')
        response = self.update(loan)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(loan.interest_rates.count(), 2)
        self.assertEqual(loan.interest_rates.order_by('-effective_date').first().interest_rate, D('9.50'))
        self.assertIn('Interest rate updated successfully!', self.messages(response))

    def test_invalid_rates_are_refused(self):
        loan = self.loan(rate='12')
        for data in ({'interest_rate': '-1'}, {'interest_rate': '101'}, {'interest_rate': 'x'}, {'effective_date': ''}):
            with self.subTest(data=data):
                response = self.update(loan, **data)
                self.assertTrue(any('Error updating interest rate' in m for m in self.messages(response)))
        self.assertEqual(loan.interest_rates.count(), 1)

    def test_the_schedule_follows_the_new_rate_once_it_is_in_force(self):
        loan = self.loan('100000', '12', 12, started=today())
        self.update(loan, interest_rate='24', effective_date=today().isoformat())
        self.assertEqual(LoanService.generate_amortization_schedule(Loan.objects.get(pk=loan.pk))[0]['interest'], 2000.0)

    def test_a_scheduled_future_rate_changes_nothing_yet(self):
        loan = self.loan('100000', '12', 12, started=today())
        self.update(loan, interest_rate='24', effective_date=(today() + timedelta(days=60)).isoformat())
        self.assertEqual(LoanService.generate_amortization_schedule(Loan.objects.get(pk=loan.pk))[0]['interest'], 1000.0)


# ---------------------------------------------------------------------------
# Posting engine and loans
# ---------------------------------------------------------------------------
class TestEngineRates(LoanBase):
    def schedule_emi(self, loan, amount='5000', start=None):
        return RecurringTransaction.objects.create(
            user=self.user, transaction_type='LOAN', amount=D(amount), currency='₹', account=self.cash, loan=loan,
            frequency='MONTHLY', start_date=start or today(), description='EMI')

    def test_a_rate_that_starts_in_the_future_is_not_applied_today(self):
        """Regression: the newest rate was used even if it only starts months from now."""
        loan = self.loan('100000', '12', started=today())
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('24'), effective_date=today() + relativedelta(months=6))
        self.schedule_emi(loan)
        process_user_recurring_transactions(self.user, force=True)
        self.assertEqual(loan.repayments.get().interest_portion, D('1000.00'))

    def test_catching_up_across_a_rate_change_uses_the_rate_of_each_month(self):
        start = today() - relativedelta(months=3)
        loan = self.loan('100000', '12', 24, started=start)
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('24'), effective_date=start + relativedelta(months=2))
        self.schedule_emi(loan, start=start)
        process_user_recurring_transactions(self.user, force=True)
        rows = list(loan.repayments.order_by('date'))
        self.assertEqual(len(rows), 4)
        # months 0 and 1 at 12%, months 2 and 3 at 24% on the then-remaining balance
        balance = D('100000')
        for index, row in enumerate(rows):
            rate = D('12') if index < 2 else D('24')
            expected_interest = (balance * rate / 100 / 12).quantize(D('0.01'))
            self.assertEqual(row.interest_portion, expected_interest, index)
            balance -= row.principal_portion

    def test_posted_interest_matches_the_amortization_schedule(self):
        loan = self.loan('100000', '12', 12, started=today())
        emi = LoanService.calculate_emi(100000, 12, 12)
        first = LoanService.generate_amortization_schedule(Loan.objects.get(pk=loan.pk))[0]   # before anything is posted
        self.schedule_emi(loan, amount=str(emi))
        process_user_recurring_transactions(self.user, force=True)
        posted = loan.repayments.get()
        self.assertEqual((float(posted.interest_portion), float(posted.principal_portion)), (first['interest'], first['principal']))

    def test_full_run_pays_the_loan_off_in_the_scheduled_number_of_months(self):
        start = today() - relativedelta(months=12)
        loan = self.loan('12000', '0', 12, started=start)
        self.schedule_emi(loan, amount='1000', start=start)
        process_user_recurring_transactions(self.user, force=True)
        self.assertEqual(loan.repayments.count(), 12)
        loan.refresh_from_db()
        self.assertFalse(loan.is_active)
        self.assertEqual(self.bal(self.cash), D('88000.00'))


class TestLoanFlowZeroRate(LoanBase):
    def test_zero_percent_loan_that_does_not_divide_evenly_can_be_created(self):
        """Regression: EMI 33333.3333 failed the amount's 2-decimal rule and the flow crashed."""
        from expenses.flows.registry import FlowRegistry
        flow = FlowRegistry.get('loan')
        form = flow.form_class(data=dict(name='Zero', principal='100000', annual_rate='0', tenure_months='3',
                                         start_date=today().isoformat(), create_repayment_schedule='on',
                                         payment_account=self.cash.id, repayment_type='EMI', loan_type='PERSONAL',
                                         repayment_is_active='on'), user=self.user)
        self.assertTrue(form.is_valid(), dict(form.errors))
        result = flow.commit(self.user, form.cleaned_data, uuid.uuid4())
        emi = next(o for o in result.created if isinstance(o, RecurringTransaction))
        self.assertEqual(emi.amount, D('33333.33'))


class TestEmiCalculatorPage(TestCase):
    def test_is_public_and_shows_the_defaults(self):
        response = self.client.get(reverse('loan-emi-calculator'))
        self.assertEqual(response.status_code, 200)
        ctx = response.context
        self.assertEqual((ctx['default_principal'], ctx['default_rate'], ctx['default_months']), (1000000, 10.5, 60))
        self.assertEqual(ctx['default_emi'], LoanService.calculate_emi(1000000, 10.5, 60))
        self.assertAlmostEqual(ctx['default_total_interest'], ctx['default_emi'] * 60 - 1000000, places=2)


class TestLoanDocs(LoanBase):
    def test_loan_types_match_the_guide(self):
        self.assertEqual([label for _code, label in Loan.LOAN_TYPES],
                         ['Home Loan', 'Car Loan', 'Personal Loan', 'Education Loan', 'Business Loan', 'Other'])
        self.assertEqual([code for code, _l in Loan.REPAYMENT_TYPE_CHOICES], ['EMI', 'BULLET', 'INTEREST_ONLY'])

    def test_the_guides_emi_example(self):
        self.assertEqual(round(LoanService.calculate_emi(120000, 14, 12)), 10774)


class TestRateChangeKeepsEmiOrTerm(LoanBase):
    """A bank keeps the EMI when the rate goes up and runs the loan longer; the person can instead keep the end date."""

    def setUp(self):
        super().setUp()
        self.loan_obj = self.loan('1000000', '8.45', 180, started=today())
        self.rt = RecurringTransaction.objects.create(
            user=self.user, transaction_type='LOAN', amount=D('9798.42'), currency='₹', account=self.cash, loan=self.loan_obj,
            frequency='MONTHLY', start_date=today() + timedelta(days=30), description='EMI')

    def post(self, rate, keep=None):
        data = {'interest_rate': rate, 'effective_date': today().isoformat()}
        if keep:
            data['keep'] = keep
        return self.client.post(reverse('loan-rate-update', kwargs={'pk': self.loan_obj.pk}), data)

    def test_months_to_repay_matches_the_emi_formula(self):
        emi = LoanService.calculate_emi(1000000, 8.45, 180)
        self.assertEqual(LoanService.months_to_repay(1000000, 8.45, emi), 180)
        self.assertIsNone(LoanService.months_to_repay(1000000, 12, 5000))      # does not cover the interest

    def test_a_higher_rate_keeps_the_emi_and_runs_the_loan_longer_by_default(self):
        self.post('8.7')
        self.loan_obj.refresh_from_db()
        self.rt.refresh_from_db()
        self.assertGreater(self.loan_obj.total_duration_months, 180)
        self.assertEqual(self.rt.amount, D('9798.42'))

    def test_a_lower_rate_keeping_the_emi_shortens_the_loan(self):
        self.post('7.5', 'emi')
        self.loan_obj.refresh_from_db()
        self.assertLess(self.loan_obj.total_duration_months, 180)

    def test_keeping_the_end_date_changes_the_emi_instead(self):
        self.post('8.7', 'term')
        self.loan_obj.refresh_from_db()
        self.rt.refresh_from_db()
        self.assertEqual(self.loan_obj.total_duration_months, 180)
        self.assertGreater(self.rt.amount, D('9798.42'))

    def test_an_emi_too_small_for_the_interest_leaves_the_term_alone(self):
        self.post('60', 'emi')
        self.loan_obj.refresh_from_db()
        self.assertEqual(self.loan_obj.total_duration_months, 180)
        self.assertEqual(self.loan_obj.interest_rates.count(), 2)

    def test_the_preview_gives_both_choices(self):
        r = self.client.get(reverse('loan-rate-preview', kwargs={'pk': self.loan_obj.pk}), {'rate': '8.7', 'date': today().isoformat()})
        d = r.json()
        self.assertTrue(d['ok'])
        self.assertGreater(d['emi']['delta'], 0)
        self.assertEqual(d['term']['delta'], 0)
        self.assertEqual(d['emi']['emi'], '9,798')
        self.assertFalse(self.client.get(reverse('loan-rate-preview', kwargs={'pk': self.loan_obj.pk}), {'rate': 'x'}).json()['ok'])

    def test_after_keeping_the_emi_the_schedule_shows_that_emi(self):
        from expenses.views.loans import _attach_posted_emi
        self.post('8.7', 'emi')
        loan = Loan.objects.get(pk=self.loan_obj.pk)
        _attach_posted_emi(loan)
        schedule = LoanService.generate_amortization_schedule(loan)
        self.assertEqual(schedule[0]['emi'], 9798.42)
        self.assertEqual(schedule[-1]['balance'], 0)

    def test_an_emi_far_from_the_formula_is_not_used_for_the_schedule(self):
        from expenses.views.loans import _attach_posted_emi
        self.rt.amount = D('2000')
        self.rt.save()
        loan = Loan.objects.get(pk=self.loan_obj.pk)
        _attach_posted_emi(loan)
        schedule = LoanService.generate_amortization_schedule(loan)
        self.assertGreater(schedule[0]['emi'], 9000)


class TestSecondPassFixes(LoanBase):
    """The loose ends of the second pass over the loans module."""

    def _rate_post(self, loan, rate, when, keep='emi'):
        return self.client.post(reverse('loan-rate-update', kwargs={'pk': loan.pk}),
                                {'interest_rate': rate, 'effective_date': when.isoformat(), 'keep': keep})

    def _loan_with_emi(self):
        loan = self.loan('1000000', '8.45', 180, started=today())
        rt = RecurringTransaction.objects.create(
            user=self.user, transaction_type='LOAN', amount=D('9798.42'), currency='₹', account=self.cash, loan=loan,
            frequency='MONTHLY', start_date=today() + timedelta(days=30), description='EMI')
        return loan, rt

    def test_deleting_a_topup_takes_the_rate_it_brought_with_it(self):
        loan = self.loan('100000', '10', 24, started=today() - relativedelta(months=3))
        topup = LoanTopUp.objects.create(loan=loan, date=today(), amount=D('50000'), extra_months=0)
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('11'), effective_date=today(), topup=topup)
        self.assertEqual(loan.interest_rates.count(), 2)
        topup.delete()
        self.assertEqual(loan.interest_rates.count(), 1)

    def test_a_rate_dated_ahead_waits_for_its_day_and_then_moves_the_end_once(self):
        loan, rt = self._loan_with_emi()
        later = today() + relativedelta(months=2)
        self._rate_post(loan, '9.5', later)
        loan.refresh_from_db()
        rate = loan.interest_rates.get(interest_rate=D('9.50'))
        self.assertFalse(rate.applied)
        self.assertEqual(loan.duration_months, 180)                      # (nothing moved yet)
        self.assertEqual(LoanService.apply_pending_rate_changes(loan, today()), 0)
        self.assertEqual(LoanService.apply_pending_rate_changes(loan, later), 1)
        loan.refresh_from_db()
        self.assertGreater(loan.duration_months, 180)
        moved = loan.duration_months
        self.assertEqual(LoanService.apply_pending_rate_changes(loan, later), 0)    # (applied once)
        loan.refresh_from_db()
        self.assertEqual(loan.duration_months, moved)

    def test_a_rate_dated_ahead_that_keeps_the_end_date_changes_the_emi_when_it_starts(self):
        loan, rt = self._loan_with_emi()
        later = today() + relativedelta(months=1)
        self._rate_post(loan, '9.5', later, keep='term')
        rt.refresh_from_db()
        self.assertEqual(rt.amount, D('9798.42'))
        LoanService.apply_pending_rate_changes(loan, later)
        rt.refresh_from_db()
        self.assertGreater(rt.amount, D('9798.42'))

    def test_sending_the_same_rate_twice_records_it_once(self):
        loan, rt = self._loan_with_emi()
        self._rate_post(loan, '8.7', today())
        loan.refresh_from_db()
        months = loan.duration_months
        self._rate_post(loan, '8.7', today())
        loan.refresh_from_db()
        self.assertEqual(loan.interest_rates.filter(interest_rate=D('8.70')).count(), 1)
        self.assertEqual(loan.duration_months, months)

    def test_a_rate_change_is_not_applied_when_it_cannot_be_recorded(self):
        loan, rt = self._loan_with_emi()
        with patch.object(LoanService, 'rate_change_plan', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self._rate_post(loan, '8.7', today())
        self.assertEqual(loan.interest_rates.count(), 1)

    def test_the_edit_form_locks_what_records_depend_on(self):
        loan = self.loan('100000', '10', 24)
        self.assertFalse(LoanForm(instance=loan, user=self.user).fields['currency'].disabled)
        self.pay(loan, '1000', '500')
        form = LoanForm(instance=loan, user=self.user)
        self.assertTrue(form.fields['currency'].disabled)
        self.assertTrue(form.fields['start_date'].disabled)
        self.assertFalse(form.fields['initial_principal'].disabled)
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('11'), effective_date=today())
        self.assertTrue(LoanForm(instance=loan, user=self.user).fields['interest_rate'].disabled)

    def test_deleting_with_no_currency_rate_leaves_everything_and_says_so(self):
        loan = self.loan('100000', '10', 24)
        repayment = self.pay(loan, '1000', '500')
        with patch.object(LoanRepayment, 'delete', side_effect=RuntimeError('no rate')):
            r = self.client.post(reverse('loan-repayment-delete', kwargs={'pk': repayment.pk}))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(LoanRepayment.objects.filter(pk=repayment.pk).exists())
        self.assertTrue(any('currency rate' in m for m in self.messages(r)))

    def test_two_runs_of_the_posting_do_not_post_an_emi_twice(self):
        loan, rt = self._loan_with_emi()
        RecurringTransaction.objects.filter(pk=rt.pk).update(start_date=today() - timedelta(days=1), next_due_date=today() - timedelta(days=1))
        process_user_recurring_transactions(self.user, force=True)
        count = LoanRepayment.objects.filter(loan=loan).count()
        self.assertEqual(count, 1)
        process_user_recurring_transactions(self.user, force=True)
        self.assertEqual(LoanRepayment.objects.filter(loan=loan).count(), count)


class TestSetYourOwnEmi(LoanBase):
    """After a rate change the bank gives the EMI; the loan's end follows from it."""

    def setUp(self):
        super().setUp()
        self.loan_obj = self.loan('1000000', '8.45', 180, started=today())
        self.rt = RecurringTransaction.objects.create(
            user=self.user, transaction_type='LOAN', amount=D('9798.42'), currency='₹', account=self.cash, loan=self.loan_obj,
            frequency='MONTHLY', start_date=today() + timedelta(days=30), description='EMI')

    def post(self, **extra):
        data = {'interest_rate': '8.7', 'effective_date': today().isoformat(), 'keep': 'set'}
        data.update(extra)
        return self.client.post(reverse('loan-rate-update', kwargs={'pk': self.loan_obj.pk}), data)

    def test_the_given_emi_is_posted_and_the_end_follows_from_it(self):
        self.post(new_emi='10000')
        self.loan_obj.refresh_from_db()
        self.rt.refresh_from_db()
        self.assertEqual(self.rt.amount, D('10000.00'))
        self.assertLess(self.loan_obj.total_duration_months, 180)          # (a higher EMI than the old one ends it sooner)
        self.assertEqual(self.loan_obj.interest_rates.get(interest_rate=D('8.70')).new_emi, D('10000.00'))

    def test_a_smaller_emi_runs_the_loan_longer(self):
        self.post(new_emi='9500')
        self.loan_obj.refresh_from_db()
        self.assertGreater(self.loan_obj.total_duration_months, 180)

    def test_the_emi_is_needed_and_must_cover_the_interest(self):
        self.post()
        self.assertEqual(self.loan_obj.interest_rates.count(), 1)           # (nothing recorded without the EMI)
        self.post(new_emi='1000')
        self.loan_obj.refresh_from_db()
        self.assertEqual(self.loan_obj.total_duration_months, 180)           # (too small: the end is left alone)
        self.rt.refresh_from_db()
        self.assertEqual(self.rt.amount, D('9798.42'))

    def test_the_preview_shows_the_chosen_emi(self):
        d = self.client.get(reverse('loan-rate-preview', kwargs={'pk': self.loan_obj.pk}),
                            {'rate': '8.7', 'date': today().isoformat(), 'emi': '9798.42'}).json()
        self.assertEqual(d['set']['emi'], d['emi']['emi'])
        self.assertEqual(d['set']['months'], d['emi']['months'])
        self.assertNotIn('set', self.client.get(reverse('loan-rate-preview', kwargs={'pk': self.loan_obj.pk}),
                                                {'rate': '8.7', 'date': today().isoformat()}).json())

    def test_a_rate_dated_ahead_applies_the_given_emi_when_it_starts(self):
        later = today() + relativedelta(months=1)
        self.post(new_emi='12000', effective_date=later.isoformat())
        self.rt.refresh_from_db()
        self.assertEqual(self.rt.amount, D('9798.42'))
        LoanService.apply_pending_rate_changes(self.loan_obj, later)
        self.rt.refresh_from_db()
        self.loan_obj.refresh_from_db()
        self.assertEqual(self.rt.amount, D('12000.00'))
        self.assertLess(self.loan_obj.total_duration_months, 180)


class TestTenureBasisOfStagedLoans(LoanBase):
    def test_counting_from_the_first_emi_or_from_the_loan_start(self):
        start, emi_start = date(2026, 11, 5), date(2029, 1, 9)
        self.assertEqual(LoanService.staged_emi_months(start, 180, emi_start), 180)
        self.assertEqual(LoanService.staged_emi_months(start, 180, emi_start, 'EMI'), 180)
        self.assertEqual(LoanService.staged_emi_months(start, 180, emi_start, 'START'), 154)

    def test_the_loan_uses_its_own_basis(self):
        loan = self.loan('6379974', '8.45', 180, started=date(2026, 11, 5), pre_emi_enabled=True,
                         emi_start_date=date(2029, 1, 9), pre_emi_day=5, tenure_from='START')
        self.assertEqual(LoanService.emi_basis(loan, date(2026, 12, 9))['months'], 154)
        loan.tenure_from = 'EMI'
        self.assertEqual(LoanService.emi_basis(loan, date(2026, 12, 9))['months'], 180)

    def test_loans_already_paid_out_in_stages_keep_the_old_counting_after_the_migration(self):
        from importlib import import_module

        from django.apps import apps
        staged = self.loan('100000', '10', 60, name='S', pre_emi_enabled=True, emi_start_date=today() + timedelta(days=60), pre_emi_day=5)
        plain = self.loan('100000', '10', 60, name='P')
        Loan.objects.update(tenure_from='EMI')
        import_module('expenses.migrations.0152_loan_tenure_from_rate_new_emi').keep_existing_staged_loans_as_they_were(apps, None)
        staged.refresh_from_db()
        plain.refresh_from_db()
        self.assertEqual((staged.tenure_from, plain.tenure_from), ('START', 'EMI'))


class TestPrepaymentChangesTheLoan(LoanBase):
    """A lump sum on a loan either shortens it (the EMI stays) or lowers the EMI (the end stays)."""

    def setUp(self):
        super().setUp()
        self.loan_obj = self.loan('1000000', '9', 120, started=today() - relativedelta(months=3))
        self.emi = D(str(LoanService.calculate_emi(D('1000000'), D('9'), 120))).quantize(D('0.01'))
        self.rt = RecurringTransaction.objects.create(
            user=self.user, transaction_type='LOAN', amount=self.emi, currency='₹', account=self.cash, loan=self.loan_obj,
            frequency='MONTHLY', start_date=today() + timedelta(days=10), description='EMI')

    def record(self, effect, amount='300000', loan='default', subtype='loan_prepayment'):
        return self.client.post(reverse('capital-event-create'), {
            'date': today().isoformat(), 'amount': amount, 'currency': '₹', 'account': self.cash.pk, 'subtype': subtype,
            'linked_loan': (self.loan_obj.pk if loan == 'default' else loan), 'prepay_effect': effect, 'note': '',
            'exclude_from_averages': 'on', 'exclude_from_budget': 'on', 'include_in_net_worth': 'on'})

    def months(self):
        return LoanService.emi_basis(Loan.objects.get(pk=self.loan_obj.pk))['months']

    def test_shorten_keeps_the_emi_and_brings_the_end_forward(self):
        before = self.months()
        self.record('term')
        self.rt.refresh_from_db()
        self.assertEqual(self.rt.amount, self.emi)
        after = self.months()
        self.assertLess(after, before - 12)
        ev = CapitalEvent.objects.get()
        self.assertEqual(ev.prepay_months_cut, before - after)
        # the loan still clears, at the EMI being posted, in the months now left
        n = LoanService.months_to_repay(LoanService.emi_basis(Loan.objects.get(pk=self.loan_obj.pk))['principal'], D('9'), self.emi)
        self.assertEqual(n, after)

    def test_lower_emi_keeps_the_end_and_brings_the_emi_down(self):
        before = self.months()
        self.record('emi')
        self.rt.refresh_from_db()
        self.assertLess(self.rt.amount, self.emi)
        self.assertEqual(self.months(), before)
        basis = LoanService.emi_basis(Loan.objects.get(pk=self.loan_obj.pk))
        self.assertEqual(self.rt.amount, D(str(LoanService.calculate_emi(basis['principal'], D('9'), basis['months']))).quantize(D('0.01')))
        ev = CapitalEvent.objects.get()
        self.assertEqual((ev.prepay_emi_before, ev.prepay_emi_after), (self.emi, self.rt.amount))

    def test_deleting_the_prepayment_puts_the_loan_back(self):
        before = self.months()
        self.record('term')
        ev = CapitalEvent.objects.get()
        self.client.post(reverse('capital-event-delete', kwargs={'pk': ev.pk}))
        self.assertEqual(self.months(), before)
        self.record('emi')
        ev = CapitalEvent.objects.get()
        self.client.post(reverse('capital-event-delete', kwargs={'pk': ev.pk}))
        self.rt.refresh_from_db()
        self.assertEqual(self.rt.amount, self.emi)

    def test_a_later_change_of_the_emi_is_not_undone_by_deleting(self):
        self.record('emi')
        self.rt.refresh_from_db()
        self.rt.amount = D('1234.00')
        self.rt.save()
        ev = CapitalEvent.objects.get()
        self.client.post(reverse('capital-event-delete', kwargs={'pk': ev.pk}))
        self.rt.refresh_from_db()
        self.assertEqual(self.rt.amount, D('1234.00'))

    def test_editing_the_choice_swaps_the_effect(self):
        before = self.months()
        self.record('term')
        ev = CapitalEvent.objects.get()
        self.client.post(reverse('capital-event-edit', kwargs={'pk': ev.pk}), {
            'date': today().isoformat(), 'amount': '300000', 'currency': '₹', 'account': self.cash.pk, 'subtype': 'loan_prepayment',
            'linked_loan': self.loan_obj.pk, 'prepay_effect': 'emi', 'note': '',
            'exclude_from_averages': 'on', 'exclude_from_budget': 'on', 'include_in_net_worth': 'on'})
        self.assertEqual(self.months(), before)               # (the months it had taken off are back)
        self.rt.refresh_from_db()
        self.assertLess(self.rt.amount, self.emi)

    def test_it_means_nothing_without_a_loan_or_for_another_kind_of_purchase(self):
        self.record('term', loan='')
        self.record('term', subtype='loan_down_payment')
        self.assertEqual(set(CapitalEvent.objects.values_list('prepay_effect', flat=True)), {''})
        self.assertEqual(self.months(), LoanService.emi_basis(Loan.objects.get(pk=self.loan_obj.pk))['months'])

    def test_a_loan_that_does_not_amortise_is_left_alone(self):
        Loan.objects.filter(pk=self.loan_obj.pk).update(repayment_type='INTEREST_ONLY')
        self.record('term')
        self.assertEqual(Loan.objects.get(pk=self.loan_obj.pk).duration_months, 120)

    def test_without_an_emi_schedule_the_figure_is_worked_out(self):
        self.rt.delete()
        before = self.months()
        self.record('term')
        self.assertLess(self.months(), before - 12)

    def test_the_form_starts_on_shorten_and_the_loan_page_links_to_it(self):
        page = self.client.get(reverse('capital-event-create'), {'subtype': 'loan_prepayment', 'loan': str(self.loan_obj.uuid)})
        form = page.context['form']
        self.assertEqual(form['prepay_effect'].value(), 'term')
        self.assertEqual(form['linked_loan'].value(), self.loan_obj.pk)
        detail = self.client.get(reverse('loan-detail', kwargs={'pk': self.loan_obj.uuid}))
        self.assertContains(detail, 'data-loan-prepay')
        self.assertContains(detail, 'subtype=loan_prepayment&loan=%s' % self.loan_obj.uuid)


class TestEditPagePointsToTheLoanPage(LoanBase):
    def test_the_edit_page_lists_the_changes_made_from_the_loan_page(self):
        loan = self.loan('100000', '10', 12)
        page = self.client.get(reverse('loan-edit', kwargs={'pk': loan.uuid}))
        for key in ('rate', 'pre-emi', 'topup', 'prepay', 'repayment'):
            self.assertContains(page, f'data-other-change="{key}"')
        self.assertContains(page, '?open=rateModal')
        self.assertContains(page, 'Set up pre-EMI interest')

    def test_a_staged_loan_offers_to_change_its_pre_emi_settings(self):
        loan = self.loan('100000', '10', 12, pre_emi_enabled=True, emi_start_date=today() + timedelta(days=60), pre_emi_day=5)
        self.assertContains(self.client.get(reverse('loan-edit', kwargs={'pk': loan.uuid})), 'Change pre-EMI settings')

    def test_a_loan_that_does_not_amortise_has_no_prepay_link(self):
        loan = self.loan('100000', '10', 12, repayment_type='INTEREST_ONLY')
        self.assertNotContains(self.client.get(reverse('loan-edit', kwargs={'pk': loan.uuid})), 'data-other-change="prepay"')

    def test_the_add_page_does_not_show_it(self):
        self.assertNotContains(self.client.get(reverse('loan-create'), {'quick': 1}), 'id="other-changes"')

    def test_a_locked_rate_points_at_update_interest_rate(self):
        loan = self.loan('100000', '10', 12)
        LoanInterestRate.objects.create(loan=loan, interest_rate=D('11'), effective_date=today())
        self.assertContains(self.client.get(reverse('loan-edit', kwargs={'pk': loan.uuid})), '?open=rateModal">')

    def test_the_loan_page_knows_which_windows_it_may_open(self):
        loan = self.loan('100000', '10', 12)
        page = self.client.get(reverse('loan-detail', kwargs={'pk': loan.uuid}))
        for modal in ('rateModal', 'preEmiSetupModal', 'topupModal', 'repaymentModal'):
            self.assertContains(page, f'id="{modal}"')


    def test_it_also_points_at_what_was_made_with_the_loan(self):
        loan = self.loan('100000', '10', 12)
        url = reverse('loan-edit', kwargs={'pk': loan.uuid})
        page = self.client.get(url)
        self.assertContains(page, 'data-other-change="received"')
        self.assertContains(page, '?open=disbursementModal')
        self.assertNotContains(page, 'data-other-change="schedule"')       # (no EMI schedule, no loan account: nothing to link to)
        self.assertNotContains(page, 'data-other-change="account"')
        rt = RecurringTransaction.objects.create(
            user=self.user, transaction_type='LOAN', amount=D('9000'), currency='₹', account=self.cash, loan=loan,
            frequency='MONTHLY', start_date=today() + timedelta(days=5), description='EMI')
        owed = Account.objects.create(user=self.user, name='Home Loan', account_type='LOAN', balance=D('0'), currency='₹', linked_loan=loan)
        page = self.client.get(url)
        self.assertContains(page, reverse('recurring-edit', kwargs={'pk': rt.uuid}))
        self.assertContains(page, reverse('account-detail', kwargs={'pk': owed.uuid}))

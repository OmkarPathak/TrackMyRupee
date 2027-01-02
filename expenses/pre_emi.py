"""Pre-EMI interest: what a loan paid out in stages costs until its full EMI starts.

The lender charges interest only, every day, on the money paid out so far (the loan's disbursements) at the loan's
rate. The bank bills it once a month, on the loan's interest day, and the last time on the day the full EMI starts.
Each bill is one *period*. A period's interest is estimated here from the days each amount was out, posted by itself
as an interest-only repayment (no principal) once the period has ended, and can be corrected to the bank's figure.
"""
import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone

from .models import Loan, LoanRepayment
from .services import LoanService

CENT = Decimal('0.01')
MAX_PERIODS = 240           # (a guard: a pre-EMI period never runs for twenty years)


@dataclass
class Period:
    start: date             # the first day of interest
    end: date               # the day it is billed: interest runs up to, not including, this day
    amount: Decimal         # estimated from the payouts; the posted figure once the period is posted
    repayment: object = None
    due: bool = False       # the bill day has come

    @property
    def posted(self):
        return self.repayment is not None


def _on_day(year, month, day):
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _next_bill_day(after: date, day: int) -> date:
    """The first date with day-of-month ``day`` (or the month's last day, when it has fewer) that is after ``after``."""
    candidate = _on_day(after.year, after.month, day)
    if candidate > after:
        return candidate
    year, month = (after.year + 1, 1) if after.month == 12 else (after.year, after.month + 1)
    return _on_day(year, month, day)


class PreEmiService:
    @staticmethod
    def is_on(loan) -> bool:
        return bool(getattr(loan, 'pre_emi_enabled', False) and loan.emi_start_date and loan.pre_emi_day)

    @staticmethod
    def interest_for(loan, start: date, end: date, payouts=None, rates=None) -> Decimal:
        """Interest on the money paid out, for each day from ``start`` up to (not including) ``end``."""
        if end <= start:
            return Decimal('0.00')
        payouts = payouts if payouts is not None else sorted(
            ((d.date, Decimal(str(d.amount))) for d in loan.disbursements.filter(is_deleted=False)), key=lambda p: p[0])
        rates = rates if rates is not None else list(loan.interest_rates.all())
        total = Decimal('0')
        out = sum((amount for when, amount in payouts if when <= start), Decimal('0'))
        later = [(when, amount) for when, amount in payouts if when > start]
        day = start
        while day < end:
            while later and later[0][0] <= day:
                out += later.pop(0)[1]
            if out > 0:
                total += out * LoanService.rate_on(rates, day) / Decimal('100') / Decimal('365')
            day += timedelta(days=1)
        return total.quantize(CENT, rounding=ROUND_HALF_UP)

    @staticmethod
    def periods(loan, today: date | None = None) -> list:
        """Every billing period of the pre-EMI stretch, from the first payout to the day the full EMI starts."""
        if not PreEmiService.is_on(loan):
            return []
        today = today or timezone.localdate()
        payouts = sorted(((d.date, Decimal(str(d.amount))) for d in loan.disbursements.filter(is_deleted=False)), key=lambda p: p[0])
        if not payouts:
            return []
        rates = list(loan.interest_rates.all())
        posted = {r.pre_emi_period_end: r for r in LoanRepayment.active.filter(loan=loan, pre_emi_period_end__isnull=False)}
        found, start = [], payouts[0][0]
        while start < loan.emi_start_date and len(found) < MAX_PERIODS:
            end = min(_next_bill_day(start, loan.pre_emi_day), loan.emi_start_date)
            repayment = posted.get(end)
            amount = Decimal(str(repayment.amount)) if repayment else PreEmiService.interest_for(loan, start, end, payouts, rates)
            found.append(Period(start=start, end=end, amount=amount, repayment=repayment, due=end <= today))
            start = end
        return found

    @staticmethod
    def summary(loan, today: date | None = None) -> dict | None:
        """What the loan page shows: the paid out share, the periods, what has been paid and what is due next."""
        if not PreEmiService.is_on(loan):
            return None
        today = today or timezone.localdate()
        periods = PreEmiService.periods(loan, today)
        paid_out = sum((Decimal(str(d.amount)) for d in loan.disbursements.filter(is_deleted=False)), Decimal('0'))
        sanctioned = Decimal(str(loan.total_principal))
        waiting = [p for p in periods if not p.posted]
        next_due = waiting[0] if waiting else None
        return {
            'periods': periods,
            'posted': [p for p in periods if p.posted],
            'paid_total': sum((p.amount for p in periods if p.posted), Decimal('0.00')),
            'next': next_due,
            'paid_out': paid_out,
            'sanctioned': sanctioned,
            'paid_out_percent': int(min(Decimal('100'), paid_out * 100 / sanctioned)) if sanctioned else 0,
            'finished': loan.emi_start_date <= today and not waiting,
        }

    @staticmethod
    def _post(loan, period: Period):
        return LoanRepayment.objects.create(
            loan=loan, from_account=loan.pre_emi_account, amount=period.amount, principal_portion=Decimal('0.00'),
            interest_portion=period.amount, date=period.end, pre_emi_period_end=period.end)

    @staticmethod
    def post_due(loan, today: date | None = None) -> int:
        """Post, as interest-only repayments, every period whose bill day has come and that has not been posted.

        A period posted once is never posted again, even if its entry is later deleted: that is how a month is left out."""
        if not PreEmiService.is_on(loan) or loan.pre_emi_account_id is None:
            return 0
        today = today or timezone.localdate()
        made = 0
        with transaction.atomic():
            fresh = Loan.objects.select_for_update().get(pk=loan.pk)
            through = fresh.pre_emi_posted_through
            for period in PreEmiService.periods(fresh, today):
                if period.posted or not period.due or (through and period.end <= through):
                    continue
                if not fresh.pre_emi_account.is_active:
                    break           # (closed: the months wait until another account is chosen)
                if fresh.user.profile.is_loan_locked(fresh) or fresh.user.profile.is_account_locked(fresh.pre_emi_account):
                    break           # (the plan has locked the loan or the paying account: the months wait for it, and none is counted as done)
                if period.amount > 0:
                    PreEmiService._post(fresh, period)
                    made += 1
                through = period.end
            if through != fresh.pre_emi_posted_through:
                Loan.objects.filter(pk=loan.pk).update(pre_emi_posted_through=through)
                loan.pre_emi_posted_through = through
        return made

    @staticmethod
    def post_due_for_user(user, today: date | None = None) -> int:
        loans = Loan.objects.filter(user=user, is_active=True, pre_emi_enabled=True, pre_emi_account__isnull=False)
        return sum(PreEmiService.post_due(loan, today) for loan in loans)

    @staticmethod
    def record(loan, period_end: date, amount: Decimal, account, paid_on: date | None = None):
        """Record (or correct) one period's interest at the bank's figure. A figure already posted for the period is
        taken out first, so the account and the loan end up as if the new figure had been the one posted."""
        amount = Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)
        with transaction.atomic():
            for old in LoanRepayment.active.select_for_update().filter(loan=loan, pre_emi_period_end=period_end):
                old.delete()
            repayment = LoanRepayment.objects.create(
                loan=loan, from_account=account, amount=amount, principal_portion=Decimal('0.00'), interest_portion=amount,
                date=paid_on or period_end, pre_emi_period_end=period_end)
        return repayment

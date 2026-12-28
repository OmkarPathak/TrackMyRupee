import calendar
import logging
import sys
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import F, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from .capital_kinds import LOAN_PAYDOWN_SUBTYPES
from .models import (
    CapitalEvent,
    Expense,
    Income,
    Loan,
    LoanInterestRate,
    LoanRepayment,
    annotate_loan_principal_totals,
)
from .refunds import net_sum
from .savings import (
    calculate_savings,
    counted_capital_refund_total,
    counted_capital_total,
    income_totals,
    loan_capital_extra_total,
    loan_interest_total,
    monthly_savings,
    user_counts_loan_payments,
)
from .utils import get_exchange_rate, get_safe_date

logger = logging.getLogger(__name__)


def _month_start_offset(today, months):
    """Return the first day of the month that is `months` calendar months before today.
    Uses proper calendar arithmetic instead of approximating months as 30 days."""
    year = today.year
    month = today.month - months
    while month <= 0:
        month += 12
        year -= 1
    return today.replace(year=year, month=month, day=1)


class FinancialService:
    @staticmethod
    def get_monthly_history(user, months=6):
        """
        Returns a list of monthly income and expense totals for the last N months.
        Results are cached per-user for 5 minutes to avoid re-running 3 DB queries
        on every dashboard load.
        """
        is_testing = getattr(settings, 'TESTING', False) or 'test' in sys.argv
        counted = user_counts_loan_payments(user)
        cache_key = f'monthly_history_{user.id}_{months}_{int(counted)}' if not is_testing else None
        if cache_key:
            cached = cache.get(cache_key)
            if cached is not None:
                return cached

        today = timezone.now().date()
        history = []

        start_date = _month_start_offset(today, months - 1)

        # Same definition as the dashboard's savings: repaying loan principal is not spending (only
        # the interest is) unless the person counts all loan payments as spending, and capital events count only when
        # they are not kept out of averages. 'net_saved' is the figure by the plain rule, which is what raises net worth.
        by_month = monthly_savings(user, start_date, today, count_loan_payments=counted)

        curr = start_date
        for _ in range(months):
            result = by_month.get((curr.year, curr.month))
            history.append({
                'month': curr,
                'income': float(result.income) if result else 0.0,
                'expense': float(result.spending) if result else 0.0,
                'savings': float(result.savings) if result else 0.0,
                'net_saved': float(result.net_saved) if result else 0.0,
            })
            # Move to next month
            if curr.month == 12:
                curr = curr.replace(year=curr.year + 1, month=1)
            else:
                curr = curr.replace(month=curr.month + 1)

        if cache_key:
            cache.set(cache_key, history, 300)  # 5-minute TTL
        return history

    @staticmethod
    def get_categorical_spending(user, year, month):
        """
        Returns spending breakdown by category for a specific month.
        """
        return Expense.objects.filter(
            user=user, date__year=year, date__month=month
        ).values('category').annotate(
            total=net_sum()
        ).order_by('-total')

    @staticmethod
    def get_spending_streak(user, daily_budget_allowed, days=3):
        """
        Returns the number of consecutive days (up to `days`) the user has overspent.
        """
        if daily_budget_allowed <= 0:
            return 0
            
        today = timezone.now().date()
        start_date = today - timedelta(days=days - 1)
        
        daily_spend = Expense.objects.filter(
            user=user, date__gte=start_date, date__lte=today
        ).values('date').annotate(total=net_sum())
        
        spend_map = {item['date']: item['total'] for item in daily_spend}
        
        streak = 0
        for i in range(days):
            d = today - timedelta(days=i)
            if float(spend_map.get(d, 0)) > float(daily_budget_allowed):
                streak += 1
            else:
                break
        return streak

    @staticmethod
    def get_historical_average(user, months=3):
        """
        Returns average monthly income and expense for the last N completed months.
        """
        today = timezone.now().date()
        # Start from the previous month
        start_date = _month_start_offset(today, months)
        end_date = today.replace(day=1) - timedelta(days=1)
        
        agg = Expense.objects.filter(
            user=user, date__gte=start_date, date__lte=end_date
        ).aggregate(
            total=net_sum()
        )

        loan_interest_agg = LoanRepayment.objects.filter(
            loan__user=user, date__gte=start_date, date__lte=end_date
        ).aggregate(
            total_interest=Sum(F('interest_portion') * F('exchange_rate'))
        )
        
        income_agg = {'total': income_totals(Income.objects.filter(
            user=user, date__gte=start_date, date__lte=end_date
        ))[0]}
        
        total_expense = float(agg['total'] or 0) + float(loan_interest_agg['total_interest'] or 0)

        return {
            'avg_income': float(income_agg['total'] or 0) / months,
            'avg_expense': total_expense / months
        }

    @staticmethod
    def get_consistency_metrics(user, months=10):
        """
        Returns the number of months with positive savings out of the last N months.
        """
        today = timezone.now().date()
        
        start_date = _month_start_offset(today, months)
        
        # This is a bit complex in one query if we want to join income and expense.
        # It's cleaner to get both lists and compare in Python.
        history = FinancialService.get_monthly_history(user, months + 1)
        # Exclude current month
        history = [m for m in history if m['month'] < today.replace(day=1)]
        
        positive_savings_count = sum(1 for m in history if m['savings'] > 0 and m['income'] > 0)
        return {
            'positive_savings_count': positive_savings_count,
            'total_months': len(history)
        }

    @staticmethod
    def get_cumulative_net_worth_history(user, current_net_worth, months=6):
        """
        Returns a list of cumulative net worth values for the last N months.
        Uses a 'burn-back' approach from the current net worth.
        """
        history = FinancialService.get_monthly_history(user, months)
        # Reverse to burn back from newest to oldest
        history.reverse()
        
        cumulative_history = []
        running_nw = float(current_net_worth)
        
        # history[0] is the current month
        for i, m in enumerate(history):
            cumulative_history.append(running_nw)
            # To get previous month's value, subtract what the month added to net worth (paying down debt is part of it)
            running_nw -= m['net_saved']
            
        # Reverse back so it's oldest to newest
        cumulative_history.reverse()
        return cumulative_history

    # A past month's snapshot stands for the month's end only if it was taken in the last days of that month
    SNAPSHOT_MONTH_END_SLACK_DAYS = 5

    @staticmethod
    def get_net_worth_trend(user, current_net_worth, months=6):
        """The net worth at the end of each of the last N months, oldest first, the last being today's figure.

        A month's value is the nightly snapshot taken at its end, which is the figure the person actually had then. Where
        there is none (a new user, or a month the nightly job missed) it is the value worked back from today's net
        worth, as get_cumulative_net_worth_history does, so the line is always complete."""
        worked_back = FinancialService.get_cumulative_net_worth_history(user, current_net_worth, months)
        if months < 2:
            return worked_back

        history = FinancialService.get_monthly_history(user, months)
        month_starts = [m['month'] for m in history]
        if len(month_starts) != len(worked_back):
            return worked_back
        at_month_end = FinancialService.month_end_net_worths(user, month_starts[:-1])   # the current month is today's figure
        trend = list(worked_back)
        for i, start in enumerate(month_starts[:-1]):
            if (start.year, start.month) in at_month_end:
                trend[i] = float(at_month_end[(start.year, start.month)])
        return trend

    @staticmethod
    def month_end_net_worths(user, month_starts):
        """{(year, month): net worth} for those past months that have a snapshot taken at their end (see
        SNAPSHOT_MONTH_END_SLACK_DAYS). One query. Months without one are left out."""
        from .models import NetWorthSnapshot

        month_starts = sorted(month_starts)
        if not month_starts:
            return {}
        last_start = month_starts[-1]
        after_last = (last_start.replace(day=28) + timedelta(days=4)).replace(day=1)
        last_of_month = {}
        rows = (NetWorthSnapshot.objects.filter(user=user, as_of_date__gte=month_starts[0], as_of_date__lt=after_last)
                .order_by('as_of_date').values_list('as_of_date', 'total_net_worth'))
        for day, value in rows:
            last_of_month[(day.year, day.month)] = (day, value)             # ascending: the month's last one wins
        slack = timedelta(days=FinancialService.SNAPSHOT_MONTH_END_SLACK_DAYS)
        found = {}
        for start in month_starts:
            hit = last_of_month.get((start.year, start.month))
            if not hit:
                continue
            day, value = hit
            month_end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            if month_end - day <= slack:
                found[(start.year, start.month)] = Decimal(str(value))
        return found

    @staticmethod
    def net_worth_month_ends(user, months):
        """The net worth at the end of each of the ``months - 1`` months before this one, oldest first: the nightly snapshot
        where there is a usable one, else worked out from the accounts as they stood that night (a new user, or a month the
        nightly job missed). Only those months cost a ledger read, and it is one read for all of them."""
        from .ledger_read_service import LedgerReadService

        this_month = timezone.localdate().replace(day=1)
        starts = [_month_start_offset(this_month, back) for back in range(months - 1, 0, -1)]
        found = FinancialService.month_end_net_worths(user, starts)
        ends = {start: _add_months(start, 1) - timedelta(days=1) for start in starts}
        missing = [ends[start] for start in starts if (start.year, start.month) not in found]
        read = LedgerReadService.get_net_worth_on_days(user, missing)
        return [found[(start.year, start.month)] if (start.year, start.month) in found else Decimal(str(read[ends[start]][0]))
                for start in starts]

    @staticmethod
    def net_worth_at_last_month_end(user, today=None):
        """The snapshot of last month's end, or None when there is no usable one."""
        today = today or timezone.localdate()
        previous = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        return FinancialService.month_end_net_worths(user, [previous]).get((previous.year, previous.month))


def _dues_by(first, day):
    """How many monthly dates, the first of them ``first``, have come by ``day``."""
    if day < first:
        return 0
    months = _months_between(first, day)
    return months + (1 if day >= _add_months(first, months) else 0)


def _add_months(d, months):
    year = d.year + (d.month - 1 + months) // 12
    month = (d.month - 1 + months) % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _months_between(earlier, later):
    return (later.year - earlier.year) * 12 + later.month - earlier.month


class LoanService:
    @staticmethod
    def calculate_emi(principal, annual_rate, months):
        """
        Standard EMI formula: E = P * r * (1 + r)^n / ((1 + r)^n - 1)
        r = monthly interest rate (annual_rate / 12 / 100)
        """
        principal_dec = Decimal(str(principal or 0))
        annual_rate_dec = Decimal(str(annual_rate or 0))

        if principal_dec <= 0 or months <= 0:
            return 0.0
        if annual_rate_dec == 0:
            return float((principal_dec / Decimal(months)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

        monthly_rate = annual_rate_dec / Decimal('12') / Decimal('100')
        n = int(months)
        one_plus_r_pow_n = (Decimal('1') + monthly_rate) ** n
        emi = principal_dec * monthly_rate * one_plus_r_pow_n / (one_plus_r_pow_n - Decimal('1'))
        return float(emi.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

    @staticmethod
    def calculate_repayment(principal, annual_rate, months, repayment_type='EMI'):
        """
        Calculate repayment amount based on loan repayment type:
        - EMI: reducing balance amortizing EMI
        - INTEREST_ONLY / BULLET: monthly interest servicing
        """
        if repayment_type == 'EMI':
            return LoanService.calculate_emi(principal, annual_rate, months)
        elif repayment_type in ('INTEREST_ONLY', 'BULLET'):
            principal_dec = Decimal(str(principal or 0))
            annual_rate_dec = Decimal(str(annual_rate or 0))
            if principal_dec <= 0:
                return 0.0
            monthly_rate = annual_rate_dec / Decimal('12') / Decimal('100')
            interest = principal_dec * monthly_rate
            return float(interest.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
        return LoanService.calculate_emi(principal, annual_rate, months)

    MONTHS_PER_PERIOD = {'MONTHLY': 1, 'BIMONTHLY': 2, 'QUARTERLY': 3, 'SEMIANNUALLY': 6, 'YEARLY': 12}

    @staticmethod
    def period_interest(balance, annual_rate, frequency='MONTHLY'):
        """Interest for one repayment period on a reducing balance (Decimal, 2 places).

        Month-based periods use the same monthly rate as the EMI formula and the amortization
        schedule (annual / 12 per month), so what gets posted matches what the schedule shows.
        Day-based periods (daily, weekly, bi-weekly) use the actual number of days over 365.
        """
        balance = Decimal(str(balance or 0))
        annual_rate = Decimal(str(annual_rate or 0))
        months = LoanService.MONTHS_PER_PERIOD.get(frequency)
        if months is not None:
            interest = balance * annual_rate / Decimal('100') * Decimal(months) / Decimal('12')
        else:
            days = Decimal(str({'DAILY': 1, 'WEEKLY': 7, 'BIWEEKLY': 14}.get(frequency, 30)))
            interest = balance * annual_rate * days / Decimal('36500')
        return interest.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    @staticmethod
    def rate_on(rates, on_date):
        """Annual rate (Decimal) in force on ``on_date``.

        ``rates`` is any iterable of (effective_date, rate) pairs or LoanInterestRate rows: the
        latest rate that has already taken effect wins; a rate that starts in the future is not
        used yet. If every rate is in the future the earliest one applies (a loan always has one).
        """
        pairs = sorted(
            ((r.effective_date, r.interest_rate) if hasattr(r, 'effective_date') else tuple(r) for r in rates),
            key=lambda pair: pair[0],
        )
        if not pairs:
            return Decimal('0.00')
        chosen = pairs[0][1]
        for effective, rate in pairs:
            if effective <= on_date:
                chosen = rate
        return Decimal(str(chosen))

    @staticmethod
    def current_rate(loan, on_date=None):
        on_date = on_date or timezone.localdate()
        return LoanService.rate_on(loan.interest_rates.all(), on_date)

    @staticmethod
    def base_rate(user, currency):
        """Multiplier that turns an amount in ``currency`` into the user's base currency."""
        base = user.profile.currency
        if currency == base:
            return Decimal('1')
        try:
            return Decimal(str(get_exchange_rate(currency, base)))
        except Exception:
            logger.warning("Could not convert %s to %s for user %s; leaving the amount as is.", currency, base, user.id)
            return Decimal('1')

    @staticmethod
    def get_total_liabilities(user):
        """
        Returns the sum of remaining principal for all active loans, in the user's base currency.
        Mirrors get_loan_summary's formula: subtracts both EMI-based principal
        repayments AND any lump-sum capital-event prepayments (down payments,
        prepayments) so that net worth / total debt display is always consistent.
        """
        active_loans = annotate_loan_principal_totals(Loan.objects.filter(user=user, is_active=True))
        rates = {}
        total = Decimal('0')
        for loan in active_loans:
            if loan.currency not in rates:
                rates[loan.currency] = LoanService.base_rate(user, loan.currency)
            total += loan.remaining_principal * rates[loan.currency]
        return float(total)

    @staticmethod
    def sync_loan_active_status(loan):
        """
        Auto-deactivates loan when remaining principal reaches 0 or less.
        Re-activates if remaining principal > 0.
        Returns the updated is_active boolean.
        """
        if hasattr(loan, 'paid_principal'):
            delattr(loan, 'paid_principal')
        if hasattr(loan, 'capital_prepaid'):
            delattr(loan, 'capital_prepaid')
        for cached in ('topped_up_principal', 'topped_up_months'):
            if hasattr(loan, cached):
                delattr(loan, cached)
        if hasattr(loan, '_cached_summary'):
            delattr(loan, '_cached_summary')

        if hasattr(loan, 'staged_paid_out'):
            delattr(loan, 'staged_paid_out')
        # (a loan paid out in stages with nothing owed yet, or cleared before the next payout, is not finished)
        should_be_active = loan.remaining_principal > Decimal('0.00') or loan.undisbursed > Decimal('0.00')
        if loan.is_active != should_be_active:
            loan.is_active = should_be_active
            loan.save(update_fields=['is_active', 'updated_at'])
            if not should_be_active:
                # Nothing left to pay: its EMI schedule stops now, not at its next due date
                from .models import RecurringTransaction
                RecurringTransaction.objects.filter(loan=loan, transaction_type='LOAN', is_active=True).update(is_active=False)
        return loan.is_active

    @staticmethod
    def months_to_repay(principal, annual_rate, emi):
        """Months an EMI of ``emi`` takes to clear ``principal`` at ``annual_rate`` (rounded up). None when the EMI
        does not even cover the interest, so the loan would never clear."""
        principal = Decimal(str(principal or 0))
        emi = Decimal(str(emi or 0))
        if principal <= 0:
            return 0
        r = Decimal(str(annual_rate or 0)) / Decimal('12') / Decimal('100')
        if r == 0:
            return int((principal / emi).to_integral_value(rounding=ROUND_CEILING)) if emi > 0 else None
        if emi <= principal * r:
            return None
        import math
        n = -math.log(1 - float(principal * r / emi)) / math.log(1 + float(r))
        return max(1, math.ceil(round(n, 6)))

    @staticmethod
    def rate_change_plan(loan, new_rate, effective, keep, emi_now=None, new_emi=None):
        """What a change of rate from ``effective`` does to the loan, in the way the person chose:
        ``keep`` 'emi' leaves the EMI as it is and moves the end of the loan (a bank's usual way), 'term' leaves the
        end where it is and moves the EMI, 'set' uses the EMI the person gives (``new_emi``) and moves the end to fit it.
        Worked out on the balance at that date. None for a loan that does not
        amortise, has nothing owing, or whose EMI would no longer cover the interest.

        Returns dict(keep, emi, months_left, new_months_left, balance, delta_months, new_emi)."""
        if getattr(loan, 'repayment_type', 'EMI') != 'EMI':
            return None
        today = timezone.localdate()
        ref = max(effective, today)
        schedule = LoanService.generate_amortization_schedule(loan)       # (at the rate in force now)
        if not schedule:
            return None
        before = [row for row in schedule if row['date'] < ref]
        balance = Decimal(str(before[-1]['balance'])) if before else LoanService.emi_basis(loan, today)['principal']
        months_left = len(schedule) - len(before)
        if balance <= 0 or months_left <= 0:
            return None
        emi = Decimal(str(emi_now)) if emi_now else Decimal(str(schedule[0]['emi']))
        new_rate = Decimal(str(new_rate))
        plan = {'keep': keep, 'emi': emi, 'months_left': months_left, 'balance': balance}
        if keep in ('emi', 'set'):
            if keep == 'set':
                if not new_emi:
                    return None
                emi = Decimal(str(new_emi))
            n = LoanService.months_to_repay(balance, new_rate, emi)
            if n is None:
                return None
            plan.update(new_months_left=n, delta_months=n - months_left, new_emi=emi)
        else:
            new_emi = Decimal(str(LoanService.calculate_emi(balance, new_rate, months_left)))
            plan.update(new_months_left=months_left, delta_months=0, new_emi=new_emi)
        return plan

    @staticmethod
    def apply_pending_rate_changes(loan, today=None) -> int:
        """Carry out the rate changes that were dated in the future and whose date has now come: move the end of the loan
        (the EMI stays) or the EMI (the end stays), as the person chose, worked out on what is owed on that day.
        Each change is applied once. Returns how many were applied."""
        from .models import RecurringTransaction
        today = today or timezone.localdate()
        if not LoanInterestRate.objects.filter(loan=loan, applied=False, effective_date__lte=today).exists():
            return 0
        done = 0
        with transaction.atomic():
            fresh = Loan.objects.select_for_update().get(pk=loan.pk)
            pending = list(LoanInterestRate.objects.select_for_update()
                           .filter(loan=fresh, applied=False, effective_date__lte=today).order_by('effective_date', 'id'))
            for rate in pending:
                if fresh.repayment_type == 'EMI':
                    basis = LoanService.emi_basis(fresh, today)
                    balance, months = basis['principal'], max(1, basis['months'])
                    schedule = (RecurringTransaction.objects.filter(loan=fresh, transaction_type='LOAN', is_active=True,
                                                                    frequency='MONTHLY').order_by('-id').first())
                    if balance > 0 and rate.keep in ('emi', 'set'):
                        emi = (Decimal(str(rate.new_emi)) if rate.keep == 'set' and rate.new_emi
                               else Decimal(str(schedule.amount)) if schedule else LoanService.suggest_emi(fresh, today)['emi'])
                        if rate.keep == 'set' and rate.new_emi and schedule:
                            schedule.amount = emi
                            schedule.save(update_fields=['amount'])
                        n = LoanService.months_to_repay(balance, Decimal(str(rate.interest_rate)), emi)
                        if n is not None and n != months:
                            fresh.duration_months = max(1, int(fresh.duration_months) + (n - months))
                            fresh.save(update_fields=['duration_months', 'updated_at'])
                    elif balance > 0 and rate.keep == 'term' and schedule:
                        new_emi = Decimal(str(LoanService.calculate_emi(balance, Decimal(str(rate.interest_rate)), months)))
                        schedule.amount = new_emi.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                        schedule.save(update_fields=['amount'])
                rate.applied = True
                rate.save(update_fields=['applied'])
                done += 1
        if done and hasattr(loan, '_cached_summary'):
            del loan._cached_summary
        return done

    @staticmethod
    def staged_emi_months(start_date, tenure_months, emi_start_date, tenure_from='EMI'):
        """EMIs of a loan paid out in stages.

        ``tenure_from`` 'EMI' (how banks usually quote it): the tenure counts from the day the full EMI starts, so 180 months
        is 180 EMIs, the first on ``emi_start_date``; the interest-only months before it are not part of the tenure.
        'START': the term ends at start + tenure and every monthly due date from the full EMI start to then is an EMI (at
        least one): 180 months from 30 Sep 2026 with the first EMI on 1 Oct 2026 is 180 of them, the last on 1 Sep 2041."""
        if tenure_from != 'START':
            return max(1, int(tenure_months))
        end = _add_months(start_date, tenure_months)
        count = _months_between(emi_start_date, end)
        if count < 0:
            return 1
        if _add_months(emi_start_date, count) < end:
            count += 1
        return max(1, count)

    @staticmethod
    def _emi_schedule(loan):
        from .models import RecurringTransaction
        return (RecurringTransaction.objects.filter(loan=loan, transaction_type='LOAN', is_active=True, frequency='MONTHLY')
                .order_by('-id').first())

    @staticmethod
    def apply_prepayment_effect(event):
        """What a loan prepayment (already saved) does to the loan, as the person chose: ``event.prepay_effect`` 'term' keeps the
        EMI and moves the end of the loan sooner, 'emi' keeps the end and brings the EMI down (the EMI schedule is updated).
        The figures are kept on the event so ``revert_prepayment_effect`` can put them back. Returns the plan used (see
        ``rate_change_plan``), or None when nothing was to change (no choice, not an EMI loan, or nothing left owing)."""
        event.prepay_months_cut, event.prepay_emi_before, event.prepay_emi_after = 0, None, None
        if event.subtype != 'loan_prepayment' or not event.linked_loan_id or event.prepay_effect not in ('term', 'emi'):
            return None
        with transaction.atomic():
            loan = Loan.objects.select_for_update().get(pk=event.linked_loan_id)
            if loan.repayment_type != 'EMI':
                return None
            today = timezone.localdate()
            rate = LoanService.current_rate(loan, today)
            schedule = LoanService._emi_schedule(loan)
            basis = LoanService.emi_basis(loan, today)
            balance, months = basis['principal'], max(1, basis['months'])
            if balance <= 0:
                return None
            # The EMI before the lump sum came off: the one being posted, or what the balance then and the months left give
            emi_before = (Decimal(str(schedule.amount)) if schedule
                          else Decimal(str(LoanService.calculate_emi(balance + Decimal(str(event.amount)), rate, months))))
            emi_before = emi_before.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            plan = {'keep': event.prepay_effect, 'balance': balance, 'months_left': months, 'emi': emi_before, 'rate': rate}
            if event.prepay_effect == 'term':
                n = LoanService.months_to_repay(balance, rate, emi_before)
                if n is None:
                    return None
                plan.update(new_months_left=n, delta_months=n - months, new_emi=emi_before)
                cut = min(months - n, int(loan.duration_months) - 1)
                if cut > 0:
                    Loan.objects.filter(pk=loan.pk).update(duration_months=F('duration_months') - cut, updated_at=timezone.now())
                    event.prepay_months_cut = cut
            else:
                new_emi = Decimal(str(LoanService.calculate_emi(balance, rate, months))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                plan.update(new_months_left=months, delta_months=0, new_emi=new_emi)
                if schedule and new_emi != schedule.amount:
                    schedule.amount = new_emi
                    schedule.save(update_fields=['amount'])
                    event.prepay_emi_before, event.prepay_emi_after = emi_before, new_emi
            plan['emi_before'] = emi_before
            plan['cut'] = event.prepay_months_cut
            return plan

    @staticmethod
    def revert_prepayment_effect(event):
        """Put back what ``apply_prepayment_effect`` changed (the prepayment is being deleted or changed): the months it took
        off the loan, and the EMI it lowered when that is still the EMI being posted."""
        if event.prepay_months_cut and event.linked_loan_id:
            Loan.objects.filter(pk=event.linked_loan_id).update(duration_months=F('duration_months') + event.prepay_months_cut, updated_at=timezone.now())
        if event.prepay_emi_after is not None and event.prepay_emi_before is not None and event.linked_loan_id:
            schedule = LoanService._emi_schedule(Loan.objects.get(pk=event.linked_loan_id))
            if schedule and schedule.amount == event.prepay_emi_after:
                schedule.amount = event.prepay_emi_before
                schedule.save(update_fields=['amount'])
        event.prepay_months_cut, event.prepay_emi_before, event.prepay_emi_after = 0, None, None

    @staticmethod
    def emi_basis(loan, today=None):
        """What the EMI and the schedule are worked out on: the principal, the number of EMIs still to pay and the
        date of the first of them.

        A loan paid out all at once amortises from its first EMI (the date its schedule posts it, else a month after the
        loan starts). One paid out in stages (pre-EMI) amortises from the date
        the full EMI starts, over the months left of the term, on the money actually paid out: the part of the
        sanctioned amount not yet paid out is not owed yet, so no EMI is charged on it."""
        today = today or timezone.localdate()
        summary = LoanService.get_loan_summary(loan)
        # Worked out once for as long as the loan's summary, term and dates are the ones it was worked out on
        # (it is asked for many times in a page: the schedule, the savings, the forms)
        key = (id(summary), today, loan.duration_months, loan.start_date, getattr(loan, 'tenure_from', 'EMI'), getattr(loan, 'pre_emi_enabled', None),
               getattr(loan, 'emi_start_date', None), getattr(loan, 'topped_up_months', None))
        cached = getattr(loan, '_emi_basis_cache', None)
        if cached and cached[0] == key:
            return dict(cached[1])
        basis = LoanService._emi_basis(loan, today, summary)
        loan._emi_basis_cache = (key, basis, summary)      # (the summary is kept so its id cannot be reused)
        return dict(basis)

    @staticmethod
    def _first_emi(loan):
        """(the date of the loan's first EMI, the next EMI its schedule will post or None when no schedule is running).

        The schedule says when the EMI is due. One that starts within two months of the loan starts with the first EMI; one
        that starts later (tracking began part-way, or the schedule was made again) only tells the day of the month, and the
        first EMI is the first such day after the loan starts. Without a schedule it is a month after the loan starts."""
        from .models import RecurringTransaction
        if hasattr(loan, 'emi_schedules'):            # (loaded with the loans: see insights/context.py)
            schedule = loan.emi_schedules[0] if loan.emi_schedules else None
        else:
            schedule = RecurringTransaction.emi_schedules().filter(loan=loan).first()
        if schedule is None or schedule.start_date < loan.start_date:
            return _add_months(loan.start_date, 1), None
        first = schedule.first_due_date()
        months = _months_between(loan.start_date, first)
        if months >= 2:
            first = _add_months(first, -months)
            if first <= loan.start_date:
                first = _add_months(schedule.first_due_date(), 1 - months)
        next_emi = schedule._calculate_next_due_date() if schedule.is_active else None
        if next_emi and next_emi <= timezone.localdate() and loan.repayments.filter(date=next_emi).exists():
            # (made together with that day's payment: the schedule has not caught up with it yet)
            next_emi = schedule.get_next_date(next_emi, 'MONTHLY', schedule.start_date, schedule.is_last_day_of_month, schedule.is_last_working_day)
        return first, next_emi

    @staticmethod
    def _emi_basis(loan, today, summary):
        owed = Decimal(str(summary['remaining_principal']))
        from .pre_emi import PreEmiService
        if not PreEmiService.is_on(loan):
            # The EMIs behind us are the ones before the next the schedule will post: one that is due but not posted yet is
            # still to pay (the principal owed has not had it taken off), and one paid early is not
            first_emi, next_emi = LoanService._first_emi(loan)
            passed = _dues_by(first_emi, next_emi - timedelta(days=1) if next_emi else today)
            return {'principal': owed, 'months': loan.total_duration_months - passed,
                    'first_date': _add_months(first_emi, passed), 'staged': False, 'undisbursed': Decimal('0.00')}
        undisbursed = Decimal(str(summary.get('undisbursed') or 0))
        total = LoanService.staged_emi_months(loan.start_date, loan.total_duration_months, loan.emi_start_date, getattr(loan, 'tenure_from', 'EMI'))
        # EMIs already due: one on the full EMI date and on the same day of each month after it, up to today
        # (the principal owed already has the ones recorded taken off, so they are not left in the months ahead)
        passed = _dues_by(loan.emi_start_date, today)
        return {'principal': owed, 'months': total - passed,
                'first_date': _add_months(loan.emi_start_date, passed), 'staged': True, 'undisbursed': undisbursed}

    @staticmethod
    def months_left(loan, today=None):
        """Months of the term still ahead, at least one."""
        return max(1, LoanService.emi_basis(loan, today)['months'])

    @staticmethod
    def suggest_emi(loan, today=None):
        """What the EMI works out to now: for what is still owed, the rate in force and the months left of the term.
        None for a loan that does not amortise (interest only, bullet) or has nothing left to pay."""
        if getattr(loan, 'repayment_type', 'EMI') != 'EMI':
            return None
        today = today or timezone.localdate()
        basis = LoanService.emi_basis(loan, today)
        remaining = basis['principal']
        if remaining <= 0:
            return None
        months_left = max(1, basis['months'])
        rate = LoanService.current_rate(loan, today)
        emi = Decimal(str(LoanService.calculate_emi(remaining, rate, months_left))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return {'emi': emi, 'months': months_left, 'rate': rate, 'remaining': remaining}

    @staticmethod
    def get_loan_summary(loan):
        """
        Calculates total paid and remaining principal based on actual repayments
        and any capital event prepayments linked to the loan.
        """
        if hasattr(loan, '_cached_summary'):
            return loan._cached_summary

        repayments = loan.repayments.aggregate(
            total_principal=Sum('principal_portion'),
            total_interest=Sum('interest_portion'),
            total_amount=Sum('amount')
        )

        principal_paid = repayments['total_principal'] or Decimal('0.00')
        interest_paid = repayments['total_interest'] or Decimal('0.00')
        total_paid = repayments['total_amount'] or Decimal('0.00')

        # Factor in lump-sum payments recorded as CapitalEvents (prepayments; a down payment never reached the lender)
        capital_prepaid = (
            CapitalEvent.objects
            .filter(linked_loan=loan, subtype__in=LOAN_PAYDOWN_SUBTYPES)
            .aggregate(total=Sum('amount'))['total']
        ) or Decimal('0.00')

        topped_up = loan.topped_up       # everything top-ups added to the principal

        # Cache on loan object to avoid subqueries inside remaining_principal
        loan.paid_principal = principal_paid
        loan.capital_prepaid = capital_prepaid
        loan.topped_up_principal = topped_up
        loan.opening_paid_principal = getattr(loan, 'opening_paid_principal', Decimal('0.00'))

        rem = (
            Decimal(str(loan.initial_principal))
            + topped_up
            - Decimal(str(principal_paid))
            - Decimal(str(capital_prepaid))
            - Decimal(str(getattr(loan, 'opening_paid_principal', Decimal('0.00')) or 0))
        )
        undisbursed = loan.undisbursed          # (not paid out by the lender yet, so not owed)
        remaining_principal = max(rem - undisbursed, Decimal('0.00'))

        summary = {
            'principal_paid': float(principal_paid),
            'capital_prepaid': float(capital_prepaid),
            'opening_paid_principal': float(Decimal(str(getattr(loan, 'opening_paid_principal', 0) or 0))),
            'topped_up': float(topped_up),
            'interest_paid': float(interest_paid),
            'total_paid': float(total_paid),
            'remaining_principal': float(remaining_principal),
            'undisbursed': float(undisbursed),
        }
        loan._cached_summary = summary
        return summary

    @staticmethod
    def posted_emi(loan, formula_emi):
        """The EMI the loan's recurring schedule actually posts, when it is close to what the formula gives (a bank keeps the
        EMI when the rate changes and moves the end instead). Far from it (nobody updated it after a top-up), or when the
        caller has not said what posts (``loan._emi_override``, set by the loan page), the formula figure is used."""
        actual = getattr(loan, '_emi_override', None)
        if not actual or formula_emi <= 0:
            return formula_emi
        actual = Decimal(str(actual))
        ratio = actual / formula_emi
        return actual if Decimal('0.97') <= ratio <= Decimal('1.03') else formula_emi

    @staticmethod
    def generate_amortization_schedule(loan):
        """
        Generates the planned amortization schedule from today until the end of the loan,
        taking into account current remaining principal and latest interest rate.
        """
        today = timezone.localdate()
        # The rate in force today (a rate change that starts later is not used yet)
        annual_rate = LoanService.current_rate(loan, today)

        # The principal, the EMIs left and the date of the first one (a loan paid out in stages starts at its full EMI date)
        basis = LoanService.emi_basis(loan, today)
        remaining_principal = basis['principal']
        remaining_months = basis['months']

        if remaining_months <= 0 and remaining_principal > 0:
            # Past the term but still owing: show one final payment that clears the balance.
            remaining_months = 1

        if remaining_months <= 0 or remaining_principal <= 0:
            return []

        r = annual_rate / Decimal('12') / Decimal('100')
        interest_only = getattr(loan, 'repayment_type', 'EMI') in ('INTEREST_ONLY', 'BULLET')
        emi = Decimal(str(LoanService.calculate_emi(remaining_principal, annual_rate, remaining_months)))
        if not interest_only:
            posted = LoanService.posted_emi(loan, emi)
            if posted > remaining_principal * r:        # (an EMI that does not cover the first month's interest would grow the balance)
                emi = posted

        schedule = []
        current_date = basis['first_date']
        balance = remaining_principal

        for i in range(remaining_months):
            if balance <= 0:
                break

            interest_payment = Decimal(str(balance)) * r
            if interest_only:
                # Interest every month; the whole principal is settled with the last payment.
                principal_payment = balance if i == remaining_months - 1 else Decimal('0')
                emi = principal_payment + interest_payment
            else:
                principal_payment = emi - interest_payment
                # The last payment clears whatever is left (the EMI is rounded to paise, so a few
                # paise would otherwise linger as a phantom balance)
                if principal_payment > balance or i == remaining_months - 1:
                    principal_payment = balance
                    emi = principal_payment + interest_payment

            balance = Decimal(str(balance)) - principal_payment

            schedule.append({
                'month': current_date.strftime('%b %Y'),
                'date': current_date,
                'emi': float(emi.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),
                'principal': float(principal_payment.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),
                'interest': float(interest_payment.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),
                'balance': float(abs(balance).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
            })

            current_date = _add_months(basis['first_date'], i + 1)       # (from the first date each time, so a short month does not move the day)

        return schedule

    @staticmethod
    def calculate_extra_emi_savings(loan):
        """
        Calculates interest saved and months reduced by paying one extra EMI per year
        applied entirely toward principal reduction.
        """
        today = timezone.localdate()
        basis = LoanService.emi_basis(loan, today)
        remaining_principal = basis['principal']

        if remaining_principal <= 0:
            return None
        if getattr(loan, 'repayment_type', 'EMI') != 'EMI':
            return None   # "one extra EMI a year" only makes sense for an amortising loan

        annual_rate = LoanService.current_rate(loan, today)
        remaining_months = basis['months']

        if remaining_months <= 0:
            return None

        r = annual_rate / Decimal('12') / Decimal('100')
        emi = Decimal(str(LoanService.calculate_emi(remaining_principal, annual_rate, remaining_months)))
        posted = LoanService.posted_emi(loan, emi)        # (the same EMI the schedule uses, so the two agree)
        if posted > remaining_principal * r:
            emi = posted

        def _simulate(balance, emi, r, with_extra_emi):
            total_interest = Decimal('0')
            month = 0
            while balance > Decimal('1.00') and month < 1200:  # cap at 100 years; under a rupee is rounding dust
                month += 1
                interest_payment = balance * r
                principal_payment = emi - interest_payment
                if principal_payment <= 0:
                    # EMI no longer covers the interest — loan can't amortise at this rate.
                    # This should never trigger since EMI is freshly calculated for the
                    # remaining term, but log a warning if it does so it's visible.
                    logger.warning(
                        "_simulate: principal_payment <= 0 (interest=%.4f, emi=%.4f, balance=%.4f). "
                        "Loan cannot amortise; breaking early and returning understated savings.",
                        float(interest_payment), float(emi), float(balance),
                    )
                    break
                if principal_payment > balance:
                    principal_payment = balance
                total_interest += interest_payment
                balance -= principal_payment
                # Apply one extra EMI as pure principal at the end of each 12-month cycle
                if with_extra_emi and month % 12 == 0 and balance > 0:
                    extra = min(emi, balance)
                    balance -= extra
            return month, float(total_interest.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

        normal_months, normal_interest = _simulate(remaining_principal, emi, r, with_extra_emi=False)
        extra_months, extra_interest = _simulate(remaining_principal, emi, r, with_extra_emi=True)

        months_saved = normal_months - extra_months
        interest_saved = normal_interest - extra_interest

        return {
            'emi': float(emi.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),
            'normal_months': normal_months,
            'extra_months': extra_months,
            'months_saved': months_saved,
            'years_saved': round(months_saved / 12, 1),
            'interest_saved': round(interest_saved, 2),
            'normal_interest': round(normal_interest, 2),
        }


class SalaryAnalysisService:
    """Service for calculating financial metrics based on salary cycles."""
    
    @staticmethod
    def get_salary_cycle_dates(user, target_date):
        """
        Get the start and end dates of a salary cycle containing the target_date.
        
        Args:
            user: User instance
            target_date: The date to find the salary cycle for (date object)
            
        Returns:
            Tuple of (cycle_start_date, cycle_end_date)
            
        Example:
            If salary_date=15 and target_date=2026-05-25, returns (2026-05-15, 2026-06-14)
        """
        profile = getattr(user, 'profile', None) if user else None
        salary_date = getattr(profile, 'salary_date', None)

        if not salary_date or not (1 <= salary_date <= 31):
            cycle_start = date(target_date.year, target_date.month, 1)
            last_day = calendar.monthrange(target_date.year, target_date.month)[1]
            return cycle_start, date(target_date.year, target_date.month, last_day)

        def effective_salary_day(year, month):
            return min(salary_date, calendar.monthrange(year, month)[1])

        eff_curr = effective_salary_day(target_date.year, target_date.month)
        if target_date.day >= eff_curr:
            # Salary cycle starts in current month
            cycle_start = date(target_date.year, target_date.month, eff_curr)
            next_year, next_month = (target_date.year + 1, 1) if target_date.month == 12 else (target_date.year, target_date.month + 1)
            eff_next = effective_salary_day(next_year, next_month)
            cycle_end = date(next_year, next_month, eff_next) - timedelta(days=1)
        else:
            # Salary cycle started in previous month
            prev_year, prev_month = (target_date.year - 1, 12) if target_date.month == 1 else (target_date.year, target_date.month - 1)
            eff_prev = effective_salary_day(prev_year, prev_month)
            cycle_start = date(prev_year, prev_month, eff_prev)
            cycle_end = date(target_date.year, target_date.month, eff_curr) - timedelta(days=1)

        return cycle_start, cycle_end
    
    @staticmethod
    def get_transactions_in_salary_cycle(user, target_date):
        """
        Get all income and expense transactions within the salary cycle.
        
        Returns:
            Dict with 'income' and 'expenses' QuerySet lists
        """
        cycle_start, cycle_end = SalaryAnalysisService.get_salary_cycle_dates(user, target_date)
        
        income_list = Income.objects.filter(
            user=user,
            date__gte=cycle_start,
            date__lte=cycle_end
        ).order_by('date')
        
        expense_list = Expense.objects.filter(
            user=user,
            date__gte=cycle_start,
            date__lte=cycle_end
        ).order_by('date')
        
        return {
            'cycle_start': cycle_start,
            'cycle_end': cycle_end,
            'income': income_list,
            'expenses': expense_list,
        }
    
    @staticmethod
    def calculate_salary_cycle_metrics(user, target_date):
        """
        Calculate income, expenses, and savings for a salary cycle.
        
        Returns:
            Dict with 'income', 'expenses', 'savings', 'daily_burn', 'savings_rate'
        """
        transactions = SalaryAnalysisService.get_transactions_in_salary_cycle(user, target_date)
        
        cycle_start = transactions['cycle_start']
        cycle_end = transactions['cycle_end']
        income_list = transactions['income']
        expense_list = transactions['expenses']
        
        # Savings and the savings rate come from the single definition in expenses/savings.py
        loan_repayments = LoanRepayment.objects.filter(
            loan__user=user,
            date__gte=cycle_start,
            date__lte=cycle_end
        )
        total_loan_interest = loan_interest_total(loan_repayments)
        # Principal is reported for information only (repaying borrowed money is not spending), unless the person counts
        # all loan payments as spending: then it, and loan prepayments kept out of averages, come off their savings.
        total_loan_principal = Decimal('0')
        for repay in loan_repayments:
            total_loan_principal += (repay.base_amount or Decimal('0')) - (repay.interest_portion or Decimal('0')) * (repay.exchange_rate or Decimal('1'))

        # (income that pays back a capital event is not income: it comes off that event below)
        income_total, cashback_refund = income_totals(income_list)
        total_expenses = sum(((exp.base_amount or Decimal('0')) - exp.refunded_base for exp in expense_list), Decimal('0'))
        total_cap_events = counted_capital_total(
            CapitalEvent.objects.filter(user=user, date__gte=cycle_start, date__lte=cycle_end)
        ) - counted_capital_refund_total(income_list)
        counted = user_counts_loan_payments(user)
        result = calculate_savings(
            income=income_total,
            cashback_refund=cashback_refund,
            operating_expenses=total_expenses,
            loan_interest=total_loan_interest,
            capital_events=total_cap_events,
            loan_principal=total_loan_principal,
            loan_capital=loan_capital_extra_total(
                CapitalEvent.objects.filter(user=user, date__gte=cycle_start, date__lte=cycle_end)) if counted else 0,
            count_loan_payments=counted,
        )
        total_income = result.income
        savings = result.savings
        savings_rate = result.rate

        # Calculate daily burn
        num_days = (cycle_end - cycle_start).days + 1
        daily_burn = (total_expenses + total_cap_events) / num_days if num_days > 0 else Decimal('0')

        return {
            'cycle_start': cycle_start,
            'cycle_end': cycle_end,
            'total_income': float(total_income),
            'total_expenses': float(total_expenses + total_cap_events),
            'total_loan_principal': float(total_loan_principal),
            'savings': float(savings),
            'daily_burn': float(daily_burn.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),
            'savings_rate': float(savings_rate.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),
            'num_days': num_days,
        }


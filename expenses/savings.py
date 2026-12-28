"""The one place where "savings" and "savings rate" are defined.

    savings      = income - expenses - loan interest - capital events counted in averages
    denominator  = income - cashback/refund income
    savings rate = savings / denominator * 100          (0 when the denominator is <= 0)

Notes on the choices (they match what the dashboard has always displayed):
  * Loan principal is NOT spending: it is repaying borrowed money, so only the interest of a
    repayment reduces savings.
  * ...unless the person turns on "count all loan payments as spending" (Settings → Profile). Then the whole
    EMI counts (the principal part too) and so do loan prepayments and down payments, even those kept out of
    averages (never twice). `net_saved` is always the figure by the rule above: paying down debt raises net worth,
    so net worth's monthly change is built from it, whatever the setting.
  * Capital events only count when they are not "excluded from averages" (the default is to
    exclude them, so a one-off purchase does not wreck the month). Callers that let the user
    opt in to see them (the Analytics toggle) pass the extra amount as ``extra_capital_events``.
  * Cashback & Rewards and Refund / Reimbursement still count as income (they are money in),
    but are left out of the denominator so one-off recoveries do not inflate the rate.

Every screen, email and service must call into this module instead of re-deriving the maths.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, DecimalField, F, IntegerField, Q, Sum, Value
from django.db.models.functions import TruncMonth

from .capital_kinds import CAPITAL_INFLOW_SUBTYPES
from .refunds import net_sum

CASHBACK_REFUND_TYPES = ('Cashback & Rewards', 'Refund / Reimbursement')
LOAN_CAPITAL_SUBTYPES = ('loan_down_payment', 'loan_prepayment')       # loan payments a person can choose to count as spending

ZERO = Decimal('0')

# An income entry that pays back a capital event (Income.refund_for_capital_event) is not income: it is taken off the
# event instead. A link to an event that was deleted is ignored, so that money counts as income again, as before.
LINKED_TO_EVENT = Q(refund_for_capital_event__isnull=False, refund_for_capital_event__is_deleted=False)
# The same goes for income that pays back an expense (Income.refund_for_expense): it is not income, and the expense
# shows what it really cost instead (expenses/refunds.py: spending sums use NET_EXPENSE).
LINKED_TO_EXPENSE = Q(refund_for_expense__isnull=False, refund_for_expense__is_deleted=False)
LINKED_REFUND = LINKED_TO_EVENT | LINKED_TO_EXPENSE
# ...a refund for a capital event only changes the spending figures when that event is itself counted in them.
LINKED_TO_COUNTED = LINKED_TO_EVENT & Q(refund_for_capital_event__exclude_from_averages=False)


def _dec(value) -> Decimal:
    if value is None:
        return ZERO
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


@dataclass(frozen=True)
class SavingsResult:
    income: Decimal = ZERO
    cashback_refund: Decimal = ZERO
    operating_expenses: Decimal = ZERO
    loan_interest: Decimal = ZERO
    capital_events: Decimal = ZERO
    # Loan principal repaid, and loan prepayments / down payments that capital_events does not already hold (the ones
    # kept out of averages). They are spending only when the person asked for that: count_loan_payments.
    loan_principal: Decimal = ZERO
    loan_capital: Decimal = ZERO
    count_loan_payments: bool = False

    @property
    def debt_repaid(self) -> Decimal:
        """Borrowed money paid back this period: principal of the EMIs, and prepayments / down payments not counted already."""
        return self.loan_principal + self.loan_capital

    @property
    def spending(self) -> Decimal:
        """Everything that counts as money spent (what the dashboard shows as "Spent")."""
        spent = self.operating_expenses + self.loan_interest + self.capital_events
        return spent + self.debt_repaid if self.count_loan_payments else spent

    @property
    def savings(self) -> Decimal:
        return self.income - self.spending

    @property
    def net_saved(self) -> Decimal:
        """Savings by the documented rule (loan principal is not spending), whatever the person's setting. This is what
        raises net worth, so net worth's change is built from it."""
        return self.savings + self.debt_repaid if self.count_loan_payments else self.savings

    @property
    def denominator(self) -> Decimal:
        return self.income - self.cashback_refund

    @property
    def rate(self) -> Decimal:
        """Savings rate in percent, unrounded. 0 when there is no income to measure against."""
        denominator = self.denominator
        if denominator <= 0:
            return ZERO
        return self.savings / denominator * 100

    def rate_rounded(self, places: int = 1) -> Decimal:
        return self.rate.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def calculate_savings(income=0, cashback_refund=0, operating_expenses=0, loan_interest=0,
                      capital_events=0, extra_capital_events=0, loan_principal=0, loan_capital=0,
                      count_loan_payments=False) -> SavingsResult:
    """Build a SavingsResult from already-aggregated base-currency amounts."""
    return SavingsResult(
        income=_dec(income),
        cashback_refund=_dec(cashback_refund),
        operating_expenses=_dec(operating_expenses),
        loan_interest=_dec(loan_interest),
        capital_events=_dec(capital_events) + _dec(extra_capital_events),
        loan_principal=_dec(loan_principal),
        loan_capital=_dec(loan_capital),
        count_loan_payments=bool(count_loan_payments),
    )


def status_for_rate(rate) -> str:
    """The plain verdict on a savings rate, shared by the Dashboard's Financial Health card and the Analytics tabs:
    'excellent' from 20%, 'good' above zero, otherwise 'needs_attention'."""
    value = float(rate or 0)
    return 'excellent' if value >= 20 else 'good' if value > 0 else 'needs_attention'


def user_counts_loan_payments(user) -> bool:
    """Whether this person asked for all loan payments to count as spending (Settings → Profile)."""
    return bool(getattr(getattr(user, 'profile', None), 'count_loan_payments_as_spending', False))


# ── Aggregation helpers (querysets stay with the caller so each screen keeps its own filters) ──

def income_totals(income_qs) -> tuple[Decimal, Decimal]:
    """(total income, cashback+refund income) in base currency, in one query."""
    agg = income_qs.aggregate(
        total=Sum('base_amount'),
        cb_rf=Sum('base_amount', filter=Q(source_type__in=CASHBACK_REFUND_TYPES)),
        linked=Sum('base_amount', filter=LINKED_REFUND),
        linked_cb_rf=Sum('base_amount', filter=LINKED_REFUND & Q(source_type__in=CASHBACK_REFUND_TYPES)),
    )
    return _dec(agg['total']) - _dec(agg['linked']), _dec(agg['cb_rf']) - _dec(agg['linked_cb_rf'])


def counted_capital_refund_total(income_qs) -> Decimal:
    """Income in `income_qs` that pays back a capital event counted in averages (it comes off that event)."""
    return _dec(income_qs.order_by().aggregate(total=Sum('base_amount', filter=LINKED_TO_COUNTED))['total'])


def expense_total(expense_qs) -> Decimal:
    return _dec(expense_qs.aggregate(total=net_sum())['total'])


def loan_interest_total(repayment_qs) -> Decimal:
    """Interest part of loan repayments, in base currency."""
    return _dec(repayment_qs.aggregate(total=Sum(F('interest_portion') * F('exchange_rate')))['total'])


def counted_capital_total(capital_qs) -> Decimal:
    """Capital events that count towards spending (those not excluded from averages)."""
    return _dec(capital_qs.filter(exclude_from_averages=False).exclude(subtype__in=CAPITAL_INFLOW_SUBTYPES)
                .aggregate(total=Sum('base_amount'))['total'])


def loan_capital_extra_total(capital_qs) -> Decimal:
    """Loan prepayments and down payments kept out of averages, in base currency. They are spending only when the person
    counts all loan payments as spending (the ones already counted are in `counted_capital_total`)."""
    return _dec(capital_qs.filter(exclude_from_averages=True, subtype__in=LOAN_CAPITAL_SUBTYPES)
                .aggregate(total=Sum('base_amount'))['total'])


def _zero():
    return Value(ZERO, output_field=DecimalField())


def _fetch_together(parts) -> list:
    """Rows of several querysets that each return the same number of columns, in one UNION ALL query
    (one database round trip instead of one per queryset)."""
    parts = [p for p in parts if not p.query.is_empty()]
    if not parts:
        return []
    return list(parts[0].union(*parts[1:], all=True)) if len(parts) > 1 else list(parts[0])


def _one_row(qs, kind, a, b=None, c=None, extra=()):
    """`qs` reduced to one row (kind, a, b, c, *extra): the building block of `period_totals`. Every row of one
    union carries the same number of columns, so `extra` is padded to `_EXTRA` decimal columns."""
    extra = list(extra) + [_zero()] * (_EXTRA - len(extra))
    named = {f'_x{i}': e for i, e in enumerate(extra)}
    return (qs.order_by().annotate(_kind=Value(kind, output_field=IntegerField())).values('_kind')
            .annotate(_a=a, _b=b if b is not None else _zero(),
                      _c=c if c is not None else Value(0, output_field=IntegerField()), **named)
            .values_list('_kind', '_a', '_b', '_c', *named))


_EXTRA = 3


def period_totals(income_qs, expense_qs, repayment_qs, capital_qs) -> dict:
    """Everything the savings maths needs from four querysets, in one query:
    income, cashback_refund, expenses, interest (loan), emi (loan, whole repayment), repayments (count),
    capital (counted in averages). Missing rows are zero.

    Income that pays back a capital event is not income: it is left out of `income` and `cashback_refund`, and taken
    off `capital` when that event is counted in averages. `refund_capital` is the part taken off (for callers that sum
    the capital events themselves, as the dashboard does)."""
    rows = _fetch_together([
        _one_row(income_qs, 0, Sum('base_amount'), Sum('base_amount', filter=Q(source_type__in=CASHBACK_REFUND_TYPES)),
                 extra=(Sum('base_amount', filter=LINKED_REFUND),
                        Sum('base_amount', filter=LINKED_REFUND & Q(source_type__in=CASHBACK_REFUND_TYPES)),
                        Sum('base_amount', filter=LINKED_TO_COUNTED))),
        _one_row(expense_qs, 1, net_sum()),
        _one_row(repayment_qs, 2, Sum(F('interest_portion') * F('exchange_rate')), Sum('base_amount'), Count('id')),
        _one_row(capital_qs.filter(exclude_from_averages=False).exclude(subtype__in=CAPITAL_INFLOW_SUBTYPES), 3, Sum('base_amount')),
        _one_row(capital_qs.filter(exclude_from_averages=True, subtype__in=LOAN_CAPITAL_SUBTYPES), 4, Sum('base_amount')),
    ])
    out = {'income': ZERO, 'cashback_refund': ZERO, 'expenses': ZERO, 'interest': ZERO, 'emi': ZERO,
           'repayments': 0, 'capital': ZERO, 'refund_capital': ZERO, 'loan_capital': ZERO}
    for kind, a, b, c, x0, x1, x2 in rows:
        if kind == 0:
            out['income'], out['cashback_refund'] = _dec(a) - _dec(x0), _dec(b) - _dec(x1)
            out['refund_capital'] = _dec(x2)
        elif kind == 1:
            out['expenses'] = _dec(a)
        elif kind == 2:
            out['interest'], out['emi'], out['repayments'] = _dec(a), _dec(b), int(c or 0)
        elif kind == 3:
            out['capital'] = _dec(a)
        else:
            out['loan_capital'] = _dec(a)           # loan prepayments / down payments kept out of averages
    out['capital'] -= out['refund_capital']
    out['principal'] = out['emi'] - out['interest']        # the principal part of the repayments
    return out


def savings_from_querysets(income_qs, expense_qs, repayment_qs, capital_qs, extra_capital_events=0,
                           count_loan_payments=False) -> SavingsResult:
    t = period_totals(income_qs, expense_qs, repayment_qs, capital_qs)
    return calculate_savings(
        income=t['income'],
        cashback_refund=t['cashback_refund'],
        operating_expenses=t['expenses'],
        loan_interest=t['interest'],
        capital_events=t['capital'],
        extra_capital_events=extra_capital_events,
        loan_principal=t['principal'],
        loan_capital=t['loan_capital'],
        count_loan_payments=count_loan_payments,
    )


def savings_for_period(user, start: date, end: date, count_loan_payments: bool | None = None) -> SavingsResult:
    """Savings for ``user`` between two dates (inclusive). Loan payments count as spending when the person asked for it
    (``count_loan_payments`` None reads their setting)."""
    from .models import CapitalEvent, Expense, Income, LoanRepayment

    return savings_from_querysets(
        Income.objects.filter(user=user, date__range=(start, end)),
        Expense.objects.filter(user=user, date__range=(start, end)),
        LoanRepayment.objects.filter(loan__user=user, date__range=(start, end)),
        CapitalEvent.objects.filter(user=user, date__range=(start, end)),
        count_loan_payments=user_counts_loan_payments(user) if count_loan_payments is None else count_loan_payments,
    )


def _month_key(value):
    value = value.date() if hasattr(value, 'date') else value
    return (value.year, value.month)


def totals_by_period(trunc, **sources) -> dict:
    """{name: {period: Decimal}} for several querysets, grouped by `trunc('date')` (e.g. TruncMonth), in one query.
    `sources` maps a name to (queryset, aggregate expression)."""
    names = list(sources)
    parts = [(qs.order_by().annotate(_kind=Value(i, output_field=IntegerField()), _p=trunc('date'))
              .values('_kind', '_p').annotate(_a=agg).values_list('_kind', '_p', '_a'))
             for i, (qs, agg) in enumerate(sources.values())]
    out = {name: {} for name in names}
    for kind, period, total in _fetch_together(parts):
        out[names[kind]][period] = _dec(total)
    return out


def monthly_parts(user, start: date, end: date | None = None) -> dict:
    """{(year, month): {'income', 'cb_rf', 'expenses', 'interest', 'capital'}} for every month with activity,
    in one query. `end` None means no upper bound. Capital events count only when not excluded from averages."""
    from .models import CapitalEvent, Expense, Income, LoanRepayment

    window = {'date__gte': start} if end is None else {'date__range': (start, end)}

    def by_month(qs, kind, total, extra=None, linked=()):
        linked = list(linked) + [_zero()] * (3 - len(linked))
        return (qs.order_by().annotate(_kind=Value(kind, output_field=IntegerField()), _m=TruncMonth('date'))
                .values('_kind', '_m').annotate(_a=total, _b=extra if extra is not None else _zero(),
                                                _l0=linked[0], _l1=linked[1], _l2=linked[2])
                .values_list('_kind', '_m', '_a', '_b', '_l0', '_l1', '_l2'))

    names = ('income', 'expenses', 'interest', 'capital', 'principal', 'loan_capital')
    parts: dict = {}
    refunds: dict = {}
    for kind, month, a, b, l_total, l_cb_rf, l_counted in _fetch_together([
        by_month(Income.objects.filter(user=user, **window), 0, Sum('base_amount'),
                 Sum('base_amount', filter=Q(source_type__in=CASHBACK_REFUND_TYPES)),
                 linked=(Sum('base_amount', filter=LINKED_REFUND),
                         Sum('base_amount', filter=LINKED_REFUND & Q(source_type__in=CASHBACK_REFUND_TYPES)),
                         Sum('base_amount', filter=LINKED_TO_COUNTED))),
        by_month(Expense.objects.filter(user=user, **window), 1, net_sum()),
        by_month(LoanRepayment.objects.filter(loan__user=user, **window), 2, Sum(F('interest_portion') * F('exchange_rate'))),
        by_month(CapitalEvent.objects.filter(user=user, exclude_from_averages=False, **window)
                 .exclude(subtype__in=CAPITAL_INFLOW_SUBTYPES), 3, Sum('base_amount')),
        by_month(LoanRepayment.objects.filter(loan__user=user, **window), 4, Sum(F('principal_portion') * F('exchange_rate'))),
        by_month(CapitalEvent.objects.filter(user=user, exclude_from_averages=True, subtype__in=LOAN_CAPITAL_SUBTYPES, **window), 5, Sum('base_amount')),
    ]):
        slot = parts.setdefault(_month_key(month), _empty_month())
        slot[names[kind]] = _dec(a)
        if kind == 0:
            slot['cb_rf'] = _dec(b)
            refunds[_month_key(month)] = (_dec(l_total), _dec(l_cb_rf), _dec(l_counted))
    # money paying back a capital event is not income; it comes off the event instead (when that is counted)
    for key, (l_total, l_cb_rf, l_counted) in refunds.items():
        parts[key]['income'] -= l_total
        parts[key]['cb_rf'] -= l_cb_rf
        parts[key]['capital'] -= l_counted
    return parts


def _empty_month() -> dict:
    return {'income': ZERO, 'cb_rf': ZERO, 'expenses': ZERO, 'interest': ZERO, 'capital': ZERO, 'principal': ZERO, 'loan_capital': ZERO}


def monthly_savings(user, start: date, end: date, extra_capital_by_month=None, count_loan_payments: bool | None = None) -> dict:
    """{(year, month): SavingsResult} for every month that has any activity, in one query.

    ``extra_capital_by_month`` maps (year, month) -> amount to count as spending on top
    (used by the Analytics "include capital events" toggle). Loan payments count as spending when the person asked for it
    (``count_loan_payments`` None reads their setting).
    """
    parts = monthly_parts(user, start, end)
    extra = extra_capital_by_month or {}
    for key in extra:
        parts.setdefault(key, _empty_month())
    counted = user_counts_loan_payments(user) if count_loan_payments is None else count_loan_payments

    return {
        key: calculate_savings(
            income=p['income'], cashback_refund=p['cb_rf'], operating_expenses=p['expenses'],
            loan_interest=p['interest'], capital_events=p['capital'], extra_capital_events=extra.get(key, 0),
            loan_principal=p.get('principal', ZERO), loan_capital=p.get('loan_capital', ZERO), count_loan_payments=counted,
        )
        for key, p in parts.items()
    }

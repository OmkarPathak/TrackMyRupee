"""What the Simple dashboard shows, worked out from the same pieces the rest of the app uses.

The budget comes from the budget tables (only the categories the plan allows), spending and savings from `savings_for_period`
(so "Spent" and "Saved" are the Detailed dashboard's figures, and honour the loan-payments setting), what is coming up from
the calendar's scheduled entries, and the net worth from the cached Net Worth card. Nothing here is new arithmetic about
money, apart from the one figure the page is built around: what is safe to spend today.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal

from django.urls import reverse

from .budget_cycle import current_budget_month, user_budget_range
from .budget_resolver import plan_allowed_categories, total_budget
from .calendar_data import pending_by_day
from .savings import savings_for_period

ZERO = Decimal('0')
COMING_UP_DAYS = 7
COMING_UP_LIMIT = 4
RECENT_LIMIT = 4
GOALS_LIMIT = 2
AHEAD_OF_PACE = Decimal('0.05')         # spending more than this share of the budget ahead of an even pace is "a little ahead"


def _whole(value) -> Decimal:
    """Whole rupees, rounded down: a figure to spend should never promise more than there is."""
    return Decimal(value).quantize(Decimal('1'), rounding=ROUND_FLOOR)


def cycle_of(user, today: date) -> tuple[date, date]:
    """The budget month the person is in (their salary cycle when they have a salary day), as dates."""
    return user_budget_range(user, current_budget_month(user, today))


def safe_to_spend(user, today: date, *, spent, cycle: tuple[date, date] | None = None, budget: Decimal | None = None) -> dict:
    """The figure the page is built around: what is left of the budget, spread over the days that are left.

    `status` is 'no_budget' (nothing to measure against), 'on_track', 'ahead' (spending a little faster than an even pace)
    or 'over' (the budget is used up). The even-pace marker is where spending would be if it were spread evenly over the
    cycle, so a person can see at a glance whether they are ahead of it."""
    start, end = cycle or cycle_of(user, today)
    if budget is None:
        budget = total_budget(user, current_budget_month(user, today), plan_allowed_categories(user))
    days_total = max((end - start).days + 1, 1)
    days_elapsed = min(max((today - start).days + 1, 1), days_total)
    days_left = max((end - today).days + 1, 1)                 # today still counts: it is a day to spend in
    spent = Decimal(spent)
    out = {'budget': budget, 'spent': spent, 'days_left': days_left, 'cycle_start': start, 'cycle_end': end,
           'status': 'no_budget', 'left': ZERO, 'over_by': ZERO, 'safe_today': ZERO, 'used_percent': 0, 'pace_percent': 0}
    if budget <= 0:
        return out
    left = budget - spent
    out['pace_percent'] = round(float(days_elapsed / days_total * 100), 1)
    out['used_percent'] = min(round(float(spent / budget * 100), 1), 100.0)
    if left <= 0:
        out.update(status='over', over_by=(-left).quantize(Decimal('1')) if -left >= 1 else ZERO)
        return out
    ideal = budget * Decimal(days_elapsed) / Decimal(days_total)
    out.update(left=left.quantize(Decimal('1')), safe_today=_whole(left / Decimal(days_left)),
               status='ahead' if spent > ideal + budget * AHEAD_OF_PACE else 'on_track')
    return out


def budget_spending(user, today: date) -> tuple[Decimal, Decimal, Decimal]:
    """(the budget, spent in categories that have a limit, spent outside them) this month, from the Budget page's own figures.

    Only the first counts against the budget, so what is "left" here and on the Budget page is the same number."""
    from .budget_page import build_budget_page

    page = build_budget_page(user, current_budget_month(user, today), today)
    return Decimal(str(page['total'] or 0)), Decimal(str(page['spent'] or 0)), Decimal(str(page['unbudgeted_spent'] or 0))


def month_totals(user, start: date, end: date) -> dict:
    """Income, spending and savings for the cycle, with the savings rate: the Detailed dashboard's own figures."""
    result = savings_for_period(user, start, end)
    return {'income': result.income, 'spent': result.spending, 'saved': result.savings,
            'rate': int(result.rate_rounded(0)) if result.income > 0 else None,
            # the parts of "spent" that no budget covers, so the figures on the page add up
            'loans': result.loan_interest + (result.debt_repaid if result.count_loan_payments else ZERO),
            'all_loan_payments': result.count_loan_payments, 'big_purchases': result.capital_events}


def coming_up(user, today: date, limit: int = COMING_UP_LIMIT, days: int = COMING_UP_DAYS, *, sort: str = 'date',
              income: bool = True, transfers: bool = True) -> list[dict]:
    """The next few scheduled entries (bills, EMIs, subscriptions, expected income), soonest first (or biggest first)."""
    by_day = pending_by_day(user, today, today + timedelta(days=days))
    skip = set() if income else {'in'}
    if not transfers:
        skip |= {'transfer', 'invest'}
    items = [dict(item, date=day) for day, entries in sorted(by_day.items()) for item in entries if item['kind'] not in skip]
    if sort == 'amount':
        items.sort(key=lambda item: (-item['amount'], item['date'], (item['description'] or '').lower()))
    else:
        items.sort(key=lambda item: (item['date'], item['kind'] == 'in', (item['description'] or '').lower()))
    return items[:limit]


def recent_transactions(user, limit: int = RECENT_LIMIT, *, transfers: bool = True) -> list[dict]:
    """The latest few expenses, income entries and transfers, newest first (the same mix as the dashboard's activity)."""
    from .models import Expense, Income, Transfer

    rows = []
    for e in Expense.objects.filter(user=user).order_by('-date', '-id')[:limit]:
        rows.append({'kind': 'expense', 'key': f'e{e.id}', 'description': e.description or e.category, 'label': e.category,
                     'amount': e.base_amount, 'date': e.date, 'sort': (e.date, e.id)})
    for i in Income.objects.filter(user=user).order_by('-date', '-id')[:limit]:
        rows.append({'kind': 'income', 'key': f'i{i.id}', 'description': i.description or i.source, 'label': i.source_type or i.source,
                     'amount': i.base_amount, 'date': i.date, 'sort': (i.date, i.id)})
    if transfers:
        for t in Transfer.objects.filter(user=user).select_related('from_account', 'to_account').order_by('-date', '-id')[:limit]:
            rows.append({'kind': 'transfer', 'key': f't{t.id}', 'description': t.description or f'{t.from_account.name} → {t.to_account.name}',
                         'label': '', 'amount': t.amount, 'date': t.date, 'sort': (t.date, t.id)})
    rows.sort(key=lambda r: r['sort'], reverse=True)
    return rows[:limit]


def top_goals(user, limit: int = GOALS_LIMIT, order: str = 'progress') -> list:
    """The goals that are not done yet: the closest to done first, or the newest first."""
    from .models import SavingsGoal

    goals = list(SavingsGoal.objects.filter(user=user, is_completed=False))
    if order == 'created':
        goals.sort(key=lambda g: g.created_at, reverse=True)
    else:
        goals.sort(key=lambda g: g.progress_percentage, reverse=True)
    return goals[:limit]


def cash_account_count(user) -> int:
    """How many of the person's accounts count towards available cash (the card is empty when there are none)."""
    from .models import Account

    return sum(1 for account in Account.objects.filter(user=user, is_active=True) if account.counts_as_available_cash)


def _next_day(day, today: date):
    """The next date on or after `today` that falls on this day of the month (short months use their last day), or None."""
    from .utils import get_safe_date

    if not day:
        return None
    this = get_safe_date(today.year, today.month, day)
    return this if this >= today else get_safe_date(today.year + (today.month == 12), today.month % 12 + 1, day)


def credit_cards(user, today: date, limit: int = COMING_UP_LIMIT, *, sort: str = 'owed', owing: bool = True) -> list[dict]:
    """The person's cards with what is owed on each (in the card's own currency, from the ledger the accounts page uses),
    how much of the limit that is, and the next statement and payment due dates when they have set them."""
    from . import shared_limits
    from .insights.context import revolving_codes
    from .ledger_read_service import LedgerReadService
    from .models import Account

    cards = list(Account.objects.filter(user=user, is_active=True, account_type__in=revolving_codes()).order_by('name', 'id'))
    balances = LedgerReadService.get_account_balances(cards) if cards else {}
    shared_limits.attach(cards, balances=balances, complete=True)
    rows = []
    for card in cards:
        owed = max(-Decimal(str(balances.get(card.pk, card.balance) or 0)), ZERO)
        if owing and owed <= 0:
            continue
        pct = round(float((card.limit_used if card.limit_mates else owed) / card.credit_limit * 100)) if card.has_credit_limit else None
        statement, due = _next_day(card.credit_card_billing_day, today), _next_day(card.credit_card_due_day, today)
        rows.append({'card': card, 'owed': owed, 'pct': pct, 'statement': statement, 'due': due,
                     'next': min([d for d in (due, statement) if d], default=None)})
    if sort == 'soonest':
        rows.sort(key=lambda r: (r['next'] is None, r['next'] or today, r['card'].name.lower()))
    elif sort == 'owed':
        rows.sort(key=lambda r: (-r['owed'], r['card'].name.lower()))
    return rows[:limit]


def sparkline_points(values, width: int = 120, height: int = 36, pad: int = 3) -> str:
    """'x,y x,y ...' for an SVG polyline through the values (oldest first). Empty when there is nothing to draw."""
    values = [float(v) for v in values if v is not None]
    if len(values) < 2:
        return ''
    low, high = min(values), max(values)
    span = (high - low) or 1.0
    step = width / (len(values) - 1)
    return ' '.join(f'{round(i * step, 1)},{round(pad + (high - v) / span * (height - 2 * pad), 1)}'
                    for i, v in enumerate(values))


def has_any_data(user) -> bool:
    from .models import Expense, Income

    return Expense.objects.filter(user=user).exists() or Income.objects.filter(user=user).exists()


def build(user, today: date, layout=None) -> dict:
    """Everything the page needs except the net worth (which loads after the page has painted) and the insight.

    Only the cards the person has switched on are worked out, each with its own options (see `simple_layout`); a card that is
    off costs nothing. With no layout given, the standard one."""
    from . import simple_layout

    layout = layout or simple_layout.resolve({})
    start, end = cycle_of(user, today)
    totals = month_totals(user, start, end)
    budget, budgeted, unbudgeted = budget_spending(user, today)
    up, rec, goals, stats = layout.opts('coming_up'), layout.opts('recent'), layout.opts('goals'), layout.opts('stats')
    cards = layout.opts('cards')
    links = layout.opts('shortcuts').get('links', [])
    return {
        'cycle_start': start, 'cycle_end': end,
        'hero': {**safe_to_spend(user, today, spent=budgeted, cycle=(start, end), budget=budget), 'unbudgeted': unbudgeted},
        'hero_opts': layout.hero,
        'totals': totals,
        'stats_tiles': stats.get('tiles', ['income', 'spent', 'saved']),
        'coming_up': coming_up(user, today, up['limit'], up['days'], sort=up['sort'], income=up['income'], transfers=up['transfers'])
        if layout.is_on('coming_up') else [],
        'coming_up_days': up.get('days', COMING_UP_DAYS),
        'recent': recent_transactions(user, rec['limit'], transfers=rec['transfers']) if layout.is_on('recent') else [],
        'goals': top_goals(user, goals['limit'], goals['order']) if layout.is_on('goals') else [],
        'cards': credit_cards(user, today, cards['limit'], sort=cards['sort'], owing=cards['owing']) if layout.is_on('cards') else [],
        'shortcuts': [dict(key=k, label=simple_layout.SHORTCUTS[k][0], icon=simple_layout.SHORTCUTS[k][1], url=reverse(simple_layout.SHORTCUTS[k][2]) + simple_layout.SHORTCUTS[k][3],
                           needs=simple_layout.SHORTCUTS[k][4]) for k in links] if layout.is_on('shortcuts') else [],
        'cash_accounts': cash_account_count(user) if layout.is_on('available_cash') else 0,
        'cards_pct': cards.get('limit_pct', True),
        'is_new_user': not has_any_data(user),
    }

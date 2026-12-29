"""What "Your usual" offers on the Add expense, Add income and Move Money sheets: worked out from the person's own entries.

Entries that are the same thing (same words, whatever the capitals and the amount) are one group. A group scores by how often it
was added, recent times counting most, and then by how well it fits right now:
  - the same weekday, and the same time of day, as it is usually added;
  - something that comes every week or month moves up when it is about due, and steps back once it has been added;
  - what has already been added today as often as on a normal day steps back.
What an active schedule adds by itself is left out: adding it by hand would count it twice.
"""
from collections import Counter
from datetime import timedelta
from math import ceil
from statistics import median

from django.utils import timezone

from .models import Expense, Income, RecurringTransaction, Transfer
from .templatetags.expense_extras import without_recurring_suffix

WINDOW_DAYS = 95            # three months: enough to see something monthly come round
ROWS = 600
HALF_LIFE = 30              # days after which an entry counts half
NEAR_HOURS = 3
DUE_BOOST = 6


def _words(text) -> str:
    return ' '.join(without_recurring_suffix(text or '').lower().split())


def usual_amount(amounts):
    """The amount to fill in, newest first: the latest when it was the same twice running, or the one used most of the time.
    None when it differs every time (groceries, petrol): the person types it."""
    if len(amounts) == 1 or amounts[0] == amounts[1]:
        return amounts[0]
    amount, times = Counter(amounts).most_common(1)[0]
    return amount if times * 2 > len(amounts) else None


def _score(rows, now):
    today = now.date()
    days = sorted({r['date'] for r in rows})
    gap = median((b - a).days for a, b in zip(days, days[1:])) if len(days) > 1 else 0
    half_life = max(HALF_LIFE, gap * 3)                    # (two months ago is recent for something monthly)
    score = sum(0.5 ** (max((today - r['date']).days, 0) / half_life) for r in rows)
    if len(rows) > 2:
        score *= 1 + sum(r['date'].weekday() == today.weekday() for r in rows) / len(rows)
        # the hour says something only for what was entered on its own day (not later, nor imported)
        made = [timezone.localtime(r['created_at']) for r in rows]
        hours = [m.hour for m, r in zip(made, rows) if m.date() == r['date']]
        if hours:
            score *= 1 + sum(min((h - now.hour) % 24, (now.hour - h) % 24) <= NEAR_HOURS for h in hours) / len(rows)
    since = (today - days[-1]).days
    if gap >= 5:
        if since < gap * 0.6:
            score *= 0.2
        elif since <= gap * 1.5:
            score *= DUE_BOOST
    elif sum(r['date'] == today for r in rows) >= ceil(len(rows) / len(days)):
        score *= 0.25
    return score


def rank(rows, key, limit, minimum=2, now=None):
    """The best ``limit`` groups of ``rows`` (dicts, newest first) that share a ``key``, as lists of their rows."""
    now = now or timezone.localtime()
    groups = {}
    for row in rows:
        k = key(row)
        if k is not None:
            groups.setdefault(k, []).append(row)
    kept = [g for g in groups.values() if len(g) >= minimum]
    return sorted(kept, key=lambda g: _score(g, now), reverse=True)[:limit]           # (a tie keeps the newest first)


def _rows(model, user, *fields, **where):
    today = timezone.localdate()
    return list(model.objects.filter(user=user, date__gte=today - timedelta(days=WINDOW_DAYS), date__lte=today + timedelta(days=1), **where)
                .order_by('-date', '-created_at').values('date', 'created_at', 'amount', *fields)[:ROWS])


def _scheduled(user, kind, *fields):
    return list(RecurringTransaction.objects.filter(user=user, is_active=True, transaction_type=kind).values_list(*fields))


def _account(rows, account_ids):
    """The account it was last put on, among those that can still be chosen."""
    return next((r['account_id'] for r in rows if r['account_id'] in account_ids), None)


def usual_expenses(user, account_ids, limit):
    own = {_words(d) for d, in _scheduled(user, 'EXPENSE', 'description')}

    def key(row):
        words = _words(row['description'])
        return (words, row['currency']) if words and words not in own else None
    rows = _rows(Expense, user, 'description', 'currency', 'category', 'account_id', 'payment_method')
    return [{**g[0], 'description': without_recurring_suffix(g[0]['description']).strip(), 'account_id': _account(g, account_ids),
             'amount': usual_amount([r['amount'] for r in g])} for g in rank(rows, key, limit)]


def usual_incomes(user, account_ids, limit):
    own = {_words(d) for d, in _scheduled(user, 'INCOME', 'description')}

    def key(row):
        words = _words(row['description'])
        return (words or row['source_type'], row['currency']) if (words or row['source_type']) and words not in own else None
    rows = _rows(Income, user, 'description', 'currency', 'source_type', 'account_id', refund_for_expense=None, refund_for_capital_event=None)
    # money comes in far less often than it goes out, so once is enough to be worth offering
    return [{**g[0], 'description': without_recurring_suffix(g[0]['description'] or '').strip(), 'account_id': _account(g, account_ids),
             'amount': usual_amount([r['amount'] for r in g])} for g in rank(rows, key, limit, minimum=1)]


def usual_moves(user, account_ids, limit):
    own = set(_scheduled(user, 'TRANSFER', 'from_account_id', 'to_account_id', 'amount'))

    def key(row):
        pair = (row['from_account_id'], row['to_account_id'])
        return pair if set(pair) <= account_ids and (*pair, row['amount']) not in own else None
    return [{**g[0], 'amount': usual_amount([r['amount'] for r in g]) if len(g) > 1 else None}
            for g in rank(_rows(Transfer, user, 'from_account_id', 'to_account_id'), key, limit, minimum=1)]

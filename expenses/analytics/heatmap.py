"""The year heatmap on the Spending tab: one square per day of a calendar year, darker for a bigger day.

One grouped query (at most 366 rows) gives each day's spending and how many entries it had. The squares are
levelled by rank, not by amount, so one huge day cannot turn every other day pale. Weeks run Monday to Sunday.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Count
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from ..refunds import net_sum
from ..utils import translate_digits
from .common import _version, cache_seconds
from .links import EXPENSE
from .money import Money

ZERO = Decimal('0')
LEVELS = 4
_SENTINEL = date(1900, 1, 1)             # stands in for the day in the link template the page fills in


def _levels(values: list[Decimal]) -> dict:
    """value -> 1..4, by how many of the days are at or below it (a day alone, or the biggest of many, is 4)."""
    ordered = sorted(v for v in values if v > 0)
    n = len(ordered)
    return {v: max(1, min(LEVELS, math.ceil(LEVELS * bisect_right(ordered, v) / n))) for v in set(ordered)} if n else {}


def daily_totals(user, first: date, last: date, categories=(), account_ids=()) -> dict[date, tuple[Decimal, int]]:
    """date -> (spent that day, entries that day), expenses only, net of refunds, in one query."""
    from ..models import Expense

    rows = Expense.objects.filter(user=user, date__range=(first, last))
    if categories:
        rows = rows.filter(category__in=list(categories))
    if account_ids:
        rows = rows.filter(account_id__in=list(account_ids))
    return {r['date']: (r['total'] or ZERO, r['n']) for r in rows.values('date').annotate(total=net_sum(), n=Count('id'))}


def longest_quiet_run(spent_days: set[date], first: date, last: date) -> tuple[int, date | None]:
    best, best_start, run, run_start, day = 0, None, 0, None, first
    while day <= last:
        if day in spent_days:
            run, run_start = 0, None
        else:
            run_start = run_start or day
            run += 1
            if run > best:
                best, best_start = run, run_start
        day += timedelta(days=1)
    return best, best_start


def longest_spending_run(spent_days: set[date], first: date, last: date) -> tuple[int, date | None]:
    """The most days in a row with something spent, and the day that run began."""
    best, best_start, run, run_start, day = 0, None, 0, None, first
    while day <= last:
        if day in spent_days:
            run_start = run_start or day
            run += 1
            if run > best:
                best, best_start = run, run_start
        else:
            run, run_start = 0, None
        day += timedelta(days=1)
    return best, best_start


def build_grid(year: int, totals: dict, today: date, money: Money, link, language_names: bool = True) -> dict:
    """The weeks of `year` as columns of seven cells, plus the figures shown beside them."""
    jan1, dec31 = date(year, 1, 1), date(year, 12, 31)
    last_seen = min(dec31, today) if year == today.year else dec31
    amounts = {d: v[0] for d, v in totals.items() if v[0] > 0}
    counts = {d: v[1] for d, v in totals.items() if v[0] > 0}
    spend_level, count_level = _levels(list(amounts.values())), _levels([Decimal(c) for c in counts.values()])

    columns, months = [], []
    monday = jan1 - timedelta(days=jan1.weekday())
    while monday <= dec31:
        cells = []
        for offset in range(7):
            day = monday + timedelta(days=offset)
            if day < jan1 or day > dec31:
                cells.append({'kind': 'pad'})
            elif day > last_seen:
                cells.append({'kind': 'future'})
            else:
                amount, n = amounts.get(day), counts.get(day, 0)
                when = translate_digits(date_format(day, 'D j M'))
                tip = (_('%(day)s · %(amount)s · %(entries)s') % {
                    'day': when, 'amount': money.full(amount),
                    'entries': translate_digits(ngettext('%(n)s entry', '%(n)s entries', n) % {'n': n})}
                       if amount else _('%(day)s · No spending') % {'day': when})
                cells.append({'kind': 'day', 'date': day.isoformat(), 'tip': tip,
                              'l': spend_level.get(amount, 0) if amount else 0,
                              'e': count_level.get(Decimal(n), 0) if amount else 0})
        # a month's name sits over the first week that holds its 1st
        label = ''
        for offset in range(7):
            day = monday + timedelta(days=offset)
            if day.day == 1 and jan1 <= day <= dec31:
                label = translate_digits(date_format(day, 'M'))
        columns.append({'cells': cells, 'month': label})
        months.append(label)
        monday += timedelta(days=7)

    spent_days = set(amounts)
    quiet, quiet_start = longest_quiet_run(spent_days, jan1, last_seen)
    streak, streak_start = longest_spending_run(spent_days, jan1, last_seen)
    priciest = max(amounts.items(), key=lambda kv: kv[1]) if amounts else None
    elapsed = (last_seen - jan1).days + 1
    today_column = next((i for i, c in enumerate(columns) if any(
        x.get('date') == min(today, dec31).isoformat() for x in c['cells'])), len(columns) - 1) if year == today.year else 0
    return {
        'year': year, 'columns': columns, 'weeks': len(columns), 'today_column': today_column,
        'weekdays': [(_('Mon'), True), ('', False), (_('Wed'), True), ('', False), (_('Fri'), True), ('', False), ('', False)],
        'days_with': translate_digits(str(len(spent_days))), 'days_elapsed': translate_digits(str(elapsed)),
        'quiet_days': translate_digits(str(quiet)) if quiet >= 2 else '',
        'quiet_from': translate_digits(date_format(quiet_start, 'j M')) if quiet >= 2 and quiet_start else '',
        'streak_days': translate_digits(str(streak)) if streak >= 2 else '',
        'streak_from': translate_digits(date_format(streak_start, 'j M')) if streak >= 2 and streak_start else '',
        'priciest_day': translate_digits(date_format(priciest[0], 'j M')) if priciest else '',
        'priciest_amount': money.full(priciest[1]) if priciest else '',
        'link_template': link(_SENTINEL), 'sentinel': _SENTINEL.isoformat(),
        'has_data': bool(amounts),
        'summary': (_('Spending by day in %(year)s: %(days)s days with spending.') %
                    {'year': translate_digits(str(year)), 'days': translate_digits(str(len(spent_days)))}),
    }


def build(page, year: int) -> dict:
    """The heatmap for `year`, narrowed by the page's category and account filters, kept for a few minutes."""
    today = timezone.localdate()
    key = (f'analytics_heat:{page.user.id}:{_version(page.user.id)}:{year}:{translation.get_language()}:'
           f'{page.money.symbol}:{today}:{sorted(page.categories)}:{sorted(page.account_ids)}')
    ttl = cache_seconds()
    data = cache.get(key) if ttl else None
    if data is None:
        totals = daily_totals(page.user, date(year, 1, 1), date(year, 12, 31), page.categories, page.account_ids)

        def link(day):
            return page.links.transactions(day, day, (EXPENSE,))
        data = build_grid(year, totals, today, page.money, link)
        if ttl:
            cache.set(key, data, ttl)
    return data

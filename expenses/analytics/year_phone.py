"""The year, day by day, on a phone: twelve small months, the chosen one large enough to tap, and the chosen day under it."""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Count
from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from ..refunds import net_sum
from . import blocks as b
from .blocks import say, strong
from .common import _version, cache_seconds
from .heatmap import _levels, longest_quiet_run, longest_spending_run
from .links import EXPENSE

ZERO = Decimal('0')
MOST_LINES = 5
STEP = 14                                  # from one square of a small month to the next


def _days(page, year: int) -> dict[date, dict[str, tuple[Decimal, int]]]:
    """day -> category -> (spent, entries): expenses only, less refunds, in one query."""
    from ..models import Expense
    rows = Expense.objects.filter(user=page.user, date__range=(date(year, 1, 1), date(year, 12, 31)))
    if page.categories:
        rows = rows.filter(category__in=page.categories)
    if page.account_ids:
        rows = rows.filter(account_id__in=page.account_ids)
    out: dict[date, dict] = {}
    for r in rows.order_by().values('date', 'category').annotate(total=net_sum(), n=Count('id')):
        out.setdefault(r['date'], {})[r['category'] or ''] = (r['total'] or ZERO, r['n'])
    return out


def _work_out(page, year: int) -> dict:
    money, today = page.money, page.today
    first, last = date(year, 1, 1), date(year, 12, 31)
    seen = min(last, today)
    found = _days(page, year)
    sums = {d: sum((v for v, _n in c.values()), ZERO) for d, c in found.items()}
    spent = {d: v for d, v in sums.items() if v > 0}
    if not spent:
        return {'year': b.number(year), 'months': []}
    last_drawn = max(seen, max(spent))                               # (an entry dated ahead is a day with spending too)
    counts = {d: sum(n for _v, n in found[d].values()) for d in spent}
    by_amount, by_count = _levels(list(spent.values())), _levels([Decimal(c) for c in counts.values()])
    chosen_month = min(page.period.end, last_drawn).month if page.period.end.year == year else 12
    months, details = [], {}
    for month in range(1, 13):
        start = date(year, month, 1)
        offset, length = start.weekday(), calendar.monthrange(year, month)[1]
        cells, total, active = [], ZERO, 0
        for number in range(1, length + 1):
            day, place = date(year, month, number), offset + number - 1
            amount = spent.get(day, ZERO)
            later = day > last_drawn
            name = b.day_name(day, 'l j F')
            cells.append({'x': place % 7 * STEP, 'y': place // 7 * STEP, 'later': later, 'n': b.number(number), 'iso': day.isoformat(), 'l': by_amount.get(amount, 0) if amount else 0,
                          'e': by_count.get(Decimal(counts[day]), 0) if amount else 0, 'amount': money.short(amount).replace(money.symbol, '') if amount else '', 'count': b.number(counts[day]) if amount else '',
                          'label': f'{name}, {money.full(amount)}' if amount else _('%(day)s, nothing spent') % {'day': name}})
            if not later:
                ranked = sorted(((_(k) if k else _('Uncategorized'), v) for k, (v, _n) in found.get(day, {}).items() if v > 0), key=lambda p: p[1], reverse=True)
                rest = sum((v for _k, v in ranked[MOST_LINES:]), ZERO)
                details[day.isoformat()] = {'t': b.day_name(day), 'a': money.full(amount), 'c': [[k, money.full(v)] for k, v in ranked[:MOST_LINES]] + ([[_('Everything else'), money.full(rest)]] if rest else []),
                                            'n': (ngettext('See the entry', 'See all %(n)s entries', counts[day]) % {'n': b.number(counts[day])}) if amount else ''}
            total += amount
            active += amount > 0
        months.append({'name': b.day_name(start, 'F'), 'short': b.day_name(start, 'M'), 'blank': range(offset), 'cells': cells, 'on': month == chosen_month, 'later': start > last_drawn,
                       'note': ngettext('%(amount)s on %(n)s day', '%(amount)s on %(n)s days', active) % {'amount': money.full(total), 'n': b.number(active)} if active else _('Nothing spent')})
    for m in months:
        m['blank'] = list(m['blank'])
    of_month = [d for d in spent if d.month == chosen_month]
    chosen = max(of_month, key=lambda d: spent[d]) if of_month else min(date(year, chosen_month, 1), last_drawn)
    gone = {d: v for d, v in spent.items() if d <= seen}             # the days ahead are drawn, but they have not been spent yet
    if not gone:
        gone, seen = spent, last_drawn
    none = (seen - first).days + 1 - len(gone)
    peak = max(gone, key=lambda d: gone[d])
    quiet, quiet_from = longest_quiet_run(set(gone), first, seen)
    run, run_from = longest_spending_run(set(gone), first, seen)
    runs = [{'title': title, 'text': _('From %(day)s') % {'day': b.day_name(since, 'j F')}, 'amount': ngettext('%(n)s day', '%(n)s days', n) % {'n': b.number(n)}}
            for title, n, since in ((_('Longest stretch with none'), quiet, quiet_from), (_('Longest run of spending'), run, run_from)) if n >= 2]
    sentinel = date(1900, 1, 1)
    return {'year': b.number(year), 'months': months, 'details': details, 'chosen': chosen.isoformat(), 'figure': b.number(none), 'unit': ngettext('day with no spending', 'days with no spending', none),
            'lead': say(ngettext('You spent on %(days)s day. The costliest was %(day)s, at %(amount)s.', 'You spent on %(days)s days. The costliest was %(day)s, at %(amount)s.', len(gone)),
                        days=strong(b.number(len(gone))), day=strong(b.day_name(peak, 'j F')), amount=strong(money.full(spent[peak]))),
            'weekdays': [b.day_name(date(2024, 1, 1) + timedelta(days=i), 'D') for i in range(7)], 'runs': [b.head(_('Runs')), b.rows(runs)] if runs else [],
            'link': page.links.transactions(sentinel, sentinel, (EXPENSE,)), 'sentinel': sentinel.isoformat()}


def build(page, year: int) -> dict:
    key = (f'analytics_year:{page.user.id}:{_version(page.user.id)}:{year}:{page.period.end}:{translation.get_language()}:{page.money.symbol}:{page.today}:'
           f'{sorted(page.categories)}:{sorted(page.account_ids)}')
    from hashlib import md5
    key, ttl = 'analytics_year:' + md5(key.encode()).hexdigest(), cache_seconds()
    data = cache.get(key) if ttl else None
    if data is None:
        data = _work_out(page, year)
        if ttl:
            cache.set(key, data, ttl)
    return data

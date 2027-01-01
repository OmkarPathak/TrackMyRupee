"""What the Analytics page shows on a phone: one figure with one line about it, one chart, and short lists.

The cards of a larger screen stay in the page and become the screens behind "Look closer", so a phone loses nothing.
Everything here is built from the same facts as those cards, so a phone and a computer never disagree. The charts are
plain HTML and SVG worked out here: nothing has to be drawn before the page can be read.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from ..utils import translate_digits
from .common import Page
from .facts import load_facts
from .links import CAPITAL_EVENT, EXPENSE, LOAN
from .money import change, percent
from .periods import buckets

ZERO = Decimal('0')
MONTHS = 6
TOP_ROWS = 5
SHEET_ROWS = 3
NAMED_BARS = 7               # with more bars than this, only the tallest and the last one carry their amount


# ── The months around the chosen one ───────────────────────────────

def shift_months(day: date, months: int) -> date:
    """The same day some months away (the 31st becomes the last day of a shorter month)."""
    index = day.year * 12 + day.month - 1 + months
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def month_windows(page: Page) -> list[tuple[date, date, bool]]:
    """(first day, last day, chosen) for six months in a row, when the chosen period is a month (or a salary cycle).

    They end today while the chosen month is one of the last six, so moving back a month does not hide the way forward.
    Empty for a period that is not about a month long."""
    period = page.period
    span = ((period.full_end or period.end) - period.start).days + 1
    if not 27 <= span <= 32:
        return []
    ahead = 0
    while ahead < MONTHS - 1 and shift_months(period.start, ahead + 1) <= page.today:
        ahead += 1
    out = []
    for step in range(ahead - MONTHS + 1, ahead + 1):
        first = shift_months(period.start, step)
        last = shift_months(period.start, step + 1) - timedelta(days=1)
        out.append((period.start, period.end, True) if step == 0 else (first, min(last, page.today), False))
    return out


def month_facts(page: Page, windows):
    """The facts for those months (one more read, and only when a month is chosen)."""
    if not windows:
        return page.facts
    return load_facts(page.user, windows[0][0], windows[-1][1], categories=page.categories, account_ids=page.account_ids,
                      include_capital_events=page.include_capital_events)


def _month_name(first: date, long: bool = False) -> str:
    if first.day != 1:                                                       # a salary cycle is named by the day it starts
        return translate_digits(date_format(first, 'j M'))
    return translate_digits(date_format(first, 'F Y' if long else 'M'))


def _period_query(page: Page, first: date, last: date) -> str:
    """The address of this tab for another month, with the filters kept."""
    from ..periods import resolve_period
    query = page.request.GET.copy()
    for key in ('time_period', 'start_date', 'end_date', 'year', 'month'):
        query.pop(key, None)
    for name in ('this_month', 'last_month'):
        if resolve_period(user=page.user, time_period=name, today=page.today).start == first:
            query['time_period'] = name
            return '?' + query.urlencode()
    query['time_period'], query['start_date'], query['end_date'] = 'custom', first.isoformat(), last.isoformat()
    return '?' + query.urlencode()


# ── Charts ─────────────────────────────────────────────────────────

def _bars(page: Page, items: list[dict]) -> list[dict]:
    """Bars up from a line, and below it when there are negative ones. ``items`` hold label, value, href, on."""
    if not any(item['value'] for item in items):
        return []
    top = max([item['value'] for item in items] + [ZERO])
    bottom = min([item['value'] for item in items] + [ZERO])
    largest = max(top, -bottom)
    peak = max(range(len(items)), key=lambda i: abs(items[i]['value']))
    for i, item in enumerate(items):
        item['size'] = round(float(abs(item['value']) / largest * 100), 1)
        item['below'] = item['value'] < 0
        shown = round(item['value'], -3) if len(items) > MONTHS and abs(item['value']) >= 1000 else item['value']
        item['text'] = page.money.short(shown) if len(items) <= NAMED_BARS or i in (peak, len(items) - 1) else ''
        item['full'] = page.money.full(item.pop('value'))
    return items


def line_path(values: list, low, high, count: int) -> dict:
    """An SVG line through ``values`` in a 100 by 100 box (stretched to its place by the page), and the area under it."""
    span = float(high - low) or 1.0
    step = 100 / max(count - 1, 1)
    points = [(round(i * step, 2), round(100 - (float(v) - float(low)) / span * 100, 2)) for i, v in enumerate(values)]
    path = 'M' + ' L'.join(f'{x},{y}' for x, y in points)
    return {'line': path, 'area': f'{path} L{points[-1][0]},100 L{points[0][0]},100 Z', 'end_x': points[-1][0],
            'end_y': points[-1][1], 'points': points}


def _delta_line(page: Page) -> dict | None:
    now, before = page.summary, page.compare
    pct, direction = change(now.spending, before.spending) if before is not None else (None, 'flat')
    compare = page.compare_name()
    if pct is None or not compare:
        return None
    if abs(pct) < Decimal('0.5'):
        return {'tone': 'flat', 'strong': '', 'text': _('about the same as %(compare)s') % {'compare': compare}}
    if pct >= 1000:                                      # next to nothing was spent then: 2330% would say little
        return {'tone': 'bad', 'arrow': 'up', 'strong': '', 'text': _('far more than %(compare)s') % {'compare': compare}}
    return {'tone': 'good' if direction == 'down' else 'bad', 'arrow': direction, 'strong': percent(abs(pct)),
            'text': (_('less than %(compare)s') if direction == 'down' else _('more than %(compare)s')) % {'compare': compare}}


def loan_note(page: Page) -> str:
    """How much of what was spent is the cost of loans: it has no category, so it is said under the figure."""
    savings = page.summary.savings
    if savings.count_loan_payments:
        paid = savings.loan_interest + savings.debt_repaid
        return _('Includes %(amount)s of loan payments') % {'amount': page.money.full(paid)} if paid >= 1 else ''
    return _('Includes %(amount)s loan interest') % {'amount': page.money.full(savings.loan_interest)} if savings.loan_interest >= 1 else ''


# ── Spending ───────────────────────────────────────────────────────

def _spending_bars(page: Page) -> dict:
    windows = month_windows(page)
    if windows:
        facts = month_facts(page, windows)
        items = [{'label': _month_name(first), 'value': facts.summarize(first, last).spending, 'on': chosen,
                  'href': '' if chosen else _period_query(page, first, last), 'moves': True} for first, last, chosen in windows]
        return {'bars': _bars(page, items), 'moves': True}
    items = [{'label': page.bucket_label(b), 'value': page.facts.summarize(b.start, b.end).spending, 'on': False,
              'href': page.link_for(b, (EXPENSE, LOAN, CAPITAL_EVENT))} for b in page.bucket_list()]
    if len(items) < 2:
        return {'bars': [], 'moves': False}
    bars = _bars(page, items)
    if bars:
        max(bars, key=lambda b: b['size'])['on'] = True
        keep = max(1, -(-len(bars) // NAMED_BARS))                       # a label under every bar only while they fit
        for i, item in enumerate(bars):
            item['name'] = item['label'] if i % keep == 0 else ''
    return {'bars': bars, 'moves': False}


def _latest_entries(page: Page, names: list[str]) -> dict[str, dict]:
    """The last few expenses of each of some categories in the period, and how many there are, in one query."""
    from django.db.models import Count, F, Window
    from django.db.models.functions import RowNumber

    from ..models import Expense
    from ..refunds import NET_EXPENSE
    if not names:
        return {}
    rows = Expense.objects.filter(user=page.user, date__range=page.period.range, category__in=names)
    if page.account_ids:
        rows = rows.filter(account_id__in=page.account_ids)
    rows = rows.annotate(
        place=Window(RowNumber(), partition_by=F('category'), order_by=[F('date').desc(), F('id').desc()]),
        n=Window(Count('id'), partition_by=F('category')), cost=NET_EXPENSE).filter(place__lte=SHEET_ROWS).order_by('-date', '-id')
    out: dict[str, dict] = {}
    for row in rows.values('category', 'description', 'date', 'cost', 'n'):
        entry = out.setdefault(row['category'], {'rows': [], 'count': row['n']})
        entry['rows'].append({'title': row['description'] or row['category'], 'amount': page.money.full(row['cost']),
                              'date': translate_digits(date_format(row['date'], 'j M'))})
    return out


def _limits(page: Page) -> dict[str, Decimal]:
    from ..budget_resolver import effective_limits_range_by_name
    from ..budgets import has_limit
    month = page.today.replace(day=1)
    return {name: limit for name, limit in (effective_limits_range_by_name(page.user, month, month).get(month) or {}).items()
            if has_limit(limit)}


def _categories(page: Page) -> list[dict]:
    """Every category with spending, biggest first. The first few also hold what their sheet shows."""
    from urllib.parse import urlencode
    now, before = page.summary, page.compare
    start, end = page.period.range
    ranked = sorted(((k, v) for k, v in now.categories.items() if v > 0), key=lambda item: item[1], reverse=True)
    total = now.spending if now.spending > 0 else Decimal(1)
    biggest = ranked[0][1] if ranked else Decimal(1)
    raw = {key: page.facts.names.get(key, key) for key, _amount in ranked}
    entries = _latest_entries(page, [raw[key] for key, _amount in ranked])
    limits = _limits(page) if ranked else {}
    rows = []
    for key, amount in ranked:
        pct, direction = change(amount, before.categories.get(key, ZERO)) if before is not None else (None, 'flat')
        found = entries.get(raw[key], {'rows': [], 'count': 0})
        rows.append({
            'name': page.category_name(key), 'raw': raw[key], 'amount': page.money.full(amount),
            'share': percent(amount / total * 100), 'width': round(float(amount / biggest * 100), 1),
            'delta': ((_('%(pct)s less than %(compare)s') if direction == 'down' else _('%(pct)s more than %(compare)s'))
                      % {'pct': percent(abs(pct)), 'compare': page.compare_name()}) if pct is not None and abs(pct) >= 1 and pct < 1000 else '',
            'entries': found['rows'], 'count': found['count'], 'limit': page.money.full(limits[key]) if key in limits else '',
            'limit_href': reverse('budget') + '?' + urlencode({'search': raw[key]}),
            'href': page.links.transactions(start, end, (EXPENSE, CAPITAL_EVENT), category=raw[key])})
    rest = now.spending - sum((amount for _key, amount in ranked), ZERO)
    if rest >= Decimal('0.5'):
        rows.append({'name': _('Loan interest'), 'icon': 'bi-bank', 'amount': page.money.full(rest), 'share': percent(rest / total * 100),
                     'width': round(min(float(rest / biggest * 100), 100.0), 1), 'href': page.links.transactions(start, end, (LOAN,)), 'loan': True})
    return rows


def _changes(page: Page) -> dict | None:
    """The category that grew most and the one that shrank most, each with what it was and what it is."""
    now, before = page.summary, page.compare
    if before is None or before.spending <= 0:
        return None
    start, end = page.period.range
    moves = [(key, now.categories.get(key, ZERO) - before.categories.get(key, ZERO)) for key in sorted(set(now.categories) | set(before.categories))]
    rows = []
    for key, diff in (max(moves, key=lambda m: m[1], default=('', ZERO)), min(moves, key=lambda m: m[1], default=('', ZERO))):
        if abs(diff) < 1 or (rows and key == rows[0]['key']):
            continue
        rows.append({'key': key, 'name': page.category_name(key), 'up': diff > 0, 'diff': ('+' if diff > 0 else '−') + page.money.full(abs(diff)),
                     'text': _('%(before)s to %(now)s') % {'before': page.money.full(before.categories.get(key, ZERO)),
                                                            'now': page.money.full(now.categories.get(key, ZERO))},
                     'href': page.links.transactions(start, end, (EXPENSE, CAPITAL_EVENT), category=page.facts.names.get(key, key))})
    return {'rows': rows, 'since': page.compare_name()} if rows else None


def _expense_rows(page: Page):
    """The period's expenses, with the toolbar's filters."""
    from ..models import Expense
    rows = Expense.objects.filter(user=page.user, date__range=page.period.range)
    if page.categories:
        rows = rows.filter(category__in=page.categories)
    if page.account_ids:
        rows = rows.filter(account_id__in=page.account_ids)
    return rows


def _share_rows(page: Page, pairs) -> list[dict]:
    """[(name, amount, icon)] as rows with their share, biggest first."""
    pairs = sorted((p for p in pairs if p[1] > 0), key=lambda p: p[1], reverse=True)
    total = sum((p[1] for p in pairs), ZERO)
    return [{'name': name, 'icon': icon, 'amount': page.money.full(amount), 'share': percent(amount / total * 100),
             'width': round(float(amount / pairs[0][1] * 100), 1)} for name, amount, icon in pairs]


PAYMENT_ICONS = {'Cash': 'bi-cash', 'UPI': 'bi-phone', 'NetBanking': 'bi-bank'}


def _payment_methods(page: Page) -> list[dict]:
    """How the period's expenses were paid (the Dashboard's Payment Method card)."""
    from ..refunds import net_sum
    found = _expense_rows(page).order_by().values('payment_method').annotate(total=net_sum())
    return _share_rows(page, [(_(r['payment_method']) if r['payment_method'] else _('Not set'), r['total'] or ZERO,
                               PAYMENT_ICONS.get(r['payment_method'], 'bi-credit-card')) for r in found])


def _planned(page: Page) -> dict | None:
    """Spending that matches a subscription or bill against everything else (the Dashboard's Spend Ratio)."""
    from django.db.models import Q

    from ..models import RecurringTransaction
    from ..refunds import net_sum
    match = Q(description__icontains='(recurring)')
    for text in RecurringTransaction.objects.filter(user=page.user, is_active=True, transaction_type='EXPENSE').values_list('description', flat=True):
        if text and text.strip():
            match |= Q(description__iexact=text.strip())
    sums = _expense_rows(page).aggregate(planned=net_sum(filter=match), other=net_sum(filter=~match))
    planned, other = sums['planned'] or ZERO, sums['other'] or ZERO
    if planned + other <= 0:
        return None
    return {'rows': _share_rows(page, [(_('Planned'), planned, 'bi-calendar-check'), (_('Unplanned'), other, 'bi-lightning-charge')]),
            'unplanned': percent(max(other, ZERO) / (planned + other) * 100)}


def _next_months(page: Page) -> dict | None:
    """The Dashboard's Expense Projection: the average of the full months before this one (over the last six), for three months."""
    from django.db.models.functions import TruncMonth

    from ..models import Expense
    from ..refunds import net_sum
    this_month = page.today.replace(day=1)
    first = shift_months(this_month, 1 - MONTHS)
    rows = {r['m']: r['total'] or ZERO for r in Expense.objects.filter(user=page.user, date__gte=first, date__lt=this_month)
            .order_by().annotate(m=TruncMonth('date')).values('m').annotate(total=net_sum())}
    past = [(shift_months(first, i), rows.get(shift_months(first, i), ZERO)) for i in range(MONTHS - 1)]
    basis = [amount for _month, amount in past if amount > 100]
    if not basis:
        return None
    average = sum(basis, ZERO) / len(basis)
    ahead = [(shift_months(this_month, i), average) for i in (1, 2, 3)]
    items = [{'label': _month_name(m), 'value': v, 'on': False, 'href': ''} for m, v in past]
    items += [{'label': _month_name(m), 'value': v, 'on': True, 'href': ''} for m, v in ahead]
    bars = _bars(page, items)
    return {'average': page.money.full(average), 'bars': bars, 'months': len(basis)}


def _look(key: str, icon: str, title: str, text: str) -> dict:
    return {'key': key, 'icon': icon, 'title': title, 'text': text}


def spending(page: Page, built: dict) -> dict:
    """``built`` is the finished Spending tab of a larger screen."""
    if not built['has_spending']:
        return {}
    categories = _categories(page)
    payment, planned, ahead = _payment_methods(page), _planned(page), _next_months(page)
    by = {'day': _('Day by day'), 'week': _('Week by week'), 'month': _('Month by month')}.get(page.period.granularity, _('Quarter by quarter'))
    look = []
    weekdays = built['weekdays']
    if weekdays:
        look.append(_look('weekdays', 'bi-calendar-week', _('Days of the week'), _('%(day)s costs the most') % {
            'day': next(d['full'] for d in weekdays['days'] if d['peak'])}))
    peak = next((t for t in built['tiles'] if t['key'] == 'peak'), None)
    if page.period.days > 1:
        look.append(_look('over-time', 'bi-graph-up', by, _('%(amount)s on %(day)s was the peak') % {'amount': peak['value'], 'day': peak['delta']} if peak else ''))
    changes = _changes(page)
    more_changes = bool(built['changes'] or built['rising'] or built['trend']['series'])
    if more_changes and not changes:                                     # (with something to say it has its own section)
        look.append(_look('changes', 'bi-bar-chart-steps', _('Biggest categories over time'), ''))
    if payment:
        look.append(_look('payment', 'bi-credit-card', _('Payment methods'), f"{payment[0]['name']}, {payment[0]['share']}"))
    if planned:
        look.append(_look('planned', 'bi-calendar-check', _('Planned and unplanned'), _('%(pct)s was not a bill or subscription') % {'pct': planned['unplanned']}))
    budget = built['budget']
    if budget:
        over = budget.get('over', 0)
        text = (_('No limits set yet') if budget.get('none_set') else
                ngettext('%(n)s over its limit', '%(n)s over their limits', over) % {'n': translate_digits(str(over))} if over else _('All within limits'))
        look.append(_look('budget', 'bi-speedometer2', _('Budget against actual'), text))
    look.append(_look('year', 'bi-calendar3', _('Your year, day by day'), _('A square for every day')))
    if ahead:
        look.append(_look('next', 'bi-binoculars', _('Next three months'), _('About %(amount)s a month') % {'amount': ahead['average']}))
    return {
        'amount': page.money.full(page.summary.spending), 'delta': _delta_line(page),
        'per_day': _('%(amount)s a day') % {'amount': page.money.full(page.summary.spending / max(page.period.days, 1))} if page.period.days > 1 else '',
        'loan_note': loan_note(page), 'chart': _spending_bars(page), 'categories': categories, 'top': categories[:TOP_ROWS],
        'changes': changes, 'more_changes': more_changes,
        'payment': payment, 'planned': planned, 'next': ahead, 'look': look,
    }


# ── Cashflow ───────────────────────────────────────────────────────

HEALTH_ICONS = ('bi-piggy-bank', 'bi-graph-down', 'bi-umbrella', 'bi-calendar-check', 'bi-bank')


def _kept_bars(page: Page) -> list[dict]:
    windows = month_windows(page)
    if windows:
        facts = month_facts(page, windows)
        months = [(_month_name(first), facts.summarize(first, last), chosen, '' if chosen else _period_query(page, first, last))
                  for first, last, chosen in windows]
    else:
        spans = buckets(*page.period.range, 'month')[-12:]
        last = len(spans) - 1
        months = [(page.month_label(b), page.facts.summarize(b.start, b.end), i == last, page.link_for(b)) for i, b in enumerate(spans)]
    while months and not (months[0][1].income or months[0][1].spending):        # months before the first entry say nothing
        months.pop(0)
    if len(months) < 2:
        return []
    return _bars(page, [{'label': label, 'value': s.saved, 'on': on, 'href': href} for label, s, on, href in months])


def _flow_line(page: Page) -> dict | None:
    """One sentence about what was invested against what was kept."""
    now, money = page.summary, page.money
    if now.invested <= 0:
        return None
    if now.saved <= 0:
        return {'before': _('You spent what came in, so'), 'amount': money.full(now.invested), 'after': _('of investing came from savings you already had.')}
    if now.invested > now.saved:
        return {'before': _('You invested more than you kept, so'), 'amount': money.full(now.invested - now.saved), 'after': _('came from savings you already had.')}
    return {'before': _('After investing,'), 'amount': money.full(now.saved - now.invested), 'after': _('stayed in your accounts.')}


def cashflow(page: Page, built: dict) -> dict:
    if not built['has_flow']:
        return {}
    now, money = page.summary, page.money
    largest = max(now.income, now.spending, now.invested, Decimal(1))
    start, end = page.period.range
    tiles = {t['key']: t for t in built['tiles']}
    flows = [{'name': name, 'amount': money.full(value), 'tone': tone, 'width': round(float(max(value, ZERO) / largest * 100), 1), 'href': href}
             for name, value, tone, href in (
                 (_('Came in'), now.income, 'income', tiles['income']['href']),
                 (_('Spent'), now.spending, 'spend', tiles['spending']['href']),
                 (_('Invested'), now.invested, 'invest', tiles['invested']['href']))]
    look = []
    sources = built['sources']
    if sources:
        names = [row['name'] for row in sources['rows']]
        look.append(_look('income', 'bi-wallet2', _('Where your income comes from'), _('%(a)s and %(b)s') % {'a': names[0], 'b': names[1]}))
    look.append(_look('map', 'bi-diagram-3', _('The full money map'), _('Every rupee, in to out')))
    if built['rate_months']:
        look.append(_look('rate', 'bi-piggy-bank', _('Savings rate, month by month'), _('%(rate)s over the whole period') % {'rate': built['rate_months']['overall_text']}))
    look.append(_look('compare', 'bi-arrow-left-right', built['comparison']['title'], ''))
    rate = now.saved / now.income * 100 if now.income > 0 else None
    return {
        'amount': money.full(now.saved), 'good': now.saved >= 0,
        'share': percent(rate) if rate is not None and rate >= 0 else '',
        'note': '' if now.saved >= 0 else _('You spent more than came in'),
        'loan_note': loan_note(page), 'flows': flows, 'line': _flow_line(page), 'kept': _kept_bars(page),
        'health': [dict(row, icon=icon) for row, icon in zip(built['health'], HEALTH_ICONS) if row['tone'] != 'none'],
        'look': look, 'href': page.links.transactions(start, end),
    }


# ── Net worth ──────────────────────────────────────────────────────

def _worth_line(page: Page, points, history_from: date | None) -> dict | None:
    """Net worth as a line, its highest, lowest and last point named. A period too short to draw shows the last six months."""
    from .networth import net_worth_points
    if len(points) < 3:
        ends = [shift_months(page.period.end.replace(day=1), -i) - timedelta(days=1) for i in range(MONTHS - 2, -1, -1)] + [page.period.end]
        if history_from:
            ends = [d for d in ends if d >= history_from]
        points = net_worth_points(page.user, ends, page.today)
    while len(points) > 1 and points[0].total == 0:                      # before the first account there was nothing to draw
        points = points[1:]
    if len(points) < 2:
        return None
    totals = [p.total for p in points]
    low, high = min(totals), max(totals)
    path = line_path(totals, low, high, len(points))
    last = len(points) - 1
    named = {totals.index(high), totals.index(low), last} if high != low else {last}
    marks = []
    for i in sorted(named):
        x, y = path['points'][i]
        marks.append({'x': x, 'y': y, 'text': page.money.compact(totals[i]), 'last': i == last, 'under': totals[i] == low and high != low,
                      'edge': 'start' if x < 12 else 'end' if x > 88 else ''})
    near = [m for m in marks if not m['last'] and 100 - m['x'] < 22 and m['under'] == marks[-1]['under']]
    for m in near:                                                       # its amount would run into the last one's
        m['text'] = ''
    short = (points[-1].day - points[0].day).days <= 62
    return {**path, 'marks': marks, 'first': translate_digits(date_format(points[0].day, 'j M' if short else 'M Y')),
            'last': translate_digits(date_format(points[-1].day, 'j M' if short else 'M Y'))}


def net_worth(page: Page, built: dict, points, change_amount, history_from: date | None) -> dict:
    from ..account_types import ACCOUNT_TYPES
    from .networth import group_labels
    if not built['has_data']:
        return {}
    last, money = points[-1], page.money
    types = {'cash': ('Cash & Bank',), 'fixed': ('Fixed-Income',), 'invest': ('Investments',), 'property': ('Physical Assets', 'Insurance'),
             'loans': ('Long-Term Loans',), 'cards': ('Short-Term Credit',)}

    def accounts(key):
        return page.links.accounts([code for name, choices in ACCOUNT_TYPES if name in types.get(key, ()) for code, _label in choices])

    labels = group_labels()
    total = sum(last.held.values(), ZERO)
    own = [{'key': key, 'name': labels[key], 'amount': money.compact(value), 'share': percent(value / total * 100),
            'width': round(float(value / total * 100), 2), 'href': accounts(key)}
           for key, value in sorted(last.held.items(), key=lambda item: item[1], reverse=True) if value >= 1]
    owe = [{'name': name, 'text': text, 'icon': icon, 'amount': money.compact(last.owed.get(key, ZERO)), 'href': href}
           for key, name, text, icon, href in (
               ('loans', _('Loans'), _('Still to repay'), 'bi-bank', reverse('loan-list')),
               ('cards', _('Credit cards'), _('Balance to pay'), 'bi-credit-card', accounts('cards'))) if last.owed.get(key, ZERO) >= 1]
    look = [_look('worth', 'bi-graph-up-arrow', _('Net worth over the period'), _('Tap a point to see what changed'))]
    if built['bridge']:
        look.append(_look('bridge', 'bi-signpost-split', _('How it got here'), _('Saved, and changes in value')))
    if built['allocation']:
        look.append(_look('idle', 'bi-hourglass-split', _('Idle and growing money'), _('%(pct)s sits in bank accounts') % {'pct': built['allocation'][0]['share_text']}))
    look.append(_look('mix', 'bi-layers', _("What it's made of"), _('Step by step over the period')))
    moved = abs(change_amount)
    return {
        'amount': money.compact(last.total), 'exact': money.full(last.total),
        'delta': {'tone': 'good' if change_amount > 0 else 'bad', 'arrow': 'up' if change_amount > 0 else 'down', 'strong': money.compact(moved),
                  'text': (_('up since %(day)s') if change_amount > 0 else _('down since %(day)s')) % {
                      'day': translate_digits(date_format(points[0].day, 'j M Y'))}} if moved >= 1 else None,
        'line': _worth_line(page, points, history_from), 'own': own, 'owe': owe, 'debt_screen': bool(built['debt']), 'look': look,
    }

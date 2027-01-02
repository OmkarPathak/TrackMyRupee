"""The Spending tab: income against spending, where it went, how it adds up, and what is growing."""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from ..budgets import daily_spend_in, normalize_category
from ..savings import status_for_rate
from ..utils import translate_digits
from .common import Page
from .links import CAPITAL_EVENT, EXPENSE, LOAN, SPENDING_TYPES
from .money import change, percent
from .periods import sample

ZERO = Decimal('0')
TOP_CATEGORIES = 6
TOP_TREND = 5
CUMULATIVE_POINTS = 120


def _delta(current, previous, higher_is_good: bool):
    pct, direction = change(current, previous)
    if pct is None:
        return {'text': '', 'tone': 'flat'}
    arrow = '▲' if direction == 'up' else '▼' if direction == 'down' else '•'
    tone = 'flat' if direction == 'flat' else ('good' if (direction == 'up') == higher_is_good else 'bad')
    return {'text': f'{arrow} {percent(abs(pct))}', 'tone': tone}


def in_out_chart(page: Page) -> dict:
    """Income and spending per bar. Income lands in lumps (a monthly salary), so short bars show spending only."""
    lumpy = page.period.granularity in ('day', 'week')
    labels, income, spending, tips = [], [], [], []
    money, cta = page.money, _('View transactions')
    for bucket in page.bucket_list():
        s = page.facts.summarize(bucket.start, bucket.end)
        labels.append(page.bucket_label(bucket))
        income.append(float(s.income))
        spending.append(float(s.spending))
        lines = [{'k': _('Spending'), 'v': money.full(s.spending), 'c': 'spend'}]
        if not lumpy:
            lines = [{'k': _('Income'), 'v': money.full(s.income), 'c': 'income'}, lines[0],
                     {'k': _('Kept'), 'v': money.full(s.saved), 'c': 'muted'}]
        tips.append({'title': page.bucket_label(bucket, long=True), 'lines': lines, 'cta': cta,
                     'href': page.link_for(bucket)})
    return {'labels': labels, 'income': None if lumpy else income, 'spending': spending, 'tips': tips,
            'granularity': page.period.granularity}


def category_rows(page: Page) -> list[dict]:
    """Top categories by spending, each with its share, its change against the comparison, and a link."""
    now, before = page.summary, page.compare
    ranked = sorted(now.categories.items(), key=lambda item: item[1], reverse=True)
    start, end = page.period.range
    # Loan interest (or the whole payment, when the person counts it) is spending too, though it has no category: it
    # gets a row of its own so the rows add up to the Spending figure above them.
    loan = now.spending - sum((amount for _key, amount in ranked), ZERO)
    total = sum((amount for _key, amount in ranked), ZERO) + max(loan, ZERO) or Decimal(1)
    rows = []
    for key, amount in ranked[:TOP_CATEGORIES]:
        delta = _delta(amount, before.categories.get(key, ZERO) if before else None, False) if before else \
            {'text': '', 'tone': 'flat'}
        name = page.category_name(key)
        rows.append({'name': name, 'amount': page.money.full(amount), 'share': float(amount / total * 100),
                     'share_text': percent(amount / total * 100), 'delta': delta,
                     'slot': len(rows) if len(rows) < TOP_TREND else None,      # the colour its line has in the trend chart
                     'href': page.links.transactions(start, end, (EXPENSE, CAPITAL_EVENT),
                                                     category=page.facts.names.get(key, key))})
    rest = sum((amount for _key, amount in ranked[TOP_CATEGORIES:]), ZERO)
    if rest > 0:
        rows.append({'name': _('Everything else'), 'amount': page.money.full(rest), 'share': float(rest / total * 100),
                     'share_text': percent(rest / total * 100), 'delta': {'text': '', 'tone': 'flat'},
                     'href': page.links.transactions(start, end, (EXPENSE, CAPITAL_EVENT)), 'rest': True})
    if loan > Decimal('0.5'):
        rows.append({'name': _('Loan payments') if now.savings.count_loan_payments else _('Loan interest'),
                     'amount': page.money.full(loan), 'share': float(loan / total * 100),
                     'share_text': percent(loan / total * 100), 'delta': {'text': '', 'tone': 'flat'},
                     'href': page.links.transactions(start, end, (LOAN,)), 'rest': True})
    biggest = max((row['share'] for row in rows), default=0) or 1
    for row in rows:
        row['width'] = row['share'] / biggest * 100
    return rows


def cumulative_chart(page: Page) -> dict:
    """Spending adding up day by day, against the comparison period lined up by day (and the budget's pace)."""
    period, facts, money = page.period, page.facts, page.money

    def running(values):
        total, out = ZERO, []
        for value in values:
            total += value
            out.append(total)
        return out

    days = [period.start + timedelta(days=i) for i in range(period.days)]
    current = running(facts.daily_spending(period.start, period.end))
    previous = running(facts.daily_spending(*period.compare)) if period.compare else []
    if previous and previous[-1] == 0:
        previous = []                              # nothing was spent then, so there is nothing to compare with
    budget = _budget(page) if period.key == 'this_month' else None
    budget_total = Decimal(str(budget['total'] or 0)) if budget else ZERO
    pace = _budget_pace(page, budget_total) if budget_total > 0 else []
    # The budget is only about categories with a limit. When there is spending outside them, a second line shows the
    # part that counts, so the pace line is compared with like. (A category or account filter narrows the spending
    # already, so no such split is offered then.)
    counted, split = [], None
    if pace and not (page.categories or page.account_ids) and (budget['unbudgeted_spent'] or 0) >= 1:
        keys = {normalize_category(row['name']) for row in budget['categories'] if row['limit'] is not None}
        counted = running(daily_spend_in(page.user, period.start, period.end, keys))
        split = {'counted': money.full(Decimal(str(budget['spent']))),
                 'outside': money.full(Decimal(str(budget['unbudgeted_spent'])))}

    picked = sample(list(range(len(days))), CUMULATIVE_POINTS)
    cta, tips = _('View transactions'), []
    for i in picked:
        lines = [{'k': _('Spent so far'), 'v': money.full(current[i]), 'c': 'income'}]
        if i < len(previous):
            lines.append({'k': _('Comparison'), 'v': money.full(previous[i]), 'c': 'muted'})
        if i < len(counted):
            lines.append({'k': _('Counted in budget'), 'v': money.full(counted[i]), 'c': 'budget'})
        if i < len(pace):
            lines.append({'k': _('Budget pace'), 'v': money.full(pace[i]), 'c': 'budget'})
        tips.append({'title': page.range_text(days[i], days[i]), 'lines': lines, 'cta': cta,
                     'href': page.links.transactions(days[i], days[i])})

    def pick(series):
        return [float(series[i]) if i < len(series) else None for i in picked]

    gap = None
    if current and previous:
        at = min(len(current), len(previous)) - 1
        if previous[at] > 0:                       # nothing to say against a comparison with no spending in it
            gap = current[at] - previous[at]
    return {'labels': [translate_digits(date_format(days[i], 'j M')) for i in picked],
            'current': pick(current), 'compare': pick(previous) if previous else None,
            'budget': pick(pace) if pace else None, 'budget_total': money.full(budget_total) if pace else '',
            'counted': pick(counted) if counted else None, 'split': split,
            'tips': tips,
            'spent': money.full(current[-1] if current else 0), 'days': period.days,
            'gap': {'amount': money.full(abs(gap)), 'less': gap <= 0} if gap is not None else None}


def _budget(page: Page) -> dict:
    """This budget month as the Budget page has it: for someone with a salary day, the month the cycle belongs to
    (which is not the month its first day falls in)."""
    from ..budget_cycle import current_budget_month
    from ..budget_page import build_budget_page

    return build_budget_page(page.user, current_budget_month(page.user, page.today), page.today)


def _budget_pace(page: Page, budget: Decimal) -> list[Decimal]:
    """The budget spread evenly over the days of the cycle, as a running total."""
    full_days = page.period.full_days
    return [budget / full_days * (i + 1) for i in range(page.period.days)]


def top_category_chart(page: Page) -> dict:
    """The biggest categories, bar by bar, to show what is rising."""
    top = sorted(page.summary.categories.items(), key=lambda item: item[1], reverse=True)[:TOP_TREND]
    keys = [key for key, _amount in top]
    buckets = page.bucket_list()
    series = [[float(page.facts.category_series(b.start, b.end, key)) for b in buckets] for key in keys]
    cta = _('View transactions')
    tips = []
    for i, bucket in enumerate(buckets):
        tips.append({'title': page.bucket_label(bucket, long=True),
                     'lines': [{'k': page.category_name(key), 'v': page.money.full(series[n][i]), 'c': f'cat{n}'}
                               for n, key in enumerate(keys)],
                     'cta': cta, 'href': page.link_for(bucket, (EXPENSE, CAPITAL_EVENT))})
    return {'labels': [page.bucket_label(b) for b in buckets], 'names': [page.category_name(k) for k in keys],
            'series': series, 'tips': tips}


def spend_line(page: Page) -> str:
    """One plain sentence for the top of the Spending tab: what was spent, how that compares, and the biggest part.

    Built from the same figures as the tiles and the category list below it, so the sentence never disagrees
    with them. Nothing is said when there was no spending.
    """
    now, before = page.summary, page.compare
    if not now.spending or now.spending <= 0:
        return ''
    money = page.money
    spent = money.full(now.spending)
    compare = page.compare_name()
    parts = {'spent': spent, 'compare': compare}
    pct, direction = change(now.spending, before.spending) if before is not None else (None, 'flat')
    if pct is None or not compare:
        text = _('You spent %(spent)s in this period.') % parts
    elif abs(pct) < Decimal('0.5'):
        text = _('You spent %(spent)s in this period, about the same as %(compare)s.') % parts
    elif direction == 'down':
        text = _('You spent %(spent)s in this period, %(pct)s less than %(compare)s.') % {**parts, 'pct': percent(abs(pct))}
    elif pct >= 1000:
        # A comparison period with next to nothing in it (a new account) gives a figure like 2330%: say it in words
        text = _('You spent %(spent)s in this period, far more than %(compare)s.') % parts
    else:
        text = _('You spent %(spent)s in this period, %(pct)s more than %(compare)s.') % {**parts, 'pct': percent(abs(pct))}
    ranked = sorted(now.categories.items(), key=lambda item: item[1], reverse=True)
    if len(ranked) >= 2 and ranked[0][1] > 0:
        key, amount = ranked[0]
        text += ' ' + _('%(category)s is the biggest part, at %(amount)s.') % {
            'category': page.category_name(key), 'amount': money.full(amount)}
    return text


CHANGE_ROWS = 3
MIN_WEEKDAY_DAYS = 28            # under a month, a day of the week has too few days behind it to say anything


def headline(page: Page) -> dict:
    """The verdict chip on the top card: the same words as the Dashboard's Financial Health card."""
    if not (page.summary.income or page.summary.spending):
        return {}
    status = status_for_rate(page.summary.rate)
    labels = {'excellent': _('Excellent'), 'good': _('Good'), 'needs_attention': _('Needs attention')}
    return {'status': status, 'label': labels[status]}


def what_changed(page: Page) -> dict | None:
    """The categories that moved most against the comparison period: the ones that grew, and the ones that shrank."""
    now, before = page.summary, page.compare
    if before is None:
        return None
    start, end = page.period.range
    moves = []
    for key in set(now.categories) | set(before.categories):
        diff = now.categories.get(key, ZERO) - before.categories.get(key, ZERO)
        if diff:
            moves.append((key, diff))

    def row(key, diff):
        return {'name': page.category_name(key), 'amount': page.money.full(abs(diff)),
                'href': page.links.transactions(start, end, (EXPENSE, CAPITAL_EVENT), category=page.facts.names.get(key, key))}

    grew = [row(k, d) for k, d in sorted((m for m in moves if m[1] > 0), key=lambda m: m[1], reverse=True)[:CHANGE_ROWS]]
    shrank = [row(k, d) for k, d in sorted((m for m in moves if m[1] < 0), key=lambda m: m[1])[:CHANGE_ROWS]]
    if not grew and not shrank:
        return None
    return {'grew': grew, 'shrank': shrank, 'compare': page.compare_name()}


def weekday_pattern(page: Page) -> dict | None:
    """Spending per day of the week, averaged over the days of the period that fall on it (so a Saturday-heavy
    period does not look like a Saturday habit), and one sentence about the gap between the busiest and quietest."""
    period = page.period
    if period.days < MIN_WEEKDAY_DAYS:
        return None
    spent = page.facts.daily_spending(period.start, period.end)
    totals, counts = [ZERO] * 7, [0] * 7
    for offset, amount in enumerate(spent):
        weekday = (period.start + timedelta(days=offset)).weekday()
        totals[weekday] += amount
        counts[weekday] += 1
    averages = [totals[i] / counts[i] if counts[i] else ZERO for i in range(7)]
    peak, quiet = max(averages), min(a for a in averages if a > 0) if any(a > 0 for a in averages) else ZERO
    if peak <= 0:
        return None
    monday = date(2024, 1, 1)                                        # (a Monday: only used to name the weekdays)
    names = [date_format(monday + timedelta(days=i), 'D') for i in range(7)]
    full = [date_format(monday + timedelta(days=i), 'l') for i in range(7)]
    top = averages.index(peak)
    sentence = _('%(day)s is your most expensive day, at %(amount)s on average.') % {
        'day': full[top], 'amount': page.money.full(peak)}
    if quiet > 0 and peak / quiet >= Decimal('1.3'):
        low = averages.index(quiet)
        sentence = _('%(high)s costs you %(times)s times a %(low)s.') % {
            'high': full[top], 'low': full[low], 'times': translate_digits(f'{float(peak / quiet):.1f}')}
    return {'days': [{'label': names[i], 'full': full[i], 'amount': page.money.full(averages[i]),
                      'height': float(averages[i] / peak * 100), 'peak': i == top} for i in range(7)],
            'sentence': sentence}


def rising_categories(page: Page) -> list[dict]:
    """Categories rising three full months in a row (the rule lives with the other period helpers)."""
    from .wealth import rising_categories as rising
    return rising(page)


BUDGET_ROWS = 6


def budget_vs_actual(page: Page) -> dict | None:
    """Each budgeted category's spending against its limit for the period (the limits of every month the period
    touches, in proportion), worst first, using the Budget page's own status rule.

    None when there is nothing to say: no spending in the period, or an account filter (a budget belongs to a
    category, not to an account, so a narrowed spend would look like a good month). When the person has set no limits
    at all it is ``{'none_set': True}``, so the tab can point them to the Budgets page instead of showing a blank."""
    if page.account_ids or not page.summary.spending:
        return None
    from ..budget_resolver import effective_limits_range_by_name, month_weights_for_range, plan_allowed_categories
    from ..budgets import AT_LIMIT, OVER, budget_status, has_limit
    start, end = page.period.range
    link = reverse('budget')
    weights = month_weights_for_range(start, end)
    if not weights:
        return None
    allowed = {normalize_category(c.name) for c in plan_allowed_categories(page.user)}
    by_month = effective_limits_range_by_name(page.user, weights[0][0], weights[-1][0])
    # A limit is set from some month on, so a long period is judged month by month: only the months that had a limit
    # count, each against that month's limit (prorated for a part month). Judging a year of spending against the two
    # months a limit has existed would call everything over.
    budgeted: dict[str, Decimal] = {}
    used: dict[str, Decimal] = {}
    partial = False
    for month, weight in weights:
        first, last = max(start, month), min(end, date(month.year, month.month, calendar.monthrange(month.year, month.month)[1]))
        month_spend = page.facts.summarize(first, last).categories
        limits = by_month.get(month) or {}
        for name in allowed | set(month_spend):
            limit = limits.get(name) if name in allowed else None
            if has_limit(limit):
                budgeted[name] = budgeted.get(name, ZERO) + Decimal(str(limit)) * Decimal(str(weight))
                used[name] = used.get(name, ZERO) + month_spend.get(name, ZERO)
            elif month_spend.get(name, ZERO) > 0 and name in allowed and name in budgeted:
                partial = True                                  # spent in a month before / after its limit
    if not budgeted:
        return {'none_set': True, 'href': link}
    spent = used
    wanted = set(page.summary.categories) if page.filters_active else set(budgeted)    # a category filter narrows it
    rows = []
    for name, limit in budgeted.items():
        if name not in wanted:
            continue
        amount = spent.get(name, ZERO)
        status = budget_status(amount, limit)
        rows.append({'name': page.category_name(name), 'key': name, 'status': status, 'used': amount, 'limit': limit,
                     'pct': float(amount / limit * 100),
                     'href': page.links.transactions(start, end, (EXPENSE, CAPITAL_EVENT),
                                                     category=page.facts.names.get(name, name))})
    if not rows:
        return None
    rows.sort(key=lambda r: r['pct'], reverse=True)
    over = sum(1 for r in rows if r['status'] == OVER)
    near = sum(1 for r in rows if r['status'] == AT_LIMIT)
    every = [dict(r) for r in rows]                              # (the phone's own page lists them all)
    shown = rows[:BUDGET_ROWS]
    money = page.money
    for r in shown:
        r['text'] = _('%(spent)s of %(limit)s') % {'spent': money.full(r['used']), 'limit': money.full(r['limit'])}
        r['pct_text'] = percent(r['pct'])
        r['width'] = min(r['pct'], 100.0)
        r['tone'] = 'bad' if r['status'] == OVER else 'warn' if r['status'] == AT_LIMIT else 'good'
    return {'rows': shown, 'all': every, 'more': max(0, len(rows) - len(shown)), 'over': over, 'near': near, 'total': len(rows),
            'href': link, 'partial': partial or len(weights) > 1}


def tiles(page: Page) -> list[dict]:
    """The Spending tab's own four figures (income and the savings rate live on the Cashflow tab): what was spent, what
    an ordinary day cost, the biggest category, and the priciest single day.

    That day is one of everyday spending (no loan interest, no big purchase), like the heatmap on the same page."""
    now, before = page.summary, page.compare
    start, end = page.period.range
    money, days = page.money, max(page.period.days, 1)
    per_day = now.spending / days
    prev_days = (page.period.compare[1] - page.period.compare[0]).days + 1 if page.period.compare else 0
    prev_per_day = (before.spending / prev_days) if before is not None and prev_days else None
    daily = page.facts.daily_expenses(start, end)
    peak = max(range(len(daily)), key=lambda i: daily[i]) if daily and max(daily) > 0 else None
    ranked = sorted(now.categories.items(), key=lambda item: item[1], reverse=True)
    top = ranked[0] if ranked else None
    spend_delta = _delta(now.spending, before.spending if before else None, False) if before else {'text': '', 'tone': 'flat'}
    day_delta = _delta(per_day, prev_per_day, False) if prev_per_day is not None else {'text': '', 'tone': 'flat'}
    out = [
        {'key': 'spending', 'label': _('Spending'), 'value': money.full(now.spending), 'delta': spend_delta['text'],
         'delta_class': spend_delta['tone'], 'href': page.links.transactions(start, end, SPENDING_TYPES)},
        {'key': 'per_day', 'label': _('Average per day'), 'value': money.full(per_day), 'delta': day_delta['text'],
         'delta_class': day_delta['tone'], 'href': page.links.transactions(start, end, SPENDING_TYPES),
         'help': _('Spending divided by the days in the period.')},
    ]
    if top:
        out.append({'key': 'top', 'label': _('Biggest category'), 'value': page.category_name(top[0]),
                    'delta': _('%(amount)s · %(pct)s of spending') % {'amount': money.full(top[1]),
                                                                       'pct': percent(top[1] / now.spending * 100 if now.spending else 0)},
                    'delta_class': 'flat', 'name_value': True,
                    'href': page.links.transactions(start, end, (EXPENSE, CAPITAL_EVENT), category=page.facts.names.get(top[0], top[0]))})
    if peak is not None:
        day = start + timedelta(days=peak)
        out.append({'key': 'peak', 'label': _('Priciest day'), 'value': money.full(daily[peak]),
                    'delta': translate_digits(date_format(day, 'j M Y')), 'delta_class': 'flat',
                    'href': page.links.transactions(day, day, (EXPENSE,))})
    return out


def build(page: Page) -> dict:
    from . import phone
    built = {
        'spend_line': spend_line(page),
        'headline': headline(page),
        'changes': what_changed(page),
        'weekdays': weekday_pattern(page),
        'rising': rising_categories(page),
        'budget': budget_vs_actual(page),
        'tiles': tiles(page),
        'counting_loan_payments': page.summary.savings.count_loan_payments,
        'in_out': in_out_chart(page),
        'categories': category_rows(page),
        'cumulative': cumulative_chart(page),
        'trend': top_category_chart(page),
        'has_spending': page.summary.spending > 0,
    }
    built['phone'] = phone.spending(page, built)
    return built

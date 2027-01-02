"""The Spending tab's "Look closer" pages on a phone (the pieces are in blocks.py, the figures in facts.py and spendlog.py)."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from . import blocks as b
from .blocks import say, strong
from .common import Page
from .links import CAPITAL_EVENT, EXPENSE, LOAN, SPENDING_TYPES
from .money import percent
from .spendlog import add_months, last_day, spend_log

ZERO = Decimal('0')
TONES = ('c0', 'c1', 'c2', 'c3')           # the first four of a list have a colour of their own, the rest share a grey
REST = 'c4'
CHANGE_ROWS = 9
LIST_ROWS = 3
MOST_DOTS = 12


# ── Small helpers ──────────────────────────────────────────────────

def whole_month(page: Page) -> bool:
    start, end = page.period.start, page.period.full_end or page.period.end
    return start.day == 1 and end == last_day(start)


def names(page: Page) -> dict:
    """What to call the period and the one before it: months by name, anything else in words."""
    if whole_month(page):
        before = add_months(page.period.start, -1)
        if page.period.compare and page.period.compare[0] == before:
            return {'now': b.day_name(page.period.start, 'F'), 'then': b.day_name(before, 'F'), 'now_short': b.day_name(page.period.start, 'M'),
                    'then_short': b.day_name(before, 'M')}
        now = b.day_name(page.period.start, 'F')
    else:
        now = _('This period')
    return {'now': now, 'then': _('The period before'), 'now_short': _('Now'), 'then_short': _('Before')}


def loan_name(page: Page) -> str:
    return _('Loan payments') if page.summary.savings.count_loan_payments else _('Loan interest')


def parts_of(page: Page, start: date, end: date) -> list[tuple[str, Decimal]]:
    """What was spent between two days, by category, biggest first, with the cost of loans as one of them."""
    found = page.facts.summarize(start, end)
    out = sorted(((page.category_name(k), v) for k, v in found.categories.items() if v > 0), key=lambda p: p[1], reverse=True)
    rest = found.spending - sum((v for v in found.categories.values()), ZERO)
    if rest >= 1:
        out.append((loan_name(page), rest))
        out.sort(key=lambda p: p[1], reverse=True)
    return out


def short_parts(page: Page, parts, most: int = 4) -> list[tuple[str, str, str]]:
    """The first few of those, and how much the others came to."""
    if len(parts) <= most:
        return [(n, page.money.full(v), '') for n, v in parts]
    kept, rest = parts[:most - 1], parts[most - 1:]
    return [(n, page.money.full(v), '') for n, v in kept] + [
        (_('%(n)s more') % {'n': b.number(len(rest))}, page.money.full(sum((v for _n, v in rest), ZERO)), '')]


def day_rows(page: Page, days: list[tuple[date, Decimal]]) -> list[dict]:
    return [{'icon': 'bi-calendar-event', 'title': b.day_name(day), 'text': ', '.join(n for n, _v in parts_of(page, day, day)[:3]),
             'amount': page.money.full(amount), 'href': page.links.transactions(day, day, SPENDING_TYPES)} for day, amount in days]


def _signed(page: Page, value: Decimal) -> str:
    return ('+' if value > 0 else '−' if value < 0 else '') + page.money.full(abs(value))


# ── Where it went ──────────────────────────────────────────────────

def categories(page: Page, rows: list[dict]) -> dict:
    """``rows`` are the ones the tab itself lists (phone._categories), each with its amount and its change as numbers."""
    for i, row in enumerate(rows):
        row['tone'] = TONES[i] if i < len(TONES) else REST
        if page.compare is not None and page.compare.spending > 0:
            diff = row['value'] - row['was']
            row['change'] = _signed(page, diff) if abs(diff) >= 1 else _('No change')
            row['change_tone'] = ('bad' if diff > 0 else 'good') if abs(diff) >= 1 else ''
    total = page.summary.spending
    top = rows[:3]
    lead = say(_('All of it was %(name)s.'), name=strong(rows[0]['name'])) if len(rows) == 1 else say(
        _('%(names)s made up %(pct)s of it.'), names=strong(b.listed([r['name'] for r in top])), pct=strong(percent(sum((r['value'] for r in top), ZERO) / total * 100)))
    rest = sum((r['value'] for r in rows[len(TONES):]), ZERO)
    return b.screen('categories', page.money.full(total), '', lead, [
        b.split([(r['value'], r['tone']) for r in rows[:len(TONES)]] + [(rest, REST)]) if len(rows) > 1 else None,
        b.head(_('Every category'), _('change since %(compare)s') % {'compare': page.compare_name()} if any(r.get('change') for r in rows) else ''),
        {'kind': 'categories', 'items': rows}])


# ── What changed ───────────────────────────────────────────────────

def changes(page: Page, built: dict) -> dict | None:
    log, now, before = spend_log(page), page.summary, page.compare
    start, end = page.period.range
    out, figure, unit, lead = [], '', '', ''
    if before is not None and before.spending > 0:
        moves = [(page.category_name(k), before.categories.get(k, ZERO), now.categories.get(k, ZERO),
                  page.links.transactions(start, end, (EXPENSE, CAPITAL_EVENT), category=page.facts.names.get(k, k)))
                 for k in sorted(set(now.categories) | set(before.categories))]
        loans = [s.spending - sum(s.categories.values(), ZERO) for s in (before, now)]
        moves.append((loan_name(page), *loans, page.links.transactions(start, end, (LOAN,))))
        moves = sorted((m for m in moves if abs(m[2] - m[1]) >= 1), key=lambda m: abs(m[2] - m[1]), reverse=True)
        shown, rest = moves[:CHANGE_ROWS], moves[CHANGE_ROWS:]
        if len(rest) == 1:
            shown, rest = moves, []
        if rest:
            shown.append((_('Everything else'), sum((m[1] for m in rest), ZERO), sum((m[2] for m in rest), ZERO), ''))
        shown.sort(key=lambda m: m[2] - m[1], reverse=True)
        largest = max((abs(m[2] - m[1]) for m in shown), default=Decimal(1)) or Decimal(1)
        # one scale both ways: each side of the axis is as wide as its largest move, and a bar fills its own share of its side
        fell, rose = (max((abs(now_ - was) for _n, was, now_, _h in shown if (now_ > was) == up), default=ZERO) for up in (False, True))
        out.append({'kind': 'moves', 'fell': round(float(fell / largest * 100), 1), 'rose': round(float(rose / largest * 100), 1), 'items': [
                                               {'name': n, 'up': now_ > was, 'width': round(float(abs(now_ - was) / ((rose if now_ > was else fell) or 1) * 100), 1),
                                                'amount': _signed(page, now_ - was), 'text': _('%(before)s to %(now)s') % {
                                                    'before': page.money.full(was), 'now': page.money.full(now_)}, 'href': href}
                                               for n, was, now_, href in shown]} if shown else None)
        diff = now.spending - before.spending
        figure = page.money.full(abs(diff)) if abs(diff) >= 1 else _('The same')
        unit = (_('more') if diff > 0 else _('less')) if abs(diff) >= 1 else ''
        said = []
        if moves:
            fell, rose = min(moves, key=lambda m: m[2] - m[1]), max(moves, key=lambda m: m[2] - m[1])
            for move, counts, text in ((fell, fell[2] < fell[1], _('%(name)s fell the most, from %(before)s to %(now)s.')),
                                       (rose, rose[2] > rose[1], _('%(name)s rose the most, from %(before)s to %(now)s.'))):
                if counts:
                    said.append(say(text, name=strong(move[0]), before=page.money.full(move[1]), now=page.money.full(move[2])))
        lead = b.joined(*said)
    if built['rising']:
        rising = []
        for row in built['rising']:
            months = log.by_category(row.get('raw', ''))
            steady = months[-3] < months[-2] < months[-1]
            rising.append({'title': row['name'], 'text': _('%(before)s to %(now)s') % {'before': page.money.full(months[-3]), 'now': page.money.full(months[-1])} if steady else '',
                           'amount': '+' + row['pct'], 'href': row['href'], 'spark': b.spark(months), 'spark_tone': 'spend'})
        out += [b.head(_('Rising three months in a row')), b.rows(rising),
                b.foot(_('The last six full months. The percentage is the average rise in a month.'))]
    trend = built['trend']
    if trend['series'] and len(trend['labels']) > 2:
        lines, short = list(zip(trend['names'], trend['series'])), page.period.granularity == 'day'
        if short:                                                    # a few weeks, day by day, is spikes: months say more
            lines = [(page.category_name(k), log.by_category(page.facts.names.get(k, k))) for k, v in sorted(now.categories.items(), key=lambda p: p[1], reverse=True)[:len(lines)] if v > 0]
            lines = [(name, values) for name, values in lines if sum(1 for v in values if v) > 1]
        if lines:
            out += [b.head(_('Biggest categories over time'), _('average month') if short else page.range_text(start, end)),
                    b.rows([{'title': name, 'amount': page.money.full(sum(Decimal(str(v)) for v in values) / (len(values) if short else 1)), 'spark': b.spark(values), 'spark_tone': TONES[i] if i < 4 else REST}
                            for i, (name, values) in enumerate(lines)])]
    out = [x for x in out if x]
    if not out:
        return None
    if not figure:
        figure, lead = page.money.full(now.spending), _('There is no earlier period to compare with.')
    return b.screen('changes', figure, unit, lead, out, against=page.compare_dates() if before is not None and before.spending > 0 else '')


# ── Days of the week ───────────────────────────────────────────────

def _weekday_figures(page: Page) -> dict | None:
    """The average of each day of the week, with what goes out once a month (rent, an EMI) set apart: it lands on a different day
    of the week every month, so it says nothing about the day."""
    from .spending import MIN_WEEKDAY_DAYS
    period, log = page.period, spend_log(page)
    if period.days < MIN_WEEKDAY_DAYS or page.summary.spending <= 0:
        return None
    every = page.facts.daily_spending(period.start, period.end)
    ordinary = page.facts.daily_expenses(period.start, period.end)
    fixed_names: list[dict[str, Decimal]] = [{} for _i in range(7)]
    for entry in log.period:
        if log.is_bill(entry):
            ordinary[(entry.day - period.start).days] -= entry.amount
            slot = fixed_names[entry.day.weekday()]
            slot[_(entry.category)] = slot.get(_(entry.category), ZERO) + entry.amount
    counts, habit, whole = [0] * 7, [ZERO] * 7, [ZERO] * 7
    for offset, amount in enumerate(every):
        weekday = (period.start + timedelta(days=offset)).weekday()
        counts[weekday] += 1
        habit[weekday] += max(ordinary[offset], ZERO)
        whole[weekday] += amount
    usual, total = [h / c for h, c in zip(habit, counts)], [w / c for w, c in zip(whole, counts)]
    if not any(usual):                                               # nothing but bills: then the bills are what there is to show
        usual, fixed_names = list(total), [{} for _i in range(7)]
    monday = date(2024, 1, 1)                                        # (a Monday: only used to name the weekdays)
    return {'every': every, 'whole': whole, 'usual': usual, 'total': total, 'fixed': fixed_names, 'top': max(range(7), key=lambda i: usual[i]),
            'names': [b.day_name(monday + timedelta(days=i), 'l') for i in range(7)], 'short': [b.day_name(monday + timedelta(days=i), 'D') for i in range(7)]}


def costliest_weekday(page: Page) -> str:
    found = _weekday_figures(page)
    return found['names'][found['top']] if found else ''


def weekdays(page: Page) -> dict | None:
    found = _weekday_figures(page)
    if not found:
        return None
    period, every, whole, usual, total, fixed_names, top, full = page.period, *(found[k] for k in ('every', 'whole', 'usual', 'total', 'fixed', 'top', 'names'))
    by_day: list[dict[str, Decimal]] = [{} for _i in range(7)]
    for offset, amount in enumerate(every):
        if amount > 0:
            day = period.start + timedelta(days=offset)
            slot = by_day[day.weekday()]
            for name, value in parts_of(page, day, day):
                slot[name] = slot.get(name, ZERO) + value
    first = max(range(7), key=lambda i: total[i])
    columns = []
    for i in range(7):
        apart = total[i] - usual[i]
        shown = [b.part(usual[i])]
        if apart >= 1:
            shown.append(b.part(apart, text=max(fixed_names[i], key=fixed_names[i].get) if fixed_names[i] else loan_name(page), outline=True))
        columns.append({'label': found['short'][i], 'full': page.money.full(total[i]), 'text': page.money.short(total[i]) if total[i] >= 1 else '0', 'parts': shown})
    lead = say(_('is your costliest day, about %(amount)s each time.'), amount=strong(page.money.full(usual[top])))
    if first != top:
        cause = max(fixed_names[first], key=fixed_names[first].get) if fixed_names[first] else loan_name(page)
        lead = b.joined(lead, say(_('%(day)s only looks higher because of %(cause)s.'), day=full[first], cause=cause))
    items = [{'title': full[i], 'amount': page.money.full(whole[i]),
              'lines': short_parts(page, sorted(by_day[i].items(), key=lambda p: p[1], reverse=True), 5) or [(_('Nothing spent'), '', '')]} for i in range(7)]
    days = sorted(((period.start + timedelta(days=i), a) for i, a in enumerate(every) if a > 0), key=lambda d: d[1], reverse=True)[:LIST_ROWS]
    chart = b.bars('weekdays', columns, _('Average spending for each day of the week'), on=top)
    return b.screen('weekdays', full[top], '', lead, [
        chart, b.foot(_('The dashed part is what goes out once a month, such as rent. It is left out when days are compared.')) if any(
            p['outline'] for c in columns for p in c['parts']) else None,
        b.readout('weekdays', items, top), b.head(_('Costliest days')), b.rows(day_rows(page, days))])


# ── Day by day ─────────────────────────────────────────────────────

def over_time(page: Page, built: dict) -> dict | None:
    period, money = page.period, page.money
    if period.days < 2:
        return None
    spans = page.bucket_list()
    amounts = [page.facts.summarize(s.start, s.end).spending for s in spans]
    daily = period.granularity == 'day'
    ranked = sorted(range(len(spans)), key=lambda i: amounts[i], reverse=True)
    top = ranked[0]
    second = amounts[ranked[1]] if len(ranked) > 1 else ZERO
    cap = second * Decimal('1.3') if second > 0 and amounts[top] > second * 2 else amounts[top]
    many = len(spans) > 8
    step = 5 if daily and len(spans) > 12 else max(1, -(-len(spans) // 6))

    def named(i: int) -> bool:
        if not many:
            return True
        if daily:
            near_end = len(spans) - 1 - i < 3 and i != len(spans) - 1
            return i in (0, len(spans) - 1, top) or (spans[i].start.day % step == 0 and abs(i - top) > 1 and i > 2 and not near_end)
        return i % step == 0
    columns = [{'label': page.bucket_label(s) if named(i) else '', 'text': money.short(a) if i == top or (i == ranked[1] and a > 0 and abs(i - top) > 3) or not many else '',
                'full': money.full(a), 'parts': [b.part(min(a, cap))], 'cut': a > cap, 'none': a <= 0} for i, (s, a) in enumerate(zip(spans, amounts))]
    items = [{'title': b.day_name(s.start) if daily else page.bucket_label(s, long=True), 'amount': money.full(a),
              'lines': short_parts(page, parts_of(page, s.start, s.end)) if a > 0 else [(_('Nothing spent'), '', '')],
              'href': page.link_for(s, SPENDING_TYPES) if a > 0 else '', 'link': _('View transactions')} for s, a in zip(spans, amounts)]
    total = page.summary.spending
    peak_name = b.day_name(spans[top].start, 'j F') if daily else page.bucket_label(spans[top], long=True)
    share = amounts[top] / total * 100 if total > 0 else ZERO
    if daily:
        spent = sum(1 for a in amounts if a > 0)
        figure = ngettext('%(n)s day', '%(n)s days', spent) % {'n': b.number(spent)}
        unit = _('of spending')
        none = len(amounts) - spent
        lead = b.joined(ngettext('and %(n)s with none.', 'and %(n)s with none.', none) % {'n': b.number(none)} if none else _('Not one day without.'),
                        say(_('%(pct)s of it went out on %(day)s.'), pct=strong(percent(share)), day=peak_name))
    else:
        whole = {'week': Decimal(7), 'month': Decimal('30.4375')}.get(period.granularity, Decimal('91.3125'))
        figure = money.full(total / max(Decimal(period.days) / whole, 1))       # (the last one is often cut short)
        unit = {'week': _('a week'), 'month': _('a month')}.get(period.granularity, _('a quarter'))
        lead = say(_('%(day)s was the peak, at %(amount)s. That is %(pct)s of it all.'), day=strong(peak_name), amount=strong(money.full(amounts[top])), pct=percent(share))
    each = [b.bars('over-time', columns, _('Spending over the period'), on=top, many=many), b.readout('over-time', items, top)]
    after = [i for i in ranked[1:] if amounts[i] > 0][:LIST_ROWS]
    if daily and after:
        tail = [b.head(_('Next costliest days')), b.rows(day_rows(page, [(spans[i].start, amounts[i]) for i in after]))]
    else:
        tail = [b.head(_('After that')), b.rows([{'icon': 'bi-calendar-event', 'title': page.bucket_label(spans[i], long=True), 'text': ', '.join(n for n, _v in parts_of(page, spans[i].start, spans[i].end)[:3]),
                                                  'amount': money.full(amounts[i]), 'href': page.link_for(spans[i], SPENDING_TYPES)} for i in after])] if after else []
    title = {'day': _('Each day'), 'week': _('Each week'), 'month': _('Each month')}.get(period.granularity, _('Each quarter'))
    return b.screen('over-time', figure, unit, lead, [b.switch([title, _('Adding up')], [each, _adding_up(page, built['cumulative'])]), *tail])


def _adding_up(page: Page, chart: dict) -> list:
    """Spending as it adds up, over the period before and the pace of the budget."""
    money, called = page.money, names(page)
    now, then, budget = chart['current'], [v for v in chart['compare'] or [] if v is not None], [v for v in chart['budget'] or [] if v is not None]
    top = max([*now, *then, *budget, 1])
    count = len(now)
    main = b.line_path(now, 0, top, count)
    lines = [{'d': main['area'], 'kind': 'area'}]
    marks = []
    if len(then) > 1:
        before = b.line_path(then, 0, top, count)
        lines.append({'d': before['line'], 'kind': 'then'})
        marks.append(b.mark(before['end_x'], before['end_y'], f"{called['then']} {money.compact(then[-1])}", under=then[-1] < now[-1], dot=False))
    if len(budget) > 1:
        pace = b.line_path(budget, 0, top, count)
        lines.append({'d': pace['line'], 'kind': 'plan'})
    lines.append({'d': main['line'], 'kind': 'main'})
    clash = marks and not marks[0]['under'] and now[-1] >= then[-1]
    marks.append(b.mark(main['end_x'], main['end_y'], f"{called['now']} {money.compact(now[-1])}", bold=True, under=bool(len(then) > 1 and now[-1] < then[-1] and not clash and main['end_y'] < 84)))
    items = [{'title': t['title'], 'amount': t['lines'][0]['v'], 'lines': [(line['k'], line['v'], '') for line in t['lines'][1:]], 'href': ''} for t in chart['tips']]
    out = [b.plot(_('Spending adding up over the period'), lines, marks, [(0, chart['labels'][0]), (100, chart['labels'][-1])], name='adding-up', picks=main['points'], on=count - 1),
           b.legend([(_('Spent so far'), 'brand')] + [(called['then'], 'muted')] * (len(then) > 1) + [(_('Budget pace'), 'budget')] * (len(budget) > 1)) if len(lines) > 2 else None,
           b.readout('adding-up', items, count - 1)]
    said = []
    if chart['budget_total']:
        said.append(_('Your budget for the month is %(total)s.') % {'total': chart['budget_total']})
    if chart['split']:
        said.append(_('%(counted)s of your spending counts against it; %(outside)s is not in the budget.') % chart['split'])
    return [*out, b.foot(' '.join(said))]


# ── Payment methods ────────────────────────────────────────────────

ICONS = {'Cash': 'bi-cash', 'UPI': 'bi-phone', 'NetBanking': 'bi-bank'}


def _method_name(method: str) -> str:
    return _(method) if method else _('Not set')


def _by_method(page: Page) -> list[tuple[str, dict]]:
    log, found = spend_log(page), {}
    for e in log.period:
        slot = found.setdefault(e.method, {'total': ZERO, 'count': 0, 'other': ZERO, 'categories': {}, 'bills': {}})
        slot['total'] += e.amount
        slot['count'] += e.amount > 0
        slot['categories'][e.category] = slot['categories'].get(e.category, ZERO) + e.amount
        if log.is_bill(e):
            slot['bills'][e.category] = slot['bills'].get(e.category, ZERO) + e.amount
        else:
            slot['other'] += e.amount
    return sorted(((k, v) for k, v in found.items() if v['total'] > 0), key=lambda p: p[1]['total'], reverse=True)


def most_used_method(page: Page) -> str:
    ranked = _by_method(page)
    return f"{_method_name(ranked[0][0])}, {percent(ranked[0][1]['total'] / sum(v['total'] for _k, v in ranked) * 100)}" if ranked else ''


def payment(page: Page) -> dict | None:
    money, ranked, name = page.money, _by_method(page), _method_name
    if not ranked:
        return None
    total = sum((v['total'] for _k, v in ranked), ZERO)
    top = ranked[0]
    usual = max(ranked, key=lambda p: p[1]['other'])
    if len(ranked) == 1:
        lead = say(_('Everything was paid this way, %(amount)s in all.'), amount=strong(money.full(total)))
    elif usual[0] != top[0] and top[1]['bills']:
        cause = max(top[1]['bills'], key=top[1]['bills'].get)
        lead = say(_('because of %(bill)s. Without your monthly bills, %(method)s is what you use most.'), bill=_(cause), method=strong(name(usual[0])))
    else:
        lead = say(_('%(amount)s out of %(total)s.'), amount=strong(money.full(top[1]['total'])), total=money.full(total))
    rows, dots = [], []
    for i, (method, v) in enumerate(ranked):
        tone = TONES[i] if i < len(TONES) else REST
        rows.append({'tone': tone, 'title': name(method), 'text': _('Mostly %(category)s') % {'category': _(max(v['categories'], key=v['categories'].get))},
                     'amount': money.full(v['total']), 'side': percent(v['total'] / total * 100), 'icon': ''})
        if v['count']:
            dots.append({'tone': tone, 'name': name(method), 'dots': range(min(v['count'], MOST_DOTS)), 'more': b.number(v['count']) if v['count'] > MOST_DOTS else '',
                         'count': b.number(v['count']), 'amount': money.full(v['total'] / v['count'])})
    for d in dots:
        d['dots'] = list(d['dots'])
    savings = page.summary.savings
    apart = savings.loan_interest + (savings.debt_repaid if savings.count_loan_payments else ZERO)
    return b.screen('payment', percent(top[1]['total'] / total * 100), _('by %(method)s') % {'method': name(top[0])}, lead, [
        b.split([(v['total'], r['tone']) for (_k, v), r in zip(ranked, rows)]) if len(ranked) > 1 else None, b.rows(rows),
        b.head(_('How often, and how much'), _('a dot is one payment')), {'kind': 'dots', 'items': dots},
        b.foot(_('Loan payments of %(amount)s are not counted here.') % {'amount': money.full(apart)}) if apart >= 1 else None])


# ── Planned and unplanned ──────────────────────────────────────────

def _entry_row(page: Page, e) -> dict:
    from ..templatetags.expense_extras import without_recurring_suffix
    return {'raw': e.category, 'title': without_recurring_suffix(e.text) or _(e.category), 'text': b.day_name(e.day, 'j M'), 'amount': page.money.full(e.amount),
            'href': page.links.transactions(e.day, e.day, (EXPENSE,), category=e.category)}


def _planned_groups(page: Page) -> tuple[dict[str, list], dict[str, Decimal]]:
    log, groups = spend_log(page), {'planned': [], 'like': [], 'other': []}
    for e in log.period:
        groups['planned' if log.planned(e) else 'like' if log.like_bill(e) else 'other'].append(e)
    return groups, {k: max(sum((e.amount for e in v), ZERO), ZERO) for k, v in groups.items()}


def unplanned_share(page: Page) -> str:
    _groups, sums = _planned_groups(page)
    total = sum(sums.values(), ZERO)
    return percent((total - sums['planned']) / total * 100) if total > 0 else ''


def planned(page: Page) -> dict | None:
    log, money = spend_log(page), page.money
    groups, sums = _planned_groups(page)
    total = sum(sums.values(), ZERO)
    if total <= 0:
        return None
    bills = log.current_bills if not page.period.end < page.today - timedelta(days=366) else []
    if bills:
        lead = say(ngettext('out of %(total)s. %(n)s payment below happens every month but is %(mark)s, so it counts as unplanned.',
                            'out of %(total)s. %(n)s payments below happen every month but are %(mark)s, so they count as unplanned.', len(bills)),
                   total=money.full(total), n=b.number(len(bills)), mark=strong(_('not marked as bills') if len(bills) > 1 else _('not marked as a bill')))
    else:
        lead = say(_('out of %(total)s. Planned is what matches one of your subscriptions or bills.'), total=money.full(total))
    shares = {k: percent(v / total * 100) for k, v in sums.items()}
    words = {'planned': (_('Planned'), 'brand'), 'like': (_('Looks like a bill'), 'soft'), 'other': (_('Everything else'), 'track')}
    add = [{'raw': x.category, 'title': f'{x.name}, {money.full(x.amount)}', 'wrap': True,
            'text': _('%(n)s months in a row, last on %(day)s') % {'n': b.number(x.months), 'day': b.day_name(x.last.day, 'j M')},
            'add': reverse('recurring-create') + f'?from_expense={x.last.uuid}', 'add_label': _('Add %(name)s to your bills') % {'name': x.name}} for x in bills]

    def biggest(key, most):
        return [_entry_row(page, e) for e in sorted(groups[key], key=lambda e: e.amount, reverse=True)[:most] if e.amount > 0]
    return b.screen('planned', money.full(sums['planned']), _('planned'), lead, [
        {**b.split([(sums[k], words[k][1]) for k in ('planned', 'like', 'other')]), 'tall': True},
        b.legend([(f'{words[k][0]} {shares[k]}', words[k][1]) for k in ('planned', 'like', 'other') if sums[k] > 0]),
        b.head(_('Looks like a bill')) if add else None, b.rows(add),
        b.head(_('Planned'), money.full(sums['planned'])) if sums['planned'] else None, b.rows(biggest('planned', 6)),
        b.head(_('Biggest of everything else'), money.full(sums['other'])) if sums['other'] else None, b.rows(biggest('other', 5)),
    ])


# ── Budget against actual ──────────────────────────────────────────

def budget(page: Page, found: dict | None) -> dict | None:
    """``found`` is spending.budget_vs_actual: the same limits and the same rule as the card on a larger screen."""
    if not found:
        return None
    from urllib.parse import urlencode

    from ..budgets import AT_LIMIT, OVER, normalize_category
    money, start, end = page.money, *page.period.range

    def without(known: set[str]):
        ranked = sorted(((k, v) for k, v in page.summary.categories.items() if v > 0 and normalize_category(k) not in known), key=lambda p: p[1], reverse=True)
        return [{'raw': page.facts.names.get(k, k), 'title': page.category_name(k), 'text': _('Set a limit'), 'amount': money.full(v),
                 'href': found['href'] + '?' + urlencode({'search': page.facts.names.get(k, k)})} for k, v in ranked[:5] if k in page.facts.names]
    if found.get('none_set'):
        return b.screen('budget', money.full(page.summary.spending), _('spent'), _('No category has a limit yet. Set one and this page shows how you are doing against it.'),
                        [b.button(_('Set a budget'), found['href']), b.head(_('No limit set')), b.rows(without(set()))])
    rows = found['all']
    over, near = [r for r in rows if r['status'] == OVER], [r for r in rows if r['status'] == AT_LIMIT]
    used, limit = sum((r['used'] for r in rows), ZERO), sum((r['limit'] for r in rows), ZERO)
    items = []
    for r in rows:
        left = r['limit'] - r['used']
        tone = 'bad' if r in over else 'warn' if r in near else 'good'
        items.append({'title': r['name'], 'tone': tone, 'icon': {'bad': 'bi-exclamation-circle-fill', 'warn': 'bi-exclamation-triangle'}.get(tone, ''),
                      'side': (_('%(amount)s over') if left < 0 else _('%(amount)s left')) % {'amount': money.full(abs(left))},
                      'width': round(float(min(r['used'] / r['limit'], r['limit'] / r['used'] if r['used'] else 1)) * 100, 1), 'over': left < 0,
                      'left': _('%(spent)s of %(limit)s') % {'spent': money.full(r['used']), 'limit': money.full(r['limit'])}, 'right': percent(r['pct']), 'href': r['href']})
    n, total = b.number(len(over)), b.number(len(rows))
    finished = (_('All of them together are %(amount)s under.') if used <= limit else _('All of them together are %(amount)s over.')) if len(rows) > 1 else ''
    together = say(finished, amount=strong(money.full(abs(limit - used)), 'good' if used <= limit else 'bad')) if finished else ''
    if over:
        worst = max(over, key=lambda r: r['used'] - r['limit'])
        lead = b.joined(say(_('%(name)s went over by %(amount)s.'), name=strong(worst['name'], 'bad'), amount=money.full(worst['used'] - worst['limit'])), together)
    elif near:
        lead = b.joined(say(_('%(name)s is close to its limit.'), name=strong(near[0]['name'])), together)
    else:
        lead = together or _('All within limits')
    known = {normalize_category(r['key']) for r in rows}
    free = without(known)
    return b.screen('budget', _('%(a)s of %(b)s') % {'a': n, 'b': total}, _('limits crossed'), lead, [
        b.progress(items),
        b.foot(_('Each month is judged against its own limit, and only months that had a limit count.') if found['partial'] else ''),
        b.head(_('No limit set')) if free else None, b.rows(free), b.button(_('Edit budgets'), found['href'])])


# ── Next three months ──────────────────────────────────────────────

def _ahead(page: Page):
    """The next three months, and what falls due in them."""
    log = spend_log(page)
    ahead = [add_months(log.this_month, i) for i in (1, 2, 3)]
    return ahead, log.due(ahead[0], last_day(ahead[-1]))


def coming_average(page: Page) -> str:
    usual, due = spend_log(page).usual[0], _ahead(page)[1]
    return page.money.full(usual + sum((d.amount for d in due), ZERO) / 3) if usual > 0 or due else ''


def coming(page: Page) -> dict | None:
    """What the next three months are likely to cost: an ordinary month, and every bill that falls due in each."""
    log, money = spend_log(page), page.money
    usual, counted = log.usual
    ahead, due = _ahead(page)
    if usual <= 0 and not due:
        return None
    from .spendlog import OFTEN
    often = [d for d in due if d.frequency in OFTEN]
    rare = [d for d in due if d.frequency not in OFTEN]
    yearly = all(d.frequency == 'YEARLY' for d in rare)
    rare_name = _('Once a year') if yearly else _('Not every month')
    past = [(m, log.by_month[m]) for m in log.months[-3:]]
    while past and past[0][1] <= 0:
        past.pop(0)
    columns = [{'label': b.day_name(m, 'M'), 'text': money.short(v) if v >= 1 else '0', 'full': money.full(v), 'parts': [b.part(v, 'soft')]} for m, v in past]
    items = [{'title': b.day_name(m, 'F Y'), 'amount': money.full(v), 'lines': [(_('What you spent'), money.full(v), '')],
              'href': page.links.transactions(m, last_day(m), (EXPENSE,)), 'link': _('View transactions')} for m, v in past]
    totals = []
    for month in ahead:
        last = last_day(month)
        a, c = (sum((d.amount for d in group if month <= d.day <= last), ZERO) for group in (often, rare))
        totals.append(usual + a + c)
        columns.append({'label': b.day_name(month, 'M'), 'text': money.short(totals[-1]), 'full': money.full(totals[-1]), 'tones': True,
                        'parts': [b.part(usual, 'brand'), b.part(a, 'c1'), b.part(c, 'c2')]})
        items.append({'title': b.day_name(month, 'F Y'), 'amount': money.full(totals[-1]),
                      'lines': [(n, money.full(v), '') for n, v in ((_('Usual spending'), usual), (_('Bills'), a), (rare_name, c)) if v > 0]})
    total = sum(totals, ZERO)
    if rare:
        big = max(rare, key=lambda d: d.amount)
        lead = say(_('if you spend as you have been. %(name)s, %(amount)s, is due in %(month)s.'), name=strong(big.name), amount=strong(money.full(big.amount)), month=strong(b.day_name(big.day, 'F')))
    else:
        lead = say(_('if you spend as you have been. That is about %(amount)s a month.'), amount=strong(money.full(total / 3)))
    every: dict = {}
    for d in often:
        slot = every.setdefault(d.uuid, {'name': d.name, 'raw': d.category, 'amount': ZERO, 'n': 0, 'each': d.amount})
        slot['amount'] += d.amount
        slot['n'] += 1
    monthly = [{'icon': 'bi-cart3', 'title': _('Usual spending'), 'text': ngettext('Last full month', 'Average of your last %(n)s full months', counted) % {'n': b.number(counted)}, 'amount': money.full(usual)}] if usual > 0 else []
    monthly += [{'raw': s['raw'], 'title': s['name'], 'text': _('%(amount)s each time') % {'amount': money.full(s['each'])} if s['n'] > 3 else '', 'amount': money.full(s['amount'] / 3),
                 'href': reverse('recurring-edit', args=[uuid])} for uuid, s in sorted(every.items(), key=lambda p: p[1]['amount'], reverse=True)]
    on = len(past)
    legend = [(_('Usual spending'), 'brand')] * (usual > 0) + [(_('Bills'), 'c1')] * bool(often) + [(rare_name, 'c2')] * bool(rare)
    return b.screen('next', money.full(total), '', lead, [
        b.bars('next', columns, _('Expected spending in the next three months'), on=on, wash=on), b.legend(legend) if len(legend) > 1 else None, b.readout('next', items, on),
        b.head(_('Due once a year') if yearly else _('Not every month')) if rare else None,
        b.rows([{'raw': d.category, 'title': d.name, 'text': b.day_name(d.day, 'j F'), 'amount': money.full(d.amount), 'href': reverse('recurring-edit', args=[d.uuid])} for d in rare]),
        b.head(_('Every month')), b.rows(monthly),
        b.foot(_('Big purchases and loan payments are left out.'))],
        when=_('%(a)s to %(b)s') % {'a': b.day_name(ahead[0], 'F'), 'b': b.day_name(ahead[-1], 'F')})



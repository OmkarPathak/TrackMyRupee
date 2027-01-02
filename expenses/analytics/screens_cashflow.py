"""The Cashflow tab's "Look closer" pages on a phone (the pieces are in blocks.py)."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from statistics import median

from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from . import blocks as b
from .blocks import say, strong
from .common import Page
from .links import INCOME, SPENDING_TYPES
from .money import percent
from .periods import Bucket, buckets
from .screens_spend import REST, TONES, names
from .spendlog import last_day

ZERO = Decimal('0')
TARGET = Decimal('0.20')                   # of income kept: what the Health check calls good
RATE_SHOWN = 80                            # a month further from zero than this (in %) is drawn cut, or it would flatten the others


# ── Where income comes from ────────────────────────────────────────

def income(page: Page, sources: dict | None, windows: list) -> dict | None:
    """``windows`` are the six months around the chosen one (phone.month_windows), empty for a period that is not a month."""
    if not sources:
        return None
    from ..models import Income
    from .facts import load_income_rows
    start, end = page.period.range
    money, kinds = page.money, dict(Income.SOURCE_TYPE_CHOICES)
    months = [(first, last, chosen) for first, last, chosen in windows] or [(s.start, s.end, False) for s in buckets(start, end, 'month')[-12:]]
    rows = load_income_rows(page.user, min(start, months[0][0]), max(end, months[-1][1]))

    def called(kind: str) -> str:
        return str(kinds.get(kind, kind.replace('_', ' ').title()))

    def by_kind(first, last) -> dict[str, Decimal]:
        out: dict[str, Decimal] = {}
        for row in rows:
            if first <= row.date <= last:
                out[row.source_type] = out.get(row.source_type, ZERO) + row.amount
        return out
    here = [r for r in rows if start <= r.date <= end]
    ranked = sorted(by_kind(start, end).items(), key=lambda p: p[1], reverse=True)
    total = sum((v for _k, v in ranked), ZERO)
    spans = buckets(start, end, 'month')
    tones, listed = {}, []
    for i, (kind, amount) in enumerate(ranked):
        entries = [r for r in here if r.source_type == kind]
        active = sum(1 for s in spans if any(s.start <= r.date <= s.end for r in entries))
        if len(entries) == 1:
            when = _('Once, on %(day)s') % {'day': b.day_name(entries[0].date, 'j M')}
        elif len(spans) > 2 and active >= len(spans) - 1:
            when = _('Every month')
        else:
            when = ngettext('%(n)s entry', '%(n)s entries', len(entries)) % {'n': b.number(len(entries))}
        tones[kind] = TONES[i] if i < len(TONES) else REST
        listed.append({'tone': tones[kind], 'title': called(kind), 'text': when, 'amount': money.full(amount), 'side': percent(amount / total * 100)})
    blocks = [b.split([(v, tones[k]) for k, v in ranked]), b.rows(listed)]
    found = [by_kind(first, last) for first, last, _chosen in months]
    while len(months) > 1 and not found[0]:
        months, found = months[1:], found[1:]
    if len(months) > 1:
        sums = [sum(f.values(), ZERO) for f in found]
        on = next((i for i, m in enumerate(months) if m[2]), max(range(len(sums)), key=lambda i: sums[i]))
        named = [b.day_name(first, 'M' if first.day == 1 or not windows else 'j M') for first, _last, _chosen in months]
        columns = [{'label': n, 'text': money.short(v) if v >= 1 else '0', 'full': money.full(v), 'parts': [b.part(v)]} for n, v in zip(named, sums)]
        items = [{'title': b.day_name(first, 'F Y') if first.day == 1 else page.range_text(first, last), 'amount': money.full(v),
                  'lines': [(called(k), money.full(a), '') for k, a in sorted(f.items(), key=lambda p: p[1], reverse=True)] or [(_('Nothing came in'), '', '')],
                  'href': page.links.transactions(first, last, (INCOME,)) if v > 0 else '', 'link': _('View transactions')}
                 for (first, last, _chosen), f, v in zip(months, found, sums)]
        blocks += [b.head(_('Month by month')), b.bars('income', columns, _('Income in each month'), on=on, many=len(columns) > 8), b.readout('income', items, on)]
    top = ranked[0]
    lead = say(_('You earned %(total)s altogether. %(next)s added %(amount)s.'), total=strong(money.full(total)), next=called(ranked[1][0]), amount=strong(money.full(ranked[1][1])))
    apart = page.summary.income - total                              # (cashback and refunds are income on the other pages)
    if apart >= 1 and not page.categories:
        blocks.append(b.foot(_('%(amount)s of cashback and refunds also came in. It is not earned, so it is not counted here.') % {'amount': money.full(apart)}))
    return b.screen('income', percent(top[1] / total * 100), _('from %(source)s') % {'source': called(top[0])}, lead, blocks)


# ── The full money map ─────────────────────────────────────────────

MAP_TONES = {'income': 'brand', 'shortfall': 'muted', 'spend': 'spend', 'interest': 'c2', 'invest': 'c1', 'kept': 'soft'}


def money_map(page: Page, flow: dict) -> dict:
    """Money in along the top, where it went along the bottom, and what is inside each of those below it."""
    now, money = page.summary, page.money
    start, end = page.period.range
    above, below = [n for n in flow['nodes'] if n['level'] == 0], [n for n in flow['nodes'] if n['level'] == 1]
    total = sum(n['value'] for n in above) or 1.0
    gap = 1.2

    def place(nodes):
        room, x, out = 100 - gap * (len(nodes) - 1), 0.0, {}
        for n in nodes:
            out[n['id']] = {'x': x, 'width': n['value'] / total * room, 'scale': room / total}
            x += out[n['id']]['width'] + gap
        return out
    top, bottom = place(above), place(below)
    at_top, at_bottom = {k: v['x'] for k, v in top.items()}, {k: v['x'] for k, v in bottom.items()}
    ribbons = []
    for link in flow['links']:
        if link['source'] not in top or link['target'] not in bottom:
            continue
        s, t = link['source'], link['target']
        w1, w2 = link['value'] * top[s]['scale'], link['value'] * bottom[t]['scale']
        x1, x2 = at_top[s], at_bottom[t]
        at_top[s], at_bottom[t] = x1 + w1, x2 + w2
        ribbons.append({'d': f'M{x1:.2f},0 C{x1:.2f},50 {x2:.2f},50 {x2:.2f},100 L{x2 + w2:.2f},100 C{x2 + w2:.2f},50 {x1 + w1:.2f},50 {x1 + w1:.2f},0 Z',
                        'tone': MAP_TONES[next(n['tone'] for n in below if n['id'] == t)]})

    def block(node, where, i, count):
        x, width = where[node['id']]['x'], where[node['id']]['width']
        return {'name': node['label'], 'amount': node['value_text'], 'x': round(x, 2), 'width': round(width, 2), 'tone': MAP_TONES[node['tone']],
                'edge': 'start' if i == 0 else 'end' if i == count - 1 else '', 'centre': round(x + width / 2, 2), 'small': width < 22}
    inside = {g['node']['id']: g['children'] for g in flow['groups']}
    panels = []
    for node in below:
        children = inside.get(node['id'], [])
        if node['id'] == 'interest':
            children = _loans_inside(page)
        largest = max((c['value'] for c in children), default=1) or 1
        items = [{'name': c['label'], 'amount': c['value_text'], 'share': percent(c['value'] / (node['value'] or 1) * 100), 'width': round(c['value'] / largest * 100, 1),
                  'tone': MAP_TONES[node['tone']], 'href': c.get('href') or ''} for c in children]
        if items:
            panels.append({'name': node['label'], 'id': node['id'], 'blocks': [{'kind': 'inside', 'items': items}]})
        else:
            panels.append({'name': node['label'], 'id': node['id'], 'blocks': [b.rows([{'tone': MAP_TONES[node['tone']], 'title': node['label'], 'text': _('%(pct)s of income') % {'pct': node['share_text']} if node['share_text'] else '',
                                                                                        'amount': node['value_text'], 'href': node['href']}])]})
    for i, p in enumerate(panels):
        p['on'] = i == 0
    shortfall = next((n for n in above if n['id'] == 'shortfall'), None)
    if shortfall:
        figure, unit = shortfall['value_text'], _('from savings')
        if now.invested > 0 and now.income >= now.spending:
            lead = say(_('You invested %(invested)s, more than the %(left)s your income left over.'), invested=strong(money.full(now.invested)), left=money.full(now.income - now.spending))
        elif now.invested > 0:
            lead = say(_('You invested %(invested)s, and your income was already used up by what you spent.'), invested=strong(money.full(now.invested)))
        else:
            lead = say(_('You spent %(spent)s, more than the %(income)s that came in.'), spent=strong(money.full(now.spending)), income=money.full(now.income))
    else:
        kept = next((n for n in below if n['id'] == 'kept'), None)
        figure, unit = kept['value_text'] if kept else money.full(0), _('left over')
        if now.invested <= -1:
            lead = say(_('%(income)s came in and %(spent)s was spent. You took %(amount)s more out of investments than you put in.'), income=strong(money.full(now.income)), spent=money.full(now.spending), amount=money.full(-now.invested))
        else:
            lead = say(_('%(income)s came in. %(spent)s was spent and %(invested)s was invested.'), income=strong(money.full(now.income)), spent=money.full(now.spending), invested=money.full(max(now.invested, ZERO)))
    return b.screen('map', figure, unit, lead, [
        {'kind': 'map', 'top': [block(n, top, i, len(above)) for i, n in enumerate(above)], 'bottom': [block(n, bottom, i, len(below)) for i, n in enumerate(below)], 'ribbons': ribbons,
         'label': _('Money coming in, flowing to where it went')},
        {'kind': 'switch', 'panels': panels, 'wide': len(panels) > 3} if panels else None,
        b.foot(_('What was put into each account can add up to more than Invested: that is what went in less what was taken out.')) if any(
            c.get('id', '').startswith('acc:') for c in inside.get('invested', [])) and sum(Decimal(str(v)) for v in now.invested_to.values() if v > 0) > now.invested + 1 else None])


def _loans_inside(page: Page) -> list[dict]:
    """Interest paid on each loan, biggest first."""
    from django.db.models import F, Sum
    from django.urls import reverse

    from ..models import LoanRepayment
    rows = LoanRepayment.active.filter(loan__user=page.user, date__range=page.period.range)
    if page.account_ids:
        rows = rows.filter(from_account_id__in=page.account_ids)
    found = rows.order_by().values('loan__name', 'loan__uuid').annotate(total=Sum(F('interest_portion') * F('exchange_rate')))
    return [{'label': r['loan__name'], 'value': float(r['total']), 'value_text': page.money.full(r['total']), 'href': reverse('loan-detail', args=[r['loan__uuid']])}
            for r in sorted((r for r in found if r['total'] and r['total'] > 0), key=lambda r: r['total'], reverse=True)]


# ── Savings rate ───────────────────────────────────────────────────

def _counted(s) -> Decimal:
    """The income a savings rate is measured against (cashback and refunds are not pay)."""
    return s.savings.denominator


def to_target(page: Page, months: list) -> dict | None:
    """What it takes to keep a fifth of an ordinary month's income: {income, keep, spend, spending}. ``months`` are (bucket, summary)
    with income in them; a month that is not whole is left out when there is a whole one, because its spending is not over."""
    whole = [s for span, s in months if span.start.day == 1 and span.end == last_day(span.start) and span.end < page.today] or [s for _span, s in months]
    usual = median(_counted(s) for s in whole) if whole else ZERO
    return {'income': usual, 'keep': usual * TARGET, 'spend': usual * (1 - TARGET), 'spending': median(s.spending for s in whole)} if usual > 0 else None


def _rate(value) -> str:
    """A share kept, with a minus only when there is something after it ("−0%" says nothing)."""
    return ('−' if value <= Decimal('-0.5') else '') + percent(abs(value))


def rate(page: Page, found: dict | None) -> dict | None:
    if not found:
        return None
    from .cashflow import _active_months
    months = _active_months(page)
    money = page.money
    values = [s.rate for _span, s in months]
    columns, items, without = [], [], []
    with_year = months[0][0].start.year != months[-1][0].start.year
    for (span, s), value in zip(months, values):
        shown = min(abs(value), Decimal(RATE_SHOWN))
        text = _rate(value)
        columns.append({'label': page.month_label(span, with_year=with_year), 'text': text, 'full': text, 'cut': abs(value) > RATE_SHOWN,
                        'parts': [b.part(shown if value >= 0 else 0)], 'down': shown if value < 0 else 0})
        items.append({'title': page.month_label(span, long=True), 'amount': text, 'lines': [(_('Came in'), money.full(s.income), ''), (_('Spent'), money.full(s.spending), ''),
                                                                                           (_('Kept'), money.full(s.saved), 'good' if s.saved >= 0 else 'bad')],
                      'href': page.link_for(span), 'link': _('View transactions')})
        big = s.savings.capital_events
        if big >= 1 and _counted(s) > 0:
            calm = (s.saved + big) / _counted(s) * 100
            without.append({'title': page.month_label(span, long=True), 'text': _('%(amount)s was a big purchase') % {'amount': money.full(big)},
                            'amount': _rate(calm), 'side': _('from %(rate)s') % {'rate': text}, 'big': big})
    best, overall = max(range(len(values)), key=lambda i: values[i]), page.summary
    figure = _rate(overall.rate)
    month = page.month_label(months[best][0], long=True)
    if overall.saved < 0:
        lead = say(_('You spent %(amount)s more than came in. %(month)s was the best month, with %(rate)s kept.'), amount=strong(money.full(-overall.saved)), month=strong(month), rate=columns[best]['text']) if values[best] > 0 else \
            say(_('You spent %(amount)s more than came in.'), amount=strong(money.full(-overall.saved)))
    else:
        lead = say(_('You kept %(amount)s. %(month)s was the best month, with %(rate)s.'), amount=strong(money.full(overall.saved)), month=strong(month), rate=columns[best]['text'])
    target, aim = to_target(page, months), []
    if target:
        if overall.rate < 20:
            text = say(_('On your usual income of %(income)s a month, that is %(keep)s kept each month, with spending at %(spend)s or less. An ordinary month costs you %(spending)s.'),
                       income=money.full(target['income']), keep=strong(money.full(target['keep'])), spend=strong(money.full(target['spend'])), spending=money.full(target['spending']))
            aim = [b.head(_('To reach 20%')), b.note(text)]
        else:
            text = say(_('Keeping 20%% of your usual income would be %(keep)s a month. Over this period you kept %(more)s more than that.'), keep=strong(money.full(target['keep'])),
                       more=strong(money.full(overall.saved - _counted(overall) * TARGET), 'good'))
            aim = [b.head(_('Above 20%')), b.note(text)]
    high = max((v for v in values), default=ZERO)
    return b.screen('rate', figure, _('kept'), lead, [
        b.bars('rate', columns, _('Share of income kept in each month'), on=best, many=len(columns) > 8, rule=(20, _('20% is healthy')) if high < 400 else None),
        b.readout('rate', items, best), *aim,
        b.head(_('Without big purchases')) if without else None,
        b.rows([{k: v for k, v in r.items() if k != 'big'} for r in sorted(without, key=lambda r: r['big'], reverse=True)[:4]]),
        b.foot(_('Cashback and refunds are not earnings, so the percentages leave them out.')) if overall.income - _counted(overall) >= 1 else None])


# ── Against the period before ──────────────────────────────────────

def _steps(page: Page) -> list[tuple[Bucket, Bucket | None]]:
    """The period cut into a handful of steps, each with the one it is held against in the period before."""
    start, end = page.period.range
    before = page.period.compare
    if page.period.days <= 45:
        now = buckets(start, end, 'week')
        then = [Bucket(before[0] + timedelta(days=(s.start - start).days), min(before[0] + timedelta(days=(s.end - start).days), before[1])) for s in now] if before else []
        if then and now[-1].end == end:                              # a February against a January: the last days belong to the last step
            then[-1] = Bucket(then[-1].start, before[1])
        return [(n, t if t.start <= before[1] else None) for n, t in zip(now, then)] if then else [(n, None) for n in now]
    cut = 'month' if page.period.days <= 400 else 'quarter'
    now, then = buckets(start, end, cut), buckets(*before, cut) if before else []
    return [(n, then[i] if i < len(then) else None) for i, n in enumerate(now)][-12:]


def compare(page: Page, chart: dict) -> dict:
    """``chart`` is cashflow.comparison_chart: whether there is anything to compare with is decided there, once."""
    money, now, before = page.money, page.summary, page.compare
    against = bool(chart['compare'])
    called = names(page)
    steps = _steps(page)
    spent = [page.facts.summarize(n.start, n.end).spending for n, _t in steps]
    then = [page.facts.summarize(t.start, t.end).spending if t and against else ZERO for _n, t in steps]

    def step_name(span: Bucket, long: bool = False) -> str:
        if page.period.days > 45:
            return page.month_label(span, long=long) if page.period.days <= 400 else page.bucket_label(span, long=long)
        if span.start.month == span.end.month:
            days = b.number(f'{span.start.day}–{span.end.day}') if span.start != span.end else b.number(span.start.day)
            return f'{days} {b.day_name(span.start, "M")}' if long else days
        return page.range_text(span.start, span.end) if long else b.day_name(span.start, 'j M')
    columns, items = [], []
    for (n, t), a, c in zip(steps, spent, then):
        diff = a - c
        if against and t:
            text, tone = ('+' if diff > 0 else '−') + money.short(abs(diff)) if abs(diff) >= 1 else '0', 'good' if diff < 0 else ''
            lines = [(called['now'], money.full(a), ''), (called['then'], money.full(c), '')]
            amount = (_('%(amount)s more') if diff > 0 else _('%(amount)s less')) % {'amount': money.full(abs(diff))} if abs(diff) >= 1 else _('The same')
        else:
            text, tone, lines, amount = money.short(a) if a >= 1 else '0', '', [(_('Spent'), money.full(a), '')], money.full(a)
        columns.append({'label': step_name(n), 'text': text, 'text_tone': tone, 'full': amount, 'parts': ([b.part(c, 'muted')] if against else []) + [b.part(a, 'brand')]})
        items.append({'title': step_name(n, True), 'amount': amount, 'lines': lines, 'href': page.link_for(n, SPENDING_TYPES) if a > 0 else '', 'link': _('View transactions')})
    on = max(range(len(steps)), key=lambda i: abs(spent[i] - then[i])) if steps else 0
    week = page.period.days <= 45
    chart_blocks = [b.head(_('Spending, week by week') if week else _('Spending, step by step')),
                    b.bars('compare', columns, _('Spending in each part of the period'), on=on, pairs=against, many=len(columns) > 8),
                    b.legend([(called['now'], 'brand'), (called['then'], 'muted')]) if against else None, b.readout('compare', items, on)] if len(steps) > 1 else []
    if not against:
        return b.screen('compare', money.full(now.spending), _('spent'), chart['hint'], chart_blocks)
    largest = max(abs(v) for s in (now, before) for v in (s.income, s.spending, s.saved)) or Decimal(1)

    def pair(name, a, c, tone, good_up):
        diff = a - c
        return {'name': name, 'note': (_('%(amount)s more') if diff > 0 else _('%(amount)s less')) % {'amount': money.full(abs(diff))} if abs(diff) >= 1 else _('The same'),
                'note_tone': '' if abs(diff) < 1 else 'good' if (diff > 0) == good_up else 'bad',
                'bars': [{'name': n, 'amount': money.full(v), 'width': round(max(float(abs(v) / largest * 100), 1.5), 1), 'tone': 'spend' if v < 0 else t, 'on': first}
                         for n, v, t, first in ((called['now_short'], a, tone, True), (called['then_short'], c, 'muted', False))]}
    better = now.saved - before.saved
    came, went = now.income - before.income, now.spending - before.spending
    lead = b.joined(
        say(_('%(amount)s more came in.') if came > 0 else _('%(amount)s less came in.'), amount=strong(money.full(abs(came)))) if abs(came) >= 1 else '',
        say(_('You spent %(amount)s more.') if went > 0 else _('You spent %(amount)s less.'), amount=strong(money.full(abs(went)))) if abs(went) >= 1 else _('You spent the same.'))
    return b.screen('compare', money.full(abs(better)), _('better off') if better >= 0 else _('worse off'), lead, [
        {'kind': 'pairs', 'items': [pair(_('Came in'), now.income, before.income, 'brand', True), pair(_('Spent'), now.spending, before.spending, 'spend', False),
                                    pair(_('Kept'), now.saved, before.saved, 'brand', True)]}, *chart_blocks], against=page.compare_dates())



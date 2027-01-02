"""The Net worth tab's "Look closer" pages on a phone (the pieces are in blocks.py, the points in networth.py)."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from functools import cached_property

from django.urls import reverse
from django.utils.translation import gettext as _

from ..account_types import ACCOUNT_TYPES, is_liability
from . import blocks as b
from .blocks import say, strong
from .common import Page
from .money import Money, percent
from .networth import CARD_CODES, group_labels, group_of
from .spendlog import last_day

ZERO = Decimal('0')
GOOD_COVER = 6                             # months of spending in the bank: what the Health check calls good
COVER_CELLS = 12
LIST_ROWS = 6
NAMED_STEPS = 2                            # accounts whose change in value gets a step of its own
KEYS = ('property', 'cash', 'invest', 'fixed', 'other')


class Worth:
    """The points of the period with the names of the accounts in them."""

    def __init__(self, page: Page, points: list):
        self.page, self.points = page, points
        self.first, self.last = points[0], points[-1]
        self.labels = group_labels()

    @cached_property
    def accounts(self) -> dict:
        # (closed ones too: a past day has them, and they are only looked up by what a day holds)
        return {a.pk: a for a in self.page.user.accounts.all()}

    def day(self, i: int) -> str:
        far = (self.last.day - self.first.day).days > 400
        return b.day_name(self.points[i].day, 'j M Y' if far else 'j M')

    def moved(self, i: int) -> Decimal:
        return self.points[i].total - self.points[i - 1].total

    def cause(self, i: int) -> str:
        """The account that moved most the way the total did between two points."""
        now, then, way = self.points[i].accounts, self.points[i - 1].accounts, 1 if self.moved(i) > 0 else -1
        moves = {k: (now.get(k, ZERO) - then.get(k, ZERO)) * way for k in set(now) | set(then) if k in self.accounts}
        most = max(moves, key=moves.get, default=None)
        return self.accounts[most].name if most is not None and moves[most] > 0 else ''


def _signed(page: Page, value: Decimal) -> str:
    return ('+' if value > 0 else '') + page.money.full(value)


def _tone(value: Decimal, good_up: bool = True) -> str:
    return '' if abs(value) < 1 else 'good' if (value > 0) == good_up else 'bad'


# ── Net worth over the period ──────────────────────────────────────

def worth(page: Page, w: Worth) -> dict | None:
    """``w.points`` may reach back further than a short period: a line needs more than two points."""
    points, money = w.points, page.money
    if len(points) < 2:
        return None
    totals = [p.total for p in points]
    path = b.line_path(totals, min(totals), max(totals), len(points))
    on = max(range(1, len(points)), key=lambda i: abs(w.moved(i)))
    last, low, high = len(points) - 1, totals.index(min(totals)), totals.index(max(totals))
    marks = [b.mark(*path['points'][i], money.compact(totals[i]), bold=i == last, under=i == low and low != high, dot=i != last) for i in sorted({low, high, last})]
    marks[-1]['under'] = totals[last] < totals[last - 1] and low != high       # the side the line does not come from
    for m in marks[:-1]:                                             # an amount that would run into the last one's
        if 100 - m['x'] < 26 and m['under'] == marks[-1]['under']:
            m['text'] = ''
    marks[-1]['dot'] = True
    keys = [k for k in (*KEYS, 'debt') if any(p.groups.get(k, ZERO) for p in points)]
    items = [{'title': w.day(0), 'amount': money.full(totals[0]), 'lines': [(w.labels[k], money.full(points[0].groups.get(k, ZERO)), '') for k in keys if abs(points[0].groups.get(k, ZERO)) >= 1]}]
    for i in range(1, len(points)):
        diffs = sorted(((k, points[i].groups.get(k, ZERO) - points[i - 1].groups.get(k, ZERO)) for k in keys), key=lambda p: abs(p[1]), reverse=True)
        items.append({'title': _('%(a)s to %(b)s') % {'a': w.day(i - 1), 'b': w.day(i)}, 'amount': _signed(page, w.moved(i)),
                      'lines': [(w.labels[k], _signed(page, d), '') for k, d in diffs if abs(d) >= 1] or [(_('Nothing changed'), '', '')],
                      'href': page.links.transactions(points[i - 1].day, points[i].day), 'link': _('See what changed')})
    change = totals[-1] - totals[0]
    lead = say(_('%(amount)s higher than on %(day)s.') if change > 0 else _('%(amount)s lower than on %(day)s.'), amount=strong(money.full(abs(change)), _tone(change)), day=w.day(0)) \
        if abs(change) >= 1 else say(_('The same as on %(day)s.'), day=w.day(0))
    if abs(w.moved(on)) >= 1 and len(points) > 2:
        lead = b.joined(lead, say(_('The biggest rise came between %(a)s and %(b)s.') if w.moved(on) > 0 else _('The biggest fall came between %(a)s and %(b)s.'), a=strong(w.day(on - 1)), b=strong(w.day(on))))
    moves = sorted((i for i in range(1, len(points)) if abs(w.moved(i)) >= 1), key=lambda i: abs(w.moved(i)), reverse=True)[:3]
    middle = len(points) // 2
    return b.screen('worth', money.compact(totals[-1]), '', lead, [
        b.plot(_('Net worth over the period'), [{'d': path['line'], 'kind': 'main'}], marks, [(0, w.day(0))] + [(path['points'][middle][0], w.day(middle))] * (len(points) > 4) + [(100, w.day(last))],
               name='worth', picks=path['points'], on=on, height=170),
        b.readout('worth', items, on), b.foot(_('Drag along the line, or tap it, to move between dates.')),
        b.head(_('Biggest moves')) if len(points) > 2 and moves else None,
        b.rows([{'title': _('%(a)s to %(b)s') % {'a': w.day(i - 1), 'b': w.day(i)}, 'text': _('Mostly %(category)s') % {'category': w.cause(i)} if w.cause(i) else '', 'amount': _signed(page, w.moved(i)),
                 'href': page.links.transactions(points[i - 1].day, points[i].day)} for i in moves]) if len(points) > 2 else None], exact=money.full(totals[-1]))


# ── How it got here ────────────────────────────────────────────────

def bridge(page: Page, w: Worth) -> dict | None:
    """From the first day to the last in steps: what was saved, the accounts whose value moved most, and the rest."""
    if page.filters_active or len(w.points) < 2:                     # (with a filter on, saving is only part of the picture)
        return None
    money, first, last = page.money, w.first, w.last
    start, end = first.day + timedelta(days=1), last.day             # (the first figure already has that day's money in it)
    change = last.total - first.total
    saved = page.facts.summarize(start, end).saved
    # (what was paid to a lender early is not here: it lowers the loan by as much)
    apart = ZERO if page.include_capital_events else page.facts.left_out(start, end)
    valued = {k: last.gains.get(k, ZERO) - first.gains.get(k, ZERO) for k in last.gains if k in first.gains and k in w.accounts}
    least = max(abs(change) * Decimal('0.05'), Decimal(1))
    named = [k for k in sorted(valued, key=lambda k: abs(valued[k]), reverse=True) if abs(valued[k]) >= least][:NAMED_STEPS]
    other = change - saved + apart - sum((valued[k] for k in named), ZERO)
    steps = [{'short': _('Saved'), 'name': _('Saved from income'), 'text': _('Income less spending, from %(day)s') % {'day': b.day_name(start, 'j M')}, 'value': saved, 'kind': 'saved'}]
    if apart >= 1:
        steps.append({'short': _('Big purchases'), 'name': _('Big purchases'), 'text': _('Kept out of your averages, so not in what you saved'), 'value': -apart, 'kind': 'apart'})

    def behind(k) -> bool:
        """Money went in and the value someone keeps for the account did not go up with it: that is not a loss."""
        return valued[k] < 0 and last.accounts.get(k, ZERO) >= first.accounts.get(k, ZERO)
    steps += [{'short': w.accounts[k].name, 'name': w.accounts[k].name, 'text': _('Money put in that its value does not show yet') if behind(k) else _('Change in its value'), 'behind': behind(k), 'value': valued[k], 'kind': 'value', 'href': reverse('account-detail', args=[w.accounts[k].uuid])} for k in named]
    if abs(other) >= 1:
        steps.append({'short': _('Other'), 'name': _('Other changes'), 'text': _('Loans paid down, goals, and smaller changes in value'), 'value': other, 'kind': 'other'})
    levels = [first.total]
    for s in steps:
        levels.append(levels[-1] + s['value'])
    low, high = min(levels), max(levels)
    span = high - low or Decimal(1)

    def at(value) -> float:
        return round(float((high - value) / span * 100), 2)
    columns = [{'label': b.day_name(first.day, 'j M'), 'text': money.compact(first.total), 'y': at(first.total), 'end': True, 'level': at(first.total)}]
    for s, before, after in zip(steps, levels, levels[1:]):
        columns.append({'label': s['short'], 'text': ('+' if s['value'] > 0 else '') + (money.short if len(steps) > 3 else money.compact)(s['value']), 'y': at(max(before, after)), 'height': round(float(abs(s['value']) / span * 100), 2), 'tone': 'brand' if s['value'] >= 0 else 'spend', 'level': at(after)})
    today = last.day >= page.today
    columns.append({'label': _('Today') if today else b.day_name(last.day, 'j M'), 'text': money.compact(last.total), 'y': at(last.total), 'end': True, 'level': at(last.total)})
    main = max(steps, key=lambda s: s['value'] if change > 0 else -s['value'])
    if abs(change) < 1:
        figure, unit, lead = _('The same'), '', _('What you saved and what changed in value cancelled out.')
    else:
        figure, unit = money.full(abs(change)), _('higher') if change > 0 else _('lower')
        lead = {'saved': say(_('Mostly %(what)s.'), what=strong(_('what you saved from your income') if change > 0 else _('spending more than came in'))),
                'apart': _('Mostly big purchases that are kept out of your averages.'),
                'value': say(_('Mostly money put into %(name)s that its value does not show yet.'), name=strong(main['name'])) if main.get('behind') else say(_('Most of it is %(name)s gaining value.') if change > 0 else _('Most of it is %(name)s losing value, which happens whether you spend or not.'), name=strong(main['name'])),
                'other': _('Most of it is from other changes: loans paid down, goals, and smaller changes in value.') if change > 0 else _('Most of it is from other changes: loans, goals, and smaller changes in value.')}[main['kind']]
    return b.screen('bridge', figure, unit, lead, [
        {'kind': 'steps', 'columns': columns, 'label': _('Net worth from the first day to the last, step by step')}, b.head(_('Step by step')),
        b.rows([{'title': b.day_name(first.day, 'j M Y'), 'amount': money.full(first.total)},
                *({'title': s['name'], 'text': s['text'], 'amount': _signed(page, s['value']), 'href': s.get('href', '')} for s in steps),
                {'title': _('Today') if today else b.day_name(last.day, 'j M Y'), 'amount': money.full(last.total), 'bold': True}])])


# ── Idle and growing ───────────────────────────────────────────────

def _month_of_spending(page: Page) -> Decimal:
    """What a month costs: over the period when it is a month or more, or else over the last six full months (one day of
    spending would make a small balance look like years of it)."""
    from .cashflow import monthly_spending
    if page.period.days < 28:
        from .facts import load_facts
        from .spendlog import MONTHS_BACK, add_months
        this = page.today.replace(day=1)
        months = [add_months(this, -i) for i in range(MONTHS_BACK, 0, -1)]
        facts = load_facts(page.user, months[0], this - timedelta(days=1), categories=page.categories, account_ids=page.account_ids)
        spent = [v for v in (facts.summarize(m, last_day(m)).spending for m in months) if v > 0]
        if spent:
            return sum(spent, ZERO) / len(spent)
    return monthly_spending(page)


def idle(page: Page, w: Worth) -> dict | None:
    money, last = page.money, w.last
    resting, growing = last.idle, last.growing
    total = resting + growing
    if total <= 0:
        return None
    share, monthly = resting / total * 100, _month_of_spending(page)
    cover = []
    if monthly > 0 and resting > 0:
        months = resting / monthly
        whole = int(min(months.to_integral_value(), COVER_CELLS))
        shown = f'{float(months):.0f}' if months >= 10 else f'{float(months):.1f}'
        text = say(_('It covers about %(n)s months of spending. Six months would be %(amount)s.'), n=strong(b.number(shown)), amount=strong(money.full(monthly * GOOD_COVER)))
        cover = [b.head(_('How long the idle part lasts')), {'kind': 'cover', 'cells': ['brand' if i < min(whole, GOOD_COVER) else 'soft' if i < whole else 'track' for i in range(COVER_CELLS)],
                                                                'left': _('6 months, a good cushion'), 'right': _('12 months'), 'text': text}]
    held = sorted(((w.accounts[k], v) for k, v in last.accounts.items() if k in w.accounts and v >= 1 and not is_liability(w.accounts[k].account_type)), key=lambda p: p[1], reverse=True)

    def of(key):
        return [(a, v) for a, v in held if group_of(a.account_type) in key]
    resting_rows = [{'icon': 'bi-wallet2' if a.account_type in ('CASH_WALLET', 'DIGITAL_WALLET', 'CASH') else 'bi-bank', 'title': a.name, 'amount': money.full(v), 'side': percent(v / resting * 100) if resting else '',
                     'bar': round(float(v / of(('cash',))[0][1] * 100), 1), 'bar_tone': 'budget', 'href': reverse('account-detail', args=[a.uuid])} for a, v in of(('cash',))[:LIST_ROWS]]
    types = {code: str(name) for _group, choices in ACCOUNT_TYPES for code, name in choices}
    kinds: dict[str, Decimal] = {}
    for a, v in of(('fixed', 'invest')):
        kinds[a.account_type] = kinds.get(a.account_type, ZERO) + v
    ranked = sorted(kinds.items(), key=lambda p: p[1], reverse=True)
    growing_rows = [{'icon': 'bi-safe' if group_of(code) == 'fixed' else 'bi-graph-up', 'title': _(types.get(code, code)), 'wrap': True, 'amount': money.full(v), 'side': percent(v / growing * 100) if growing else '',
                     'bar': round(float(v / ranked[0][1] * 100), 1), 'bar_tone': 'brand', 'href': page.links.accounts([code])} for code, v in ranked]
    return b.screen('idle', percent(share), _('sits idle'), say(_('%(amount)s is in bank accounts and cash, earning little or nothing.'), amount=strong(money.full(resting))), [
        {'kind': 'blocks', 'items': [{'name': n, 'share': percent(v / total * 100), 'amount': money.compact(v), 'grow': round(float(max(v / total * 100, Decimal(22))), 1), 'tone': t, 'href': page.links.accounts([a.account_type for a in w.accounts.values() if a.is_active and group_of(a.account_type) in g])}
                                     for n, v, t, g in ((_('Idle'), resting, 'idle', ('cash',)), (_('Growing'), growing, 'growing', ('fixed', 'invest'))) if v > 0]}, *cover,
        b.head(_('Idle'), money.full(resting)) if resting_rows else None, b.rows(resting_rows), b.head(_('Growing'), money.full(growing)) if growing_rows else None, b.rows(growing_rows)])


# ── What it's made of ──────────────────────────────────────────────

def mix(page: Page, w: Worth) -> dict:
    money, first, last = page.money, w.first, w.last
    keys = sorted((k for k in KEYS if any(abs(p.groups.get(k, ZERO)) >= 1 for p in w.points)), key=lambda k: last.held.get(k, ZERO), reverse=True)

    def row(key, good_up=True):
        sign = 1 if good_up else -1
        values = [p.groups.get(key, ZERO) * sign for p in w.points]
        diff = values[-1] - values[0]
        return {'title': w.labels[key], 'text': _('was %(amount)s') % {'amount': money.compact(values[0])}, 'amount': money.compact(values[-1]), 'side': ('+' if diff > 0 else '') + money.compact(diff) if abs(diff) >= 1 else _('No change'),
                'side_tone': _tone(diff, good_up), 'spark': b.spark(values), 'spark_tone': f'g_{key}'}
    held = sum(last.held.values(), ZERO)
    bars = [(w.day(i), b.split([(p.held.get(k, ZERO), f'g_{k}') for k in keys])) for i, p in ((0, first), (len(w.points) - 1, last)) if sum(p.held.values(), ZERO) > 0]
    moves = sorted(((k, last.groups.get(k, ZERO) - first.groups.get(k, ZERO)) for k in keys), key=lambda p: p[1])
    said = []
    if moves and moves[-1][1] >= 1:
        said.append(say(_('%(name)s grew the most, by %(amount)s.'), name=strong(w.labels[moves[-1][0]]), amount=strong(money.compact(moves[-1][1]))))
    if moves and moves[0][1] <= -1:
        said.append(say(_('%(name)s fell the most, by %(amount)s.'), name=strong(w.labels[moves[0][0]]), amount=strong(money.compact(-moves[0][1]))))
    top = keys[0] if keys else ''
    return b.screen('mix', percent(last.held.get(top, ZERO) / held * 100) if held > 0 else money.compact(ZERO), _('is %(name)s') % {'name': w.labels[top]} if held > 0 else _('owned'),
                    b.joined(*said) or _('Nothing moved much in this period.'), [
        {'kind': 'then_now', 'bars': [{'name': n, 'split': s} for n, s in bars]}, b.legend([(w.labels[k], f'g_{k}') for k in keys]),
        b.head(_('What you own'), _('each on its own scale')), b.rows([row(k) for k in keys]),
        *([b.head(_('What you owe')), b.rows([row('debt', False)])] if any(p.groups.get('debt', ZERO) for p in w.points) else []),
        b.foot(_('Other is money set aside for goals and loans that are not tied to an account.')) if 'other' in keys else None])


# ── What you owe ───────────────────────────────────────────────────

def _loans(page: Page, day) -> list:
    """The active loans as they stood on a day, with what was borrowed and what was left."""
    from ..models import Loan, annotate_loan_principal_totals
    past = day if day < page.today else None
    return list(annotate_loan_principal_totals(Loan.objects.filter(user=page.user, is_active=True, start_date__lte=day), as_of=past).order_by('start_date', 'id'))


def debt(page: Page, w: Worth, built: dict | None) -> dict | None:
    if not built:
        return None
    money = page.money
    owed = [-p.groups.get('debt', ZERO) for p in w.points]
    change = owed[-1] - owed[0]
    loans = _loans(page, w.last.day)
    lead = say(_('%(amount)s less than on %(day)s.') if change < 0 else _('%(amount)s more than on %(day)s.'), amount=strong(money.full(abs(change)), _tone(change, False)), day=w.day(0)) \
        if abs(change) >= 1 else say(_('The same as on %(day)s.'), day=w.day(0))
    blocks = []
    if len(owed) > 1 and max(owed) > min(owed):
        path = b.line_path(owed, min(owed), max(owed), len(owed))
        last = len(owed) - 1
        rise = max(range(1, len(owed)), key=lambda i: owed[i] - owed[i - 1])
        new = [loan for loan in loans if w.points[rise - 1].day < loan.start_date <= w.points[rise].day]
        marks = [b.mark(*path['points'][0], money.compact(owed[0]), under=owed[0] < owed[min(1, last)])]
        if new and owed[rise] > owed[rise - 1] and 0 < rise:
            lead = b.joined(lead, say(_('%(name)s was added in %(month)s.'), name=strong(new[0].name), month=b.day_name(new[0].start_date, 'F')))
            if rise < last and path['points'][rise][0] > 12:
                x, y = path['points'][rise]
                marks.append(b.mark(x, y, _('New loan, %(amount)s') % {'amount': money.compact(owed[rise])}, edge='start' if x < 50 else 'end'))
        marks.append(b.mark(*path['points'][last], money.compact(owed[-1]), bold=True, under=owed[-1] < owed[max(last - 1, 0)]))
        items = [{'title': w.day(i), 'amount': money.full(v), 'lines': [(_('Loans'), money.full(p.owed.get('loans', ZERO)), ''), (_('Credit cards'), money.full(p.owed.get('cards', ZERO)), '')]
                  + ([(_('Since the step before'), _signed(page, v - owed[i - 1]), _tone(v - owed[i - 1], False))] if i and abs(v - owed[i - 1]) >= 1 else [])} for i, (v, p) in enumerate(zip(owed, w.points))]
        blocks = [b.plot(_('What you owed over the period'), [{'d': path['line'], 'kind': 'owed'}], marks, [(0, w.day(0)), (100, w.day(last))], name='debt', picks=path['points'], on=last), b.readout('debt', items, last)]
    bars = []
    for loan in loans:
        borrowed, left = loan.total_principal - loan.undisbursed, loan.remaining_principal
        if borrowed <= 0:
            continue
        own, done = Money(loan.currency), max(min((borrowed - left) / borrowed * 100, Decimal(100)), ZERO)
        bars.append({'title': loan.name, 'side': own.full(left), 'width': round(float(done), 1), 'tone': 'good', 'left': _('%(pct)s paid off') % {'pct': percent(done)},
                     'right': _('of %(amount)s') % {'amount': own.full(borrowed)}, 'href': reverse('loan-detail', args=[loan.uuid])})
    cards = [(w.accounts[k], -v) for k, v in w.last.accounts.items() if k in w.accounts and w.accounts[k].account_type in CARD_CODES]
    return b.screen('debt', money.full(owed[-1]), '', lead if owed[-1] >= 1 else b.joined(_('Debt-free'), ''), [
        *blocks, b.head(_('How far along each loan is')) if bars else None, b.progress(bars), b.head(_('Credit cards')) if cards else None,
        b.rows([{'icon': 'bi-credit-card', 'title': a.name, 'text': '' if v >= 1 else _('Nothing owed'), 'amount': money.full(max(v, ZERO)), 'href': reverse('account-detail', args=[a.uuid])}
                for a, v in sorted(cards, key=lambda p: p[1], reverse=True)])])

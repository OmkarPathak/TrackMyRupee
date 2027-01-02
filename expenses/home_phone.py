"""What the detailed Home shows on a phone: what was spent and how it built up, three figures, and short lists.

``facts`` is worked out with the rest of the dashboard and cached with it, so it holds numbers and dates only. ``screen``
turns them into words and amounts on every request, in the language the page is read in.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal
from itertools import accumulate

from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from .analytics import blocks as b
from .analytics.facts import load_facts
from .analytics.links import CAPITAL_EVENT, EXPENSE, INCOME, TRANSFER, LinkBuilder
from .analytics.money import Money, percent
from .analytics.phone import line_path
from .templatetags.expense_extras import without_recurring_suffix
from .utils import translate_digits

ZERO = Decimal('0')
TOP_ROWS = 4
NEXT_ROWS = 3
BIGGEST_ROWS = 3
NEXT_DAYS = 31               # "Coming up" looks this far ahead
LONGEST_LINE = 400           # days: past this a line of days says little


def previous_dates(window: dict | None) -> tuple[date, date] | None:
    """The first and last day of the period before, from the filter the dashboard read it with."""
    if not window:
        return None
    if 'date__gte' in window:
        return window['date__gte'], window['date__lte']
    year, month = window['date__year'], window['date__month']
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def compared_until(before: tuple[date, date], start: date, end: date, last: int) -> date | None:
    """The last day of the period before to hold this one against, when this one is still running; None for all of it.
    ``last``: how many days in the latest one counted is (today, or an entry dated ahead). The cards of a larger screen and
    a phone both ask here, so that they never compare with different days."""
    if not 0 <= last < (end - start).days:
        return None
    return min(before[1], before[0] + timedelta(days=last))


def coming_up(schedules, today: date) -> list[dict]:
    last = today + timedelta(days=NEXT_DAYS)
    due = sorted((s for s in schedules if s.next_due_date and today <= s.next_due_date <= last),
                 key=lambda s: (s.next_due_date, s.description))
    return [{'name': s.description, 'amount': s.base_amount, 'date': s.next_due_date, 'kind': s.transaction_type,
             'category': s.category or '', 'uuid': s.uuid} for s in due[:NEXT_ROWS]]


def biggest(expenses) -> list[dict]:
    """The few largest expenses, as they were after any refund."""
    if expenses is None:
        return []
    from .refunds import NET_EXPENSE
    return [{'name': t, 'category': c or '', 'date': d, 'amount': a} for t, c, d, a in expenses.order_by().annotate(cost=NET_EXPENSE).filter(
        cost__gt=0).order_by('-cost', '-date', '-id').values_list('description', 'category', 'date', 'cost')[:BIGGEST_ROWS]]


def facts(user, *, start, end, before, today, spent, categories=(), account_ids=(), narrowed=False, schedules=(),
          budgeted=(), expenses=None) -> dict:
    """``narrowed``: a filter the daily facts do not know (payment method) is on, so there is no line and no comparison.
    ``budgeted``: the categories with a limit, the only ones a budget counts. ``expenses``: the period's, filtered."""
    out = {'start': start, 'end': end, 'before': before, 'coming': coming_up(schedules, today), 'biggest': biggest(expenses)}
    if narrowed or not start or not end or end < start or (end - start).days > LONGEST_LINE:
        return out
    daily = load_facts(user, before[0] if before else start, end, categories=categories, account_ids=account_ids)
    savings = daily.summarize(start, end).savings
    whole_payments = savings.count_loan_payments
    out['loan'] = (savings.loan_interest + savings.debt_repaid if whole_payments else savings.loan_interest, whole_payments)
    days = daily.daily_spending(start, end)
    if abs(sum(days, ZERO) - Decimal(str(spent or 0))) > 1:
        return out                                             # never a line that ends somewhere else than the figure over it
    last = max([(today - start).days] + [i for i, amount in enumerate(days) if amount])
    out['line'] = list(accumulate(days[:last + 1])) if last >= 0 else []
    if budgeted:
        first = daily.index(start)
        counted = [sum((v for k, v in (slot or {}).items() if k in budgeted), ZERO) for slot in daily.expense_cats[first:first + last + 1]]
        out['line_budgeted'] = list(accumulate(counted))
    if before:
        out['line_before'] = list(accumulate(daily.daily_spending(*before)))
        # a month still running is held against as many days of the one before (entries dated ahead are in the figure too)
        until = compared_until(before, start, end, last)
        out['partial'] = until is not None
        then = daily.summarize(before[0], until or before[1])
        out['then'] = {'spent': then.spending, 'income': then.income, 'invested': then.invested}
    return out


def _edge(x: float) -> str:
    return 'end' if x > 75 else 'start' if x < 25 else ''


def _under(line: dict) -> float:
    """How far down a label has to start to clear the line it stands under (the line rises to its end)."""
    return max(y for x, y in line['points'] if x >= line['end_x'] - 40)


def _axis(first: date, length: int) -> list[dict]:
    if length <= 32 and first.day == 1:
        places = [(round((day - 1) / (length - 1) * 100, 2), translate_digits(str(day))) for day in (1, 10, 20, length)]
    else:
        places = [(0, translate_digits(date_format(first, 'j M'))),
                  (100, translate_digits(date_format(first + timedelta(days=length - 1), 'j M')))]
    return [{'x': x, 'text': text, 'edge': _edge(x)} for x, text in places]


def _chart(raw: dict, money: Money) -> dict | None:
    """What was spent so far, day by day, over the period before (a dashed line)."""
    now, then = raw.get('line') or [], raw.get('line_before') or []
    top = max(now[-1:] + then[-1:] + [ZERO])
    if not now or top <= 0:
        return None
    length = max((raw['end'] - raw['start']).days + 1, len(then))
    if length < 7:
        return None
    line = line_path(now, 0, top, length)
    name = date_format(raw['start'], 'F') if raw['start'].day == 1 and length <= 31 else ''
    chart = {'line': line, 'text': f'{name} {money.full(now[-1])}'.strip(), 'edge': _edge(line['end_x']), 'axis': _axis(raw['start'], length),
             'under': bool(then) and now[-1] < then[-1] and _under(line) < 78}
    chart['text_y'] = _under(line) if chart['under'] else line['end_y']
    # room to the right of the line's end, where a wider screen has the label: the line before does not run under it
    chart['beside'] = bool(chart['under']) and chart['edge'] != 'end' and now[-1] - then[min(len(now), len(then)) - 1] <= top * Decimal('.03')
    if len(now) < 2:
        line['area'] = ''
    if then and then[-1] > 0:
        before = line_path(then, 0, top, length)
        name_before = _('Cycle before') if raw['start'].day != 1 else date_format(raw['before'][0], 'F')
        chart['before'] = {'line': before, 'text': f'{name_before} {money.full(then[-1])}', 'edge': _edge(before['end_x']),
                           'under': now[-1] >= then[-1] and _under(before) < 78}
        chart['before']['text_y'] = _under(before) if chart['before']['under'] else before['end_y']
    return chart


def _delta(raw: dict, spent: Decimal, money: Money) -> dict | None:
    then = raw.get('then')
    if not then or then['spent'] <= 0:
        return None
    diff = spent - then['spent']
    if raw['start'].day != 1:
        period = _('the same days of the cycle before') if raw['partial'] else _('the cycle before')
    else:
        month = date_format(raw['before'][0], 'F')
        period = _('the same days of %(month)s') % {'month': month} if raw['partial'] else month
    if abs(diff) < 1:
        return {'tone': 'flat', 'strong': '', 'text': _('about the same as %(compare)s') % {'compare': period}}
    less = diff < 0
    return {'tone': 'good' if less else 'bad', 'arrow': 'down' if less else 'up', 'strong': money.full(abs(diff)),
            'text': (_('less than %(compare)s') if less else _('more than %(compare)s')) % {'compare': period}}


def _against(now: Decimal, then: Decimal | None, money: Money) -> str:
    if not then or abs(now - then) < 1:
        return ''
    return (_('%(amount)s more') if now > then else _('%(amount)s less')) % {'amount': money.short(abs(now - then))}


def _loan_note(raw: dict, money: Money) -> str:
    loan, whole_payments = raw.get('loan') or (ZERO, False)
    if loan < 1:
        return ''
    text = _('Includes %(amount)s of loan payments') if whole_payments else _('Includes %(amount)s loan interest')
    return text % {'amount': money.full(loan)}


def _pace_chart(raw: dict, money: Money, budget: Decimal, spent: Decimal, ahead: Decimal, gone: int, days: int) -> dict | None:
    """What was spent, day by day, and where it is heading, against the budget (a dashed line across)."""
    line = (raw.get('line_budgeted') if budget > 0 else raw.get('line')) or []
    if not line or days < 7 or abs(line[-1] - spent) > 1 or spent <= 0:         # (never a line that ends at another amount)
        return None
    line = line[:max(gone, 1)] if gone < len(line) and abs(line[gone - 1] - spent) <= 1 else line
    running = len(line) < days
    top = max(budget, ahead if running else ZERO, spent) * Decimal('1.04')
    path = line_path(line, 0, top, days)
    lines = [{'d': path['area'], 'kind': 'area'}] if len(line) > 1 else []
    marks, end_y = [], path['end_y']
    if budget > 0:
        y = round(100 - float(budget / top) * 100, 2)
        lines.append({'d': f'M0,{y} L100,{y}', 'kind': 'plan', 'y': y})
        marks.append(b.mark(0, y, _('Budget %(amount)s') % {'amount': money.full(budget)}, dot=False, edge='start'))
    lines.append({'d': path['line'], 'kind': 'main'})
    label = (_('Today %(amount)s') if running else '%(amount)s') % {'amount': money.full(spent)}
    marks.append(b.mark(path['end_x'], end_y, label, bold=True, edge='start' if path['end_x'] < 30 else 'end',
                        under=budget > 0 and end_y < 70 and abs(end_y - lines[1 if len(line) > 1 else 0]['y']) < 16))
    if running and ahead > 0:
        over = budget > 0 and ahead > budget
        y = round(100 - float(ahead / top) * 100, 2)
        lines.append({'d': f"M{path['end_x']},{end_y} L100,{y}", 'kind': 'ahead' if over else 'ahead-ok'})
        marks.append(b.mark(100, y, money.full(ahead), tone='bad' if over else '', bold=True, edge='end', under=budget > 0 and not over and float((budget - ahead) / top) < .14))
    axis = [(a['x'], a['text']) for a in _axis(raw['start'], days)]
    return b.plot(_('Spending so far and where it is heading'), lines, marks, axis, height=180)


def pace(context: dict, raw: dict, money: Money, links: LinkBuilder, closer: str) -> dict:
    """The page behind "Spending pace": what can be spent a day from here, and where the period ends at this rate."""
    breakdown = context.get('salary_breakdown') or {}
    found = breakdown.get('spending_pace') or {}
    start, end = raw['start'], raw['end']
    budget, spent, aside, ahead = (Decimal(str(v or 0)) for v in (
        breakdown.get('total_monthly_budget'), found.get('spent'), found.get('unbudgeted'), found.get('projected_month_spend')))
    gone, days, left_days = (int(found.get(k) or 0) for k in ('days_elapsed', 'num_days', 'remaining_days'))
    average = spent / gone if gone else ZERO
    left = budget - spent
    open_ended = not start or not end                                            # all time: there is no end to head for
    figure, unit, stats = money.full(average), _('a day'), []
    if budget > 0 and not open_ended:
        if left_days and left > 0:
            figure = money.full(left / left_days)
            diff = ahead - budget
            lead = b.say(_('keeps you inside your budget. You are averaging %(average)s, so at this pace you go over by %(amount)s.') if diff >= 1 else
                         _('keeps you inside your budget. You are averaging %(average)s, so at this pace you finish with %(amount)s to spare.'),
                         average=b.strong(money.full(average)), amount=b.strong(money.full(abs(diff)), 'bad' if diff >= 1 else 'good'))
        else:
            figure, unit = money.full(abs(left)), _('over budget') if left < 0 else _('under budget')
            lead = b.say(_('You have spent %(spent)s of %(budget)s.'), spent=b.strong(money.full(spent)), budget=money.full(budget))
            if left_days:
                lead = b.joined(lead, b.say(ngettext('There is %(n)s day to go.', 'There are %(n)s days to go.', left_days), n=b.number(left_days)))
        stats = [(_('Left') if left >= 0 else _('Over'), money.full(abs(left)), '' if left >= 0 else 'bad')]
    elif spent <= 0:
        figure, unit, lead = money.full(0), _('spent'), _('Nothing was spent in this period.')
    elif left_days and not open_ended:
        lead = b.say(_('At this pace you will have spent about %(amount)s by %(day)s.'), amount=b.strong(money.full(ahead)), day=b.day_name(end, 'j F'))
    else:
        lead = b.say(_('That is %(amount)s in all.'), amount=b.strong(money.full(spent)))
    if left_days and not open_ended:
        stats.append((_('Days to go'), b.number(left_days), ''))
    change = found.get('burn_diff_pct')
    if change is not None and raw['before']:
        before = date_format(raw['before'][0], 'F') if start and start.day == 1 and raw['before'][0].day == 1 else _('the time before')
        stats.append((_('A day, against %(before)s') % {'before': before}, _('The same') if abs(change) < 1 else (_('%(pct)s more') if change > 0 else _('%(pct)s less')) % {
            'pct': percent(abs(change))}, '' if abs(change) < 1 else 'bad' if change > 0 else 'good'))
    ratio = breakdown.get('impulse_ratio')
    shares = [(ratio['planned_pct'], 'brand', _('Planned')), (ratio['impulse_pct'], 'soft', _('Unplanned'))] if ratio else []
    if start and end and start.day == 1 and start.month == end.month and start.year == end.year:
        when = b.day_name(start, 'F' if start.year == timezone.localdate().year else 'F Y')
    else:
        when = f"{b.day_name(start, 'j M')} – {b.day_name(end, 'j M Y')}" if not open_ended else _('All time')
    if left_days and not open_ended:
        when = _('%(period)s, day %(n)s of %(total)s') % {'period': when, 'n': b.number(gone), 'total': b.number(days)}
    return b.screen('pace', figure, unit, lead, [
        _pace_chart(raw, money, budget, spent, ahead, gone, days) if not open_ended else None,
        b.stats(stats) if stats else None,
        b.foot(_('%(amount)s went to categories without a limit, so it is not counted here.') % {'amount': money.full(aside)}) if budget > 0 and aside >= 1 else None,
        b.button(_('Set a budget'), reverse('budget')) if budget <= 0 else None,
        b.head(_('Planned and unplanned'), href=closer, link=_('Look closer')) if shares else None,
        b.split([(pct, tone) for pct, tone, _name in shares]) if shares else None,
        b.legend([(f'{name} {percent(pct)}', tone) for pct, tone, name in shares]) if shares else None,
        b.head(_('Biggest so far') if left_days else _('Biggest expenses')) if raw.get('biggest') else None,
        b.rows([{'raw': e['category'], 'title': without_recurring_suffix(e['name']) or _(e['category']), 'text': b.day_name(e['date'], 'j M'), 'amount': money.full(e['amount']),
                 'href': links.transactions(e['date'], e['date'], (EXPENSE,), category=e['category'] or None)} for e in raw.get('biggest') or []]),
    ], when=when)


def _when(day: date, today: date) -> str:
    left = (day - today).days
    if left <= 0:
        return _('Today')
    return _('Tomorrow') if left == 1 else ngettext('in %(n)s day', 'in %(n)s days', left) % {'n': translate_digits(str(left))}


def screen(context: dict, symbol: str) -> dict:
    """The words and amounts of the phone's Home, from the dashboard's context."""
    raw = context.get('phone_facts')
    if raw is None:
        return {}
    money, hero = Money(symbol), context['hero_metrics']
    spent, income, kept = (Decimal(str(hero[key] or 0)) for key in ('spent', 'income', 'saved'))
    invested = Decimal(str(context['total_investments'] or 0))
    then = raw.get('then') or {}
    links = LinkBuilder(context.get('selected_categories') or (), context.get('selected_accounts') or ())
    start, end = raw['start'], raw['end']
    dates = f'?time_period=custom&start_date={start.isoformat()}&end_date={end.isoformat()}' if start and end else '?time_period=all'

    def entries(types, category=None) -> str:
        return links.transactions(start or date(2000, 1, 1), end or date(2099, 12, 31), types, category=category)

    today = timezone.localdate()
    top = [c for c in context['category_limits'] if c['total'] > 0][:TOP_ROWS]
    largest = max([float(c['total']) for c in top] + [1.0])
    return {
        'pace': pace(context, raw, money, links, reverse('analytics') + dates + '#planned'),
        'amount': money.full(spent),
        'month': start if start and end and start.day == 1 and (end - start).days < 31 and end.month == start.month else None,
        'delta': _delta(raw, spent, money), 'chart': _chart(raw, money), 'loan_note': _loan_note(raw, money),
        'stats': [
            {'name': _('Income'), 'amount': money.compact(income), 'note': _against(income, then.get('income'), money),
             'href': entries([INCOME])},
            {'name': _('Invested'), 'amount': money.compact(invested), 'note': _against(invested, then.get('invested'), money),
             'href': entries([TRANSFER])},
            {'name': _('Kept'), 'amount': money.compact(kept), 'good': kept > 0,
             'note': _('%(pct)s of income') % {'pct': percent(kept / income * 100)} if income > 0 else '',
             'href': reverse('analytics-cashflow') + dates},
        ],
        'top': [{'name': c['name'], 'raw': c['name'], 'amount': money.full(c['total']),
                 'href': entries([EXPENSE, CAPITAL_EVENT], c['name']),
                 'share': percent(float(c['total']) / float(spent) * 100) if spent > 0 else '',
                 'width': round(float(c['total']) / largest * 100, 1)} for c in top],
        'everything': reverse('analytics') + dates + '#categories', 'analytics': reverse('analytics') + dates,
        'coming': [{'name': c['name'], 'date': translate_digits(date_format(c['date'], 'j M')), 'category': c['category'],
                    'when': _when(c['date'], today), 'income': c['kind'] == 'INCOME', 'move': c['kind'] == 'TRANSFER',
                    'amount': ('+' if c['kind'] == 'INCOME' else '') + money.full(c['amount']),
                    'href': reverse('recurring-edit', args=[c['uuid']])} for c in raw['coming']],
        'biggest': [{'name': without_recurring_suffix(e['name']) or _(e['category']), 'raw': e['category'],
                     'date': translate_digits(date_format(e['date'], 'j M')), 'amount': money.full(e['amount']),
                     'href': links.transactions(e['date'], e['date'], (EXPENSE,), category=e['category'] or None)} for e in raw.get('biggest') or []],
    }

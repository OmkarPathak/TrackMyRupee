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
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from .analytics.facts import load_facts
from .analytics.links import CAPITAL_EVENT, EXPENSE, INCOME, TRANSFER, LinkBuilder
from .analytics.money import Money, percent
from .analytics.phone import line_path
from .utils import translate_digits

ZERO = Decimal('0')
TOP_ROWS = 4
NEXT_ROWS = 3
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


def coming_up(schedules, today: date) -> list[dict]:
    last = today + timedelta(days=NEXT_DAYS)
    due = sorted((s for s in schedules if s.next_due_date and today <= s.next_due_date <= last),
                 key=lambda s: (s.next_due_date, s.description))
    return [{'name': s.description, 'amount': s.base_amount, 'date': s.next_due_date, 'kind': s.transaction_type,
             'category': s.category or '', 'uuid': s.uuid} for s in due[:NEXT_ROWS]]


def facts(user, *, start, end, before, today, spent, categories=(), account_ids=(), narrowed=False, schedules=()) -> dict:
    """``narrowed``: a filter the daily facts do not know (payment method) is on, so there is no line and no comparison."""
    out = {'start': start, 'end': end, 'before': before, 'coming': coming_up(schedules, today)}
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
    if before:
        out['line_before'] = list(accumulate(daily.daily_spending(*before)))
        # a month still running is held against as many days of the one before (entries dated ahead are in the figure too)
        out['partial'] = 0 <= last < (end - start).days
        until = min(before[1], before[0] + timedelta(days=last)) if out['partial'] else before[1]
        then = daily.summarize(before[0], until)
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

    top = [c for c in context['category_limits'] if c['total'] > 0][:TOP_ROWS]
    largest = max([float(c['total']) for c in top] + [1.0])
    return {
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
                    'income': c['kind'] == 'INCOME', 'move': c['kind'] == 'TRANSFER',
                    'amount': ('+' if c['kind'] == 'INCOME' else '') + money.full(c['amount']),
                    'href': reverse('recurring-edit', args=[c['uuid']])} for c in raw['coming']],
    }

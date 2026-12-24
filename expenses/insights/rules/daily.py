"""Small everyday facts for Today's note (see `engine.daily_note`). They are quieter than an insight, so they are only ever a
note: no other surface shows them. Each says one thing, in one sentence, that is true today."""
from __future__ import annotations

import calendar
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils.translation import gettext as _

from ...analytics.links import CAPITAL_EVENT, EXPENSE
from .. import sampling
from ..registry import rule
from ..types import Action, Insight, Kind, Module, Surface, Tone

D = Decimal
NOTE = frozenset({Surface.NOTE})
MIN_DAYS_IN = 5                 # before this a cycle is too young to compare
SHIFT, MATERIAL = D('0.1'), D('0.01')      # a move of a tenth of the category, and a hundredth of everything spent
ROOM = 3                        # categories that may each have a note, most used first
ROOM_USED = (20, 85)            # percent of the limit used: a hardly used limit says little, a nearly full one has its own insight


@rule(id='expenses.vs_last_time', module=Module.EXPENSES, surfaces=NOTE, needs={'facts'}, min_history=1,
      sample=sampling.default_sample)
def vs_last_time(ctx) -> list[Insight]:
    """The two categories furthest down and the one furthest up, against the same number of days into last month."""
    if ctx.elapsed_days < MIN_DAYS_IN:
        return []
    start, end = ctx.cycle
    before_start, before_last = ctx.cycle_of(ctx.keys_back(1)[0])
    before_end = min(before_start + timedelta(days=ctx.elapsed_days - 1), before_last)
    now = ctx.facts.summarize(start, ctx.today).categories
    before = ctx.facts.summarize(before_start, before_end).categories
    whole = sum(before.values(), D(0))
    moves = sorted((now[key] - was, key) for key, was in before.items()
                   if was > 0 and now.get(key, D(0)) > 0             # nothing yet is a bill not paid yet, not a saving
                   and abs(now[key] - was) >= max(SHIFT * was, MATERIAL * whole))
    out = []
    for delta, key in [m for m in moves if m[0] < 0][:2] + [m for m in moves if m[0] > 0][-1:]:
        name, up = ctx.facts.names.get(key, key), delta > 0
        args = {'category': name, 'amount': ctx.fmt.approx(abs(delta))}
        out.append(Insight(
            rule_id='expenses.vs_last_time', module=Module.EXPENSES, kind=Kind.PATTERN, tone=Tone.CALM if up else Tone.POSITIVE,
            priority=30 if up else 38, icon='arrow-up-right' if up else 'arrow-down-right',
            title=(_('%(category)s is a bit higher') if up else _('%(category)s is a bit lower')) % {'category': ctx.fmt.short(name)},
            message=(_('%(category)s is %(amount)s higher than this time last month.') if up else
                     _('%(category)s is %(amount)s lower than this time last month.')) % args,
            action=Action(_('See the entries'), ctx.links.transactions(start, ctx.today, types=(EXPENSE,), category=name)),
            dedupe_key=f"{'up' if up else 'down'}:{key[:50]}:{ctx.key:%Y-%m}", valid_until=end, surfaces=NOTE,
            numbers={'category': key, 'amount': str(abs(delta))}))
    return out


@rule(id='expenses.top_category', module=Module.EXPENSES, surfaces=NOTE, needs={'facts'}, sample=sampling.default_sample)
def top_category(ctx) -> list[Insight]:
    """Where the largest part of the month's spending went."""
    start, end = ctx.cycle
    spent = {k: v for k, v in ctx.facts.summarize(start, ctx.today).categories.items() if v > 0}
    if ctx.elapsed_days < MIN_DAYS_IN or len(spent) < 3:
        return []
    key = max(spent, key=lambda k: (spent[k], k))
    name = ctx.facts.names.get(key, key)
    return [Insight(
        rule_id='expenses.top_category', module=Module.EXPENSES, kind=Kind.OBSERVATION, tone=Tone.CALM, priority=22, icon='pie-chart',
        title=_('Where most of it went'),
        message=_('%(category)s is the largest part of your spending so far this month, about %(pct)s.') % {
            'category': name, 'pct': ctx.fmt.percent(spent[key] / sum(spent.values(), D(0)) * 100)},
        action=Action(_('See the entries'), ctx.links.transactions(start, ctx.today, types=(EXPENSE,), category=name)),
        dedupe_key=f'{key[:50]}:{ctx.key:%Y-%m}', valid_until=end, surfaces=NOTE, numbers={'category': key})]


@rule(id='budgets.room_left', module=Module.BUDGETS, surfaces=NOTE, needs={'budgets'}, sample=sampling.default_sample)
def room_left(ctx) -> list[Insight]:
    """What a limit still has in it, for how many days. One note for each of a few categories."""
    page, (start, end) = ctx.budgets, ctx.cycle
    days = (end - ctx.today).days
    if page.get('phase') != 'current' or days < 2:
        return []
    rows = [r for r in page['categories'] if r['limit'] and r['percent'] is not None and ROOM_USED[0] <= r['percent'] < ROOM_USED[1]]
    rows.sort(key=lambda r: (-r['percent'], r['name']))
    return [Insight(
        rule_id='budgets.room_left', module=Module.BUDGETS, kind=Kind.PROGRESS, tone=Tone.CALM, priority=32 - n, icon='wallet2',
        title=_('Room left in a limit'),
        message=_('%(category)s has %(left)s left for the next %(days)s days.') % {
            'category': r['name'], 'left': ctx.fmt.approx(r['remaining']), 'days': ctx.fmt.number(days)},
        action=Action(_('See the entries'), ctx.links.transactions(start, end, types=(EXPENSE, CAPITAL_EVENT), category=r['name'])),
        dedupe_key=f"{r['uuid']}:{ctx.key:%Y-%m}", valid_until=end, surfaces=NOTE,
        numbers={'category': r['name'], 'left': r['remaining']}) for n, r in enumerate(rows[:ROOM])]


@rule(id='calendar.quiet_days', module=Module.CALENDAR, surfaces=NOTE, needs={'nothing_days'}, requires={'nothing_days'},
      sample=sampling.default_sample)
def quiet_days(ctx) -> list[Insight]:
    """Days of the calendar month (as the check-in counts them) the person said they spent nothing on."""
    count = ctx.nothing_days
    if count < 2:
        return []
    return [Insight(
        rule_id='calendar.quiet_days', module=Module.CALENDAR, kind=Kind.OBSERVATION, tone=Tone.POSITIVE, priority=26, icon='calendar3',
        title=_('Days with nothing spent'),
        message=_('%(n)s days this month had nothing spent.') % {'n': ctx.fmt.number(count)},
        action=Action(_('Open the calendar'), reverse('calendar')),
        dedupe_key=f'{ctx.today:%Y-%m}', surfaces=NOTE, numbers={'days': count},
        valid_until=ctx.today.replace(day=calendar.monthrange(ctx.today.year, ctx.today.month)[1]))]

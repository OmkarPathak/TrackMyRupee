"""How a person is greeted: an opening with their name in it ("Rise and shine, Name!"), and a few words after it: warm most of the time, now and then a joke, or a word about
the day or the salary. Never a number.

A line is chosen once for each part of the day, so it stays put from page to page. Nobody gets a joke while they are over
budget. What that takes is read from the records and kept until the next save (user_cached)."""
import hashlib
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from typing import NamedTuple

from django.utils.translation import gettext as _


class Facts(NamedTuple):
    limit: Decimal = Decimal(0)        # this budget month's limits, as the Budget page adds them up
    spent: Decimal = Decimal(0)        # of what has a limit
    salary: bool = False               # came in today or yesterday

    @property
    def over(self) -> bool:
        return self.limit > 0 and self.spent > self.limit


def part_of_day(hour: int) -> str:
    return 'morning' if 5 <= hour < 12 else 'afternoon' if 12 <= hour < 17 else 'evening' if 17 <= hour < 23 else 'night'


def openings(part: str) -> list[str]:
    return {
        'morning': [_('Good morning, %(name)s'), _('Rise and shine, %(name)s!'), _('Morning, %(name)s'), _('Ready for a new day, %(name)s?')],
        'afternoon': [_('Good afternoon, %(name)s'), _('Hope your day is going well, %(name)s'), _('Happy afternoon, %(name)s'),
                      _('Taking a midday break, %(name)s?')],
        'evening': [_('Good evening, %(name)s'), _('Unwinding for the day, %(name)s?'), _('Hope you had a great day, %(name)s'), _('Evening, %(name)s')],
        'night': [_('Burning the midnight oil, %(name)s?'), _('Up late, %(name)s?'), _('Still awake, %(name)s?')],
    }[part]


def opening(user, now) -> tuple[str, str, str]:
    """What comes before the name, the name, and what comes after it, so that the page can set the name apart. Somebody who has
    not given a first name is greeted without one: a username is often an address or has numbers in it."""
    part = part_of_day(now.hour)
    words = openings(part)
    number = int(hashlib.md5(f'hello:{user.pk}:{now.date()}:{part}'.encode()).hexdigest(), 16)
    before, _name, after = words[number % len(words)].partition('%(name)s')
    name = (user.first_name or '').strip()
    return (before, name, after) if name else (before.rstrip(' ,') + after, '', '')


def warm(part: str) -> list[str]:
    return {
        'morning': [_('Fresh day, fresh ledger.'), _('A good day to keep track.'), _('Hope today is easy on the wallet.')],
        'afternoon': [_('Nice to have you back.'), _('A quick note now saves guessing later.'), _('Good to see you.')],
        'evening': [_("Let's see how today went."), _('A minute now, and today is sorted.'), _('Time to put your feet up.')],
        'night': [_('One last look, then sleep.'), _('A quiet hour to catch up.'), _('All written down for today?')],
    }[part]


def quirky(part: str) -> list[str]:
    return {
        'morning': [_('Chai first, then expenses?'), _('Your wallet is still asleep. Shh.')],
        'afternoon': [_('Lunch counts. Yes, dessert too.'), _("Your wallet called. It's doing fine.")],
        'evening': [_('The cart can wait till tomorrow.'), _('Snacks are an expense too. Sorry.')],
        'night': [_('Your money is asleep already.'), _('Late-night shopping? Just asking.')],
    }[part]


def about_the_day(today: date) -> list[str]:
    left = monthrange(today.year, today.month)[1] - today.day
    if today.day == 1:
        return [_('New month, clean page.')]
    if left == 0:
        return [_('Last day of the month. You made it.')]
    if left <= 3:
        return [_('Almost month end. Hang in there.')]
    return {0: [_('New week, clean slate.')], 4: [_('Friday. Your wallet has been warned.')],
            5: [_('Weekend mode. Be brave, wallet.')], 6: [_('Sunday. Spend it slowly.')]}.get(today.weekday(), [])


def about_the_money(facts: Facts) -> list[str]:
    return [_("Salary's in. Act natural.")] if facts.salary else []


def read_facts(user, today: date) -> Facts:
    from .budget_resolver import effective_limits_by_name
    from .budget_cycle import current_budget_month
    from .budgets import has_limit, monthly_spend_by_category
    from .models import Income

    month = current_budget_month(user, today)
    limits = {name: limit for name, limit in effective_limits_by_name(user, month).items() if has_limit(limit)}
    spent = monthly_spend_by_category(user, month.year, month.month)[0] if limits else {}
    return Facts(limit=sum(limits.values(), Decimal(0)), spent=sum((spent.get(name, Decimal(0)) for name in limits), Decimal(0)),
                 salary=Income.objects.filter(user=user, source_type='Salary', date__range=(today - timedelta(days=1), today)).exists())


def choose(seed: str, part: str, today: date, facts) -> str:
    """The line for this part of the day. ``facts`` is a function, called only when the line depends on them; it gives None
    when they cannot be had cheaply, and then nothing that needs them is said."""
    number = int(hashlib.md5(seed.encode()).hexdigest(), 16)
    turn, number = number % 10, number // 10
    lines = []
    if turn in (0, 1):
        lines = about_the_day(today)
    elif turn in (2, 3, 4, 5):
        known = facts()
        if known and not known.over:
            lines = about_the_money(known) if turn in (2, 3) else quirky(part)
    elif turn == 6 and today.day == 1:
        lines = about_the_day(today)
    lines = lines or warm(part)
    return lines[number % len(lines)]


def line(user, now) -> str:
    from .cache_utils import page_cache_enabled, user_cached

    today, part = now.date(), part_of_day(now.hour)

    def facts():
        if not page_cache_enabled():                         # (only read where the answer is kept: the line is on every page)
            return None
        return user_cached(user.pk, 'greeting', (today,), 6 * 3600, lambda: read_facts(user, today))
    return choose(f'{user.pk}:{today}:{part}', part, today, facts)

"""Greetings, seasonal reminders and a monthly look at the money: what is said on which day.

Everything here is a fixed date. Most festivals move each year, so ``FESTIVALS`` lists the day for each one: add the next year's
row when it is known (the morning job writes a warning when the coming year is missing). To add a festival, add a column.

Nothing here has a figure or an account in it, so it can be read on a lock screen. One switch in Settings turns all of it off.
"""
from __future__ import annotations

import calendar
import logging
from datetime import date, timedelta
from urllib.parse import urlencode

from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from .alerts import Alert, _day, _short_name
from .utils import translate_digits

logger = logging.getLogger(__name__)

# The day most of India keeps it. (Eid depends on the moon, so its message names no day.)
FESTIVALS = {
    2027: {'holi': date(2027, 3, 22), 'eid': date(2027, 3, 10), 'rakhi': date(2027, 8, 17), 'diwali': date(2027, 10, 29)},
    2028: {'holi': date(2028, 3, 11), 'eid': date(2028, 2, 27), 'rakhi': date(2028, 8, 5), 'diwali': date(2028, 10, 17)},
    2029: {'holi': date(2029, 3, 1), 'eid': date(2029, 2, 15), 'rakhi': date(2029, 8, 23), 'diwali': date(2029, 11, 5)},
    2030: {'holi': date(2030, 3, 20), 'eid': date(2030, 2, 5), 'rakhi': date(2030, 8, 13), 'diwali': date(2030, 10, 26)},
}
FESTIVAL_DAYS = 3               # said this many days ahead, while there is still time to set a limit
WINDOW = 3                      # a day with a message stays open this long, in case the job misses a morning
SPEND_FROM, CALENDAR_FROM, NETWORTH_FROM = 3, 11, 20        # the monthly looks, spread over the month


def _on(today: date, month: int, day: int) -> bool:
    return today.month == month and day <= today.day < day + WINDOW


def _greeting(kind, slug, title, text, link, do, expires) -> Alert:
    return Alert(kind, slug, title[:255], text, link, type='SYSTEM', do=do, expires=expires)


def festivals_missing(today: date) -> bool:
    """Whether the table has run out: the coming year has no row and is less than three months away."""
    return (today + timedelta(days=90)).year not in FESTIVALS


def new_year(user, today: date) -> list[Alert]:
    if not _on(today, 1, 1):
        return []
    name = _short_name(user.first_name, 30)
    return [_greeting(
        'newyear', f'newyear-{today.year}', _('Happy New Year, %(name)s') % {'name': name} if name else _('Happy New Year'),
        _('A clean page for %(year)s. Add every expense as it happens, starting with today’s, and you will always know where your '
          'money goes.') % {'year': translate_digits(str(today.year))},
        reverse('expense-create'), 'add', date(today.year, 1, WINDOW))]


def festivals(today: date) -> list[Alert]:
    days = {**FESTIVALS.get(today.year, {}), 'christmas': date(today.year, 12, 25)}
    out = []
    for key, day in days.items():
        if not 0 < (day - today).days <= FESTIVAL_DAYS:
            continue
        when = {'day': _day(day, today)}
        title, text = {
            'holi': lambda: (_('Holi is on %(day)s') % when, _('Colours, sweets, maybe a trip home. Set a limit now and enjoy it without '
                                                               'thinking about money.')),
            'eid': lambda: (_('Eid is almost here'), _('New clothes, sweets, gifts for the little ones. Set a limit now and enjoy it without '
                                                       'thinking about money.')),
            'rakhi': lambda: (_('Raksha Bandhan is on %(day)s') % when, _('A gift, sweets, maybe a trip home. Set a limit now and enjoy it '
                                                                         'without thinking about money.')),
            'diwali': lambda: (_('Diwali is on %(day)s') % when, _('Lights, sweets, gifts. Set a limit before you shop and enjoy it without '
                                                                  'thinking about money.')),
            'christmas': lambda: (_('Christmas is on %(day)s') % when, _('Gifts, cake, maybe a year-end trip. Set a limit now and enjoy it '
                                                                        'without thinking about money.')),
        }[key]()
        out.append(_greeting('festival', f'festival-{key}-{day.year}', title, text, reverse('budget'), 'limit', day))
    return out


def _between(name: str, start: date, end: date) -> str:
    return reverse(name) + '?' + urlencode({'time_period': 'custom', 'start_date': start.isoformat(), 'end_date': end.isoformat()})


def seasons(today: date) -> list[Alert]:
    """The Indian financial year: its last two weeks, its first days, and the weeks before tax returns are due."""
    year = today.year
    if _on(today, 3, 15):
        return [_greeting('season', f'season-year-end-{year}', _('The financial year ends on 31 March'),
                          _('If you invest to save tax, about two weeks are left. See what came in and what you put aside this year.'),
                          _between('analytics-cashflow', date(year - 1, 4, 1), date(year, 3, 31)), 'cashflow', date(year, 3, 31))]
    if _on(today, 4, 1):
        return [_greeting('season', f'season-year-start-{year}', _('The new financial year is here'),
                          _('A good moment to go over your monthly limits and start fresh.'), reverse('budget'), 'limit', date(year, 4, 10))]
    if _on(today, 7, 15):
        return [_greeting('season', f'season-returns-{year}', _('Tax returns are usually due by 31 July'),
                          _('Your income and spending for the whole financial year are in one place, ready to look at.'),
                          _between('analytics-cashflow', date(year - 1, 4, 1), date(year, 3, 31)), 'cashflow', date(year, 7, 31))]
    return []


def looks(today: date, schedules, *, spent_last_month: bool, accounts: int) -> list[Alert]:
    """Three looks a month, a week or more apart, each only for someone who has something to see there."""
    tag, month_end = f'{today.year}-{today.month}', today.replace(day=calendar.monthrange(today.year, today.month)[1])
    if SPEND_FROM <= today.day < SPEND_FROM + WINDOW and spent_last_month:
        end = today.replace(day=1) - timedelta(days=1)
        return [_greeting('spendlook', f'look-spend-{tag}', _('Your %(month)s is ready to look at') % {'month': date_format(end, 'F')},
                          _('See where your money went, and what changed from the month before.'),
                          _between('analytics', end.replace(day=1), end), 'analytics', today + timedelta(days=7))]
    if CALENDAR_FROM <= today.day < CALENDAR_FROM + WINDOW:
        from .calendar_data import occurrences
        n = sum(len(occurrences(rt, today, month_end)) for rt in schedules)
        if n:
            return [_greeting('calendarlook', f'look-calendar-{tag}', ngettext(
                '%(n)s scheduled entry is still to come this month', '%(n)s scheduled entries are still to come this month', n) % {
                    'n': translate_digits(str(n))}, _('Your calendar shows the day each one lands on.'), reverse('calendar'), 'calendar', month_end)]
    if NETWORTH_FROM <= today.day < NETWORTH_FROM + WINDOW and accounts:
        title, text = ((_('How is your net worth doing?'), _('See what you own, what you owe, and which way it is moving.')) if today.month % 2 else
                       (_('Are your balances up to date?'), _('A quick check keeps your net worth right. See how it has moved this month.')))
        return [_greeting('networthlook', f'look-networth-{tag}', title, text, reverse('analytics-networth'), 'networth', month_end)]
    return []

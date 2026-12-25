"""Which days are filled in, the "How was today?" check-in, and what the 9 pm reminder says about it.

A day is filled when it has an entry the Calendar counts, or when the person said they spent nothing on it. Blank days before
they joined and before their first entry are not theirs to fill, so they are left out. (static/js/day_log.js applies the same
rule to the month the Calendar page has already drawn.)
"""
from __future__ import annotations

import calendar
import time
from datetime import date, timedelta

from django.core import signing
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from .calendar_data import logged_days
from .models import Expense, NothingSpentDay
from .utils import translate_digits

ASK_DAYS = 7                    # only a blank day of the last week is asked about
EVENING = 18                    # before this hour the day is not over, so Home does not ask about it
QUIET_AFTER = 7                 # nights without an answer, after which the reminder comes once a week
ANSWER_SALT = 'day-check-answer'
ANSWER_MAX_AGE = 2 * 24 * 3600

FILLED = ('logged', 'nothing')


def month_days(user, day: date, today: date, extra=()) -> dict[date, str]:
    """{date: state} for the month `day` is in. States: logged, nothing, blank, today (nothing yet), future, before.

    `extra` are days to treat as "spent nothing" without their being saved (the read-only demo account)."""
    first = day.replace(day=1)
    last = day.replace(day=calendar.monthrange(day.year, day.month)[1])
    logged = logged_days(user, first, last)
    nothing = set(NothingSpentDay.objects.filter(user=user, date__range=(first, last)).values_list('date', flat=True)) | set(extra)
    start = min([timezone.localdate(user.date_joined), *(d for d in logged | nothing if first <= d <= last)])
    states = {}
    for n in range((last - first).days + 1):
        d = first + timedelta(days=n)
        if d > today:
            states[d] = 'future'
        elif d in logged:
            states[d] = 'logged'
        elif d in nothing:
            states[d] = 'nothing'
        elif d < start:
            states[d] = 'before'
        else:
            states[d] = 'today' if d == today else 'blank'
    return states


def is_filled(user, day: date) -> bool:
    return bool(logged_days(user, day, day)) or NothingSpentDay.objects.filter(user=user, date=day).exists()


def counts(states: dict[date, str], today: date) -> dict:
    """How many days of the month are filled, out of those lived so far (`total`) and of the whole month (`goal`)."""
    lived = [s for d, s in states.items() if d <= today and s != 'before']
    return {'filled': sum(s in FILLED for s in lived), 'total': len(lived), 'goal': sum(s != 'before' for s in states.values())}


def recent_days(user, today: date, extra=()) -> tuple[dict[date, str], dict[date, str]]:
    """(this month's days, those together with last month's when the week reaches back into it)."""
    month = month_days(user, today, today, extra)
    reach = today - timedelta(days=ASK_DAYS)
    if reach.month == today.month:
        return month, month
    return month, {**month_days(user, reach, today, extra), **month}


def spend_tomorrow(user, today: date) -> str:
    """What is safe to spend tomorrow, worked out like Home's figure and written the same way. '' when there is none to give:
    no budget, a budget that is used up, or a new budget month starting tomorrow."""
    from .dashboard_simple import budget_spending, cycle_of, safe_to_spend
    from .templatetags.digit_filters import compact_money

    start, end = cycle_of(user, today)
    if today >= end:
        return ''
    budget, spent, _unbudgeted = budget_spending(user, today)
    figure = safe_to_spend(user, today + timedelta(days=1), spent=spent, cycle=(start, end), budget=budget)
    if figure['status'] not in ('on_track', 'ahead') or figure['safe_today'] <= 0:
        return ''
    return str(translate_digits(compact_money(figure['safe_today'], user.profile.currency)))


def _weekday(day: date) -> str:
    return date_format(day, 'l')


def _state_label(state: str) -> str:
    return {'logged': _('Logged'), 'nothing': _('Spent nothing'), 'blank': _('Blank'), 'today': _('Nothing added yet')}.get(state, '')


def _filled_text(tally: dict, day: date, today: date) -> str:
    """How much of `day`'s month is filled, naming the month when it is not this one."""
    filled, total = tally['filled'], tally['total']
    if (day.year, day.month) == (today.year, today.month):
        return ngettext('%(filled)s of %(total)s day this month', '%(filled)s of %(total)s days this month', total) % {
            'filled': filled, 'total': total}
    return ngettext('%(filled)s of %(total)s day in %(month)s', '%(filled)s of %(total)s days in %(month)s', total) % {
        'filled': filled, 'total': total, 'month': date_format(day, 'F')}


def _done_text(tally: dict, day: date, today: date) -> tuple[str, str]:
    """The title and the line under it once a day is filled. `tally` is that of `day`'s month."""
    filled, total, goal, month = tally['filled'], tally['total'], tally['goal'], date_format(day, 'F')
    if filled < total:
        title = _('Today is filled') if day == today else _('%s is filled') % _weekday(day)
        return title, _filled_text(tally, day, today)
    if filled == goal:
        return _('Every day is filled'), _('%s is complete.') % month
    left = goal - filled
    more = ngettext('%(n)s more day completes %(month)s.', '%(n)s more days complete %(month)s.', left) % {'n': left, 'month': month}
    return _('Every day is filled'), _('%(filled)s of %(total)s.') % {'filled': filled, 'total': total} + ' ' + more


def _fillers(user, day: date) -> int:
    """Each expense on the day, and one more if anything else fills it (other entries, or "spent nothing")."""
    other = bool(logged_days(user, day, day, expenses=False)) or NothingSpentDay.objects.filter(user=user, date=day).exists()
    return Expense.objects.filter(user=user, date=day).count() + int(other)


def status(user, today: date, day: date | None = None, *, hour: int = 0, extra=(), tomorrow: bool = False) -> dict:
    """Everything the week card on Home and the check-in show, as plain text. `day` is the day being asked about."""
    month, days = recent_days(user, today, extra)
    oldest = today - timedelta(days=ASK_DAYS)
    if day is None or not oldest <= day <= today:
        day = today
    tally = counts(month, today)
    monday = today - timedelta(days=today.weekday())
    week = []
    for d in (monday + timedelta(days=n) for n in range(7)):
        state = days.get(d, 'future')
        week.append({'iso': d.isoformat(), 'name': date_format(d, 'D'), 'num': d.day, 'state': state,
                     'label': _state_label(state), 'now': d == today})

    blank = max((d for d, s in days.items() if s == 'blank' and d >= oldest), default=None)
    ask = None
    if days[today] == 'today' and hour >= EVENING:
        ask = {'iso': today.isoformat(), 'text': _('Nothing logged today.')}
    elif blank:
        ask = {'iso': blank.isoformat(), 'text': _('%s is blank.') % date_format(blank, 'D, j M')}

    # a day of last month is reported against last month
    same_month = (day.year, day.month) == (today.year, today.month)
    of_day = tally if same_month else counts(month_days(user, day, today, extra), today)
    title, note = _done_text(of_day, day, today)
    return {
        'day': day.isoformat(), 'day_text': date_format(day, 'l j F'), 'is_open': days.get(day) not in FILLED,
        'question': _('How was today?') if day == today else _('How was %s?') % _weekday(day),
        'week': week, **tally,
        'filled_text': ngettext('%(filled)s of %(total)s day filled', '%(filled)s of %(total)s days filled', tally['total']) % tally,
        'ask': ask,
        'blank': {'iso': blank.isoformat(), 'text': _('%s is still blank.') % date_format(blank, 'D, j M')} if blank else None,
        # how many things fill that day: tells the drawer whether what was just added is what filled it
        'entries': _fillers(user, day),
        'done_title': title, 'done_note': note, 'done_state': days.get(day, ''), 'done_whole': of_day['filled'] == of_day['total'],
        'tomorrow': spend_tomorrow(user, today) if tomorrow and days[today] in FILLED else '',
    }


def mark(user, day: date, on: bool) -> None:
    """Remember, or take back, that nothing was spent on `day`."""
    if on:
        NothingSpentDay.objects.get_or_create(user=user, date=day)
    else:
        NothingSpentDay.objects.filter(user=user, date=day).delete()


# ── The 9 pm reminder ────────────────────────────────────────────────────────────────────────

def nights_unanswered(user, today: date) -> int:
    """How many nights, tonight included, since they last added an expense or said they spent nothing. An expense that a
    schedule posted by itself is not an answer."""
    typed = Expense.objects.filter(user=user).exclude(description__endswith='(Recurring)')
    said = NothingSpentDay.objects.filter(user=user)
    latest = [qs.order_by('-created_at').values_list('created_at', flat=True).first() for qs in (typed, said)]
    return (today - max(timezone.localdate(when) for when in (*latest, user.date_joined) if when)).days


def answer_token(user, day: date, issued: int | None = None) -> str:
    """Lets the notification answer for this one person and day. Its buttons work from the service worker, where there is no
    page to take a CSRF token from, and have to work when the person has been signed out too.

    `issued` is when the reminder was sent. A reply's token carries it over, so answering cannot keep one alive."""
    return signing.dumps({'u': user.pk, 'd': day.isoformat(), 't': issued or int(time.time())}, salt=ANSWER_SALT, compress=True)


def read_answer_token(token: str) -> tuple[int, date, int] | None:
    try:
        data = signing.loads(token, salt=ANSWER_SALT, max_age=ANSWER_MAX_AGE)
        issued = int(data['t'])
        if time.time() - issued > ANSWER_MAX_AGE:
            return None
        return int(data['u']), date.fromisoformat(data['d']), issued
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        return None


def _notification(user, day: date, head: str, body: str, actions=(), issued=None) -> dict:
    """What the service worker shows. `day_check` is what it needs to answer from the notification itself."""
    url = f"{reverse('day-check')}?day={day.isoformat()}"
    payload = {'head': translate_digits(head), 'body': translate_digits(body), 'url': url, 'tag': f'day-check-{day.isoformat()}'}
    if actions:
        labels = {'nothing': _('Spent nothing'), 'add': _('Add one'), 'undo': _('Undo')}
        payload['actions'] = [{'action': a, 'title': labels[a]} for a in actions]
        payload['day_check'] = {
            'answer_url': reverse('day-check-answer'), 'token': answer_token(user, day, issued), 'add_url': f'{url}&add=1',
            'failed': {'head': _("We couldn't save that"), 'body': _('Tap to open the app and answer there.')}}
    return payload


def question_text(amount: str) -> str:
    if amount:
        return _('Nothing logged yet. If you spent nothing, you can spend %s tomorrow.') % amount
    return _('Nothing logged yet. A day with nothing spent counts too.')


def _amount_shown(user, day: date, today: date) -> str:
    return spend_tomorrow(user, today) if day == today and user.profile.reminder_amounts else ''


def reminder(user, today: date) -> dict | None:
    """Tonight's reminder for someone, in the language that is active, or None when they should be left alone."""
    month, days = recent_days(user, today)
    if days[today] != 'today':
        return None                                              # filled: an entry of any kind, or "spent nothing"
    nights = nights_unanswered(user, today)
    if nights >= QUIET_AFTER:
        if nights % QUIET_AFTER:
            return None
        return _notification(user, today, _('%s is still here') % date_format(today, 'F'),
                             _('Fill in what you remember. The rest can stay blank.'))
    tally = counts(month, today)
    if tally['total'] == tally['goal'] > 1 and tally['filled'] == tally['goal'] - 1:
        return _notification(user, today, _('One day left to complete %s') % date_format(today, 'F'),
                             _('%(filled)s of %(goal)s days are filled. How was today?') % tally, ('nothing', 'add'))
    run = 1
    while days.get(today - timedelta(days=run)) == 'blank':
        run += 1
    if run > 1:                                                  # (no buttons: "spent nothing" would not say which day)
        if run == 2:
            body = _('%(first)s and %(second)s are blank. It takes a few seconds.') % {
                'first': _weekday(today - timedelta(days=1)), 'second': _weekday(today)}
        else:
            body = _('The last %s days are blank. It takes a few seconds.') % run
        return _notification(user, today, _('Two quick days to fill') if run == 2 else _('%s quick days to fill') % run, body)
    return asked(user, today, today)


def asked(user, day: date, today: date, issued: int | None = None) -> dict:
    """The question itself: most nights, and again after an Undo."""
    head = _('How was today?') if day == today else _('How was %s?') % _weekday(day)
    return _notification(user, day, head, question_text(_amount_shown(user, day, today)), ('nothing', 'add'), issued)


def answered(user, day: date, today: date, issued: int | None = None) -> dict:
    """What replaces the reminder once "Spent nothing" was tapped on it."""
    tally = counts(month_days(user, day, today), today)
    body = _filled_text(tally, day, today) + '.'
    amount = _amount_shown(user, day, today)
    if amount:
        body += ' ' + _('You can spend %s tomorrow.') % amount
    return _notification(user, day, _('%s is filled') % _weekday(day), body, ('undo',), issued)

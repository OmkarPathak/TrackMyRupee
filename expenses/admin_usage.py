"""For the admin: what people use, and what those who stay did in their first week. Counts only, worked out from what is already stored.

Like admin_journey.py: nothing here runs on a page of the app, each table is read once whatever the number of people, and the answer is
kept for an hour. No name, amount or description is read.
"""
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db.models import Max
from django.db.models.functions import TruncDate
from django.utils import timezone

from .admin_journey import SETTLING, _entries

CACHE_KEY = 'admin_what_people_use_v1'
CACHE_FOR = 3600
MONTHS = 6                  # that can be picked, this one included
STAY = timedelta(days=30)
FIRST_WEEK = timedelta(days=7)
ENOUGH = 10                 # people on each side before anything is said about what makes them stay


def _features():
    """(label, rows, whose, when). What the app makes by itself is left out where it can be told apart."""
    from connector.models import AddedEntry

    from .models import (
        Account, BudgetLimitVersion, BudgetMonthOverride, CapitalEvent, GoalContribution, HoldingTransaction, HouseholdMember, Loan,
        LoanRepayment, RecurringTransaction, SavingsGoal,
    )
    return [(label, rows, 'user_id', 'created_at') for label, rows in _entries()] + [
        ('Set a budget limit', BudgetLimitVersion.objects.all(), 'user_id', 'created_at'),
        ('Set a budget limit', BudgetMonthOverride.objects.all(), 'user_id', 'created_at'),
        ('Added an account', Account.objects.all(), 'user_id', 'created_at'),
        ('Subscriptions and schedules', RecurringTransaction.objects.all(), 'user_id', 'created_at'),
        ('Investments', HoldingTransaction.objects.all(), 'holding__account__user_id', 'created_at'),
        ('Loans', Loan.objects.all(), 'user_id', 'created_at'),
        ('Loans', LoanRepayment.objects.all(), 'loan__user_id', 'created_at'),
        ('Goals', SavingsGoal.objects.all(), 'user_id', 'created_at'),
        ('Goals', GoalContribution.objects.all(), 'goal__user_id', 'created_at'),
        ('Big purchases', CapitalEvent.objects.all(), 'user_id', 'created_at'),
        ('Family', HouseholdMember.objects.all(), 'user_id', 'joined_at'),
        ('Claude or ChatGPT', AddedEntry.objects.all(), 'user_id', 'created_at'),
    ]


def _pct(part, whole):
    return round(part * 100 / whole) if whole else None


def _months(today):
    first, found = today.replace(day=1), []
    for _n in range(MONTHS):
        found.append(first)
        first = (first - timedelta(days=1)).replace(day=1)
    return found


def _work_out(now):
    today = timezone.localtime(now).date()
    joined, seen = {}, {}
    for pk, date_joined, last_login in User.objects.exclude(username='demo').values_list('pk', 'date_joined', 'last_login'):
        joined[pk], seen[pk] = date_joined, max(date_joined, last_login or date_joined)

    used = {}               # {feature: {person: {the days they used it}}}
    early = {}              # {feature: people who used it in their first week}
    for label, rows, whose, when in _features():
        people = used.setdefault(label, {})
        first_week = early.setdefault(label, set())
        for user_id, day, last in rows.order_by().annotate(on=TruncDate(when)).values_list(whose, 'on').annotate(last=Max(when)):
            if user_id not in joined or last - joined[user_id] <= SETTLING and label == 'Added an account':
                continue                                        # (the first account is made by the app)
            people.setdefault(user_id, set()).add(day)
            seen[user_id] = max(seen[user_id], last)
            if last - joined[user_id] < FIRST_WEEK or day < timezone.localtime(joined[user_id] + FIRST_WEEK).date():
                first_week.add(user_id)

    long_ago = {pk for pk, at in joined.items() if now - at >= STAY}
    stayed = {pk for pk in long_ago if seen[pk] - joined[pk] >= STAY}
    stopped = long_ago - stayed
    weeks = {label: {'stayed': _pct(len(some & stayed), len(stayed)), 'stopped': _pct(len(some & stopped), len(stopped))}
             for label, some in early.items()}

    def table(start, end):
        rows, everyone = [], set()
        for label, people in used.items():
            days = {pk: sum(start <= day < end for day in on) for pk, on in people.items()}
            some = {pk for pk, n in days.items() if n}
            everyone |= some
            rows.append({'label': label, 'people': len(some), 'again': _pct(sum(days[pk] > 1 for pk in some), len(some)), **weeks[label]})
        rows.sort(key=lambda row: -row['people'])
        most = max((row['people'] for row in rows), default=0)
        for row in rows:
            row['bar'] = _pct(row['people'], most) or 0
        return {'rows': rows, 'people': len(everyone)}

    periods = []
    for first in _months(today):
        after = (first + timedelta(days=32)).replace(day=1)
        periods.append({'key': f'{first:%Y-%m}', 'label': f'{first:%B %Y}', **table(first, after)})
    periods.append({'key': str(today.year), 'label': f'All of {today.year}', **table(date(today.year, 1, 1), date(today.year + 1, 1, 1))})

    best = None
    if len(stayed) >= ENOUGH and len(stopped) >= ENOUGH:
        label, week = max(weeks.items(), key=lambda item: item[1]['stayed'] - item[1]['stopped'])
        if week['stayed'] > week['stopped']:
            best = {'label': label, **week}
    return {'as_of': now, 'periods': periods, 'best': best, 'stayed': len(stayed), 'stopped': len(stopped), 'enough': ENOUGH}


def what_people_use(now=None, fresh=False) -> dict:
    """The page's numbers, kept for an hour. ``fresh`` works them out again."""
    if now is not None:
        return _work_out(now)
    found = None if fresh else cache.get(CACHE_KEY)
    if found is None:
        found = _work_out(timezone.now())
        cache.set(CACHE_KEY, found, CACHE_FOR)
    return found

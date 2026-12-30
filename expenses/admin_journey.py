"""For the admin: where people stop using the app. Counts only, worked out from what is already stored.

Nothing here runs on a page of the app, and nothing is recorded for it. Each table is read once, whatever the number of
people, and the answer is kept for an hour.
"""
from collections import Counter
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db.models import Max
from django.utils import timezone

QUIET = 14              # days without adding anything before someone counts as having stopped
CACHE_KEY = 'admin_where_people_stop_v2'
CACHE_FOR = 3600
SETTLING = timedelta(minutes=2)     # what the app itself creates for a new person (the first account) is made in this time

STAGES = (
    ('never_opened', 'Signed up, never signed in'),
    ('never_added', 'Signed in, never added an entry'),
    ('first_day', 'Added entries on the first day only'),
    ('first_week', 'Stopped within the first week'),
    ('first_month', 'Stopped between one week and 30 days'),
    ('later', 'Used it for more than 30 days, then stopped'),
    ('active', f'Still adding entries (one in the last {QUIET} days)'),
    ('too_new', f'Joined in the last {QUIET} days and has not added one yet'),
)
STOPPED = ('never_added', 'first_day', 'first_week', 'first_month', 'later')

SETUP_STEPS = {
    'onboarding_started': 'Opened the first setup',
    'onboarding_completed': 'Finished the first setup',
}


def _setup_label(event):
    if event in SETUP_STEPS:
        return SETUP_STEPS[event]
    name, _, step = event.rpartition('_')
    verb = {'onboarding_step_viewed': 'Looked at', 'onboarding_step_completed': 'Finished', 'onboarding_step_skipped': 'Skipped'}.get(name)
    return f'{verb} step {step} of the first setup' if verb and step.isdigit() else None


def _entries():
    """What a person adds themselves: (label, rows). What a schedule or a maturing deposit posted is left out: it goes on without them."""
    from .models import Expense, ImportBatch, Income, Transfer

    return (
        ('Added an expense', Expense.objects.filter(import_batch=None).exclude(description__endswith='(Recurring)')),
        ('Added income', Income.objects.filter(import_batch=None).exclude(description__endswith='(Recurring)')
                                       .exclude(client_dedup_key__startswith='maturity_')),
        ('Moved money', Transfer.objects.filter(import_batch=None, recurring_schedule=None)
                                        .exclude(description__endswith='(Recurring)')),
        ('Imported a file', ImportBatch.objects.filter(created_count__gt=0)),
    )


def _other_things():
    from .models import Account, CapitalEvent, GoalContribution, Loan, RecurringTransaction, SavingsGoal

    return (
        ('Added an account', Account.objects.all(), 'user_id'),
        ('Added a subscription or other schedule', RecurringTransaction.objects.all(), 'user_id'),
        ('Added a goal', SavingsGoal.objects.all(), 'user_id'),
        ('Put money towards a goal', GoalContribution.objects.all(), 'goal__user_id'),
        ('Added a loan', Loan.objects.all(), 'user_id'),
        ('Added a big purchase', CapitalEvent.objects.all(), 'user_id'),
    )


def _stage(joined, opened, last, now):
    if last is None:
        if now - joined < timedelta(days=QUIET):
            return 'too_new'
        return 'never_added' if opened else 'never_opened'
    if now - last < timedelta(days=QUIET):
        return 'active'
    used = last - joined
    if used < timedelta(days=1):
        return 'first_day'
    if used < timedelta(days=7):
        return 'first_week'
    return 'first_month' if used <= timedelta(days=30) else 'later'


def _share(part, whole):
    return {'n': part, 'of': whole, 'pct': round(part * 100 / whole) if whole else None}


def _row(people, now):
    """One line of the table of sign-ups. Someone who joined too recently to answer a question is left out of that question."""
    week = [p for p in people if now - p['joined'] >= timedelta(days=7)]
    month = [p for p in people if now - p['joined'] >= timedelta(days=30)]
    return {
        'joined': len(people),
        'added': _share(sum(p['last'] is not None for p in people), len(people)),
        'back': _share(sum(p['seen'] - p['joined'] >= timedelta(days=7) for p in week), len(week)),
        'month': _share(sum(p['last'] is not None and p['last'] - p['joined'] >= timedelta(days=30) for p in month), len(month)),
    }


def _work_out(now):
    from .models import OnboardingEvent

    last, latest = {}, {}        # by user: when they last added an entry; (when, what) of the last thing they did

    def note(user_id, when, what):
        if user_id not in latest or when >= latest[user_id][0]:
            latest[user_id] = (when, what)

    joined = {}
    people = []
    for pk, date_joined, last_login in User.objects.exclude(username='demo').values_list('pk', 'date_joined', 'last_login'):
        joined[pk] = date_joined
        people.append({'pk': pk, 'joined': date_joined, 'opened': last_login})

    for event in (OnboardingEvent.objects.filter(event__startswith='onboarding_').order_by()
                  .values_list('user_id', 'event').annotate(at=Max('created_at'))):
        label = _setup_label(event[1])
        if label:
            note(event[0], event[2], label)
    for what, rows, owner in _other_things():
        for user_id, at in rows.order_by().values_list(owner).annotate(at=Max('created_at')):
            if user_id in joined and at - joined[user_id] > SETTLING:
                note(user_id, at, what)
    for what, rows in _entries():
        for user_id, end in rows.order_by().values_list('user_id').annotate(end=Max('created_at')):
            last[user_id] = max(last.get(user_id, end), end)
            note(user_id, end, what)

    by_year = {}
    for p in people:
        p['last'] = last.get(p['pk'])
        p['seen'] = max(t for t in (p['joined'], p['opened'], p['last']) if t)
        p['stage'] = _stage(p['joined'], p['opened'], p['last'], now)
        p['did'] = latest.get(p['pk'], (None, 'Nothing after signing up'))[1]
        day = timezone.localtime(p['joined']).date()
        by_year.setdefault(day.year, {}).setdefault(day.month, []).append(p)

    this_year = timezone.localtime(now).year
    years = range(min([*by_year, this_year]), this_year + 1)
    return {
        'as_of': now, 'quiet': QUIET, 'years': sorted(years, reverse=True),
        'all': _summary(people, now),
        'by_year': {year: {**_summary([p for month in by_year.get(year, {}).values() for p in month], now),
                           'months': [{'start': date(year, m, 1), **_row(by_year.get(year, {}).get(m, []), now)} for m in range(1, 13)]}
                    for year in years},
    }


def _summary(people, now):
    """The tables of the page for these people (those who signed up in one year, or everyone)."""
    total = len(people)
    stages = Counter(p['stage'] for p in people)
    stopped = {key: stages[key] for key in (*STOPPED, 'never_opened') if stages[key]}
    biggest = max(stopped, key=stopped.get) if stopped else None
    return {
        'total': total, 'everyone': _row(people, now),
        'stages': [{'key': key, 'label': label, **_share(stages[key], total), 'biggest': key == biggest} for key, label in STAGES],
        'before_adding': Counter(p['did'] for p in people if p['stage'] == 'never_added').most_common(),
        'after_adding': Counter(p['did'] for p in people if p['stage'] in STOPPED and p['stage'] != 'never_added').most_common(),
    }


def where_people_stop(now=None, fresh=False) -> dict:
    """The page's numbers for every year, kept for an hour. ``fresh`` works them out again."""
    if now is not None:
        return _work_out(now)
    found = None if fresh else cache.get(CACHE_KEY)
    if found is None:
        found = _work_out(timezone.now())
        cache.set(CACHE_KEY, found, CACHE_FOR)
    return found

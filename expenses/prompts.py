"""Which prompts a person sees on this visit, and what they have already answered.

The cookie question and an announcement each take a visit to themselves. Otherwise the dashboard stacks whichever of these
are due, one card in front of the next (templates/components/nudge_stack.html): the daily reminder, the Simple dashboard,
installing the app, the year in review. The answers live on the account (`UserProfile.prompt_state`, a small JSON dict
that travels with the profile row the request already loads), so a new phone or browser does not ask again.

    {'cookie': {'choice': 'accepted', 'at': '2026-11-12T09:00:00+00:00', 'version': 'v1.0'},
     'reminder': {'n': 2, 'until': '...'} | {'accepted': True},
     'announcement:12': {'dismissed': '...'},
     'yir:2026': {'dismissed': '...'},
     'simple_nudge': {'n': 1, 'until': '...'} | {'dismissed': '...'},       # 'dismissed': never again
     'install': {'n': 1, 'until': '...'} | {'installed': True},
     'reminder_amounts': {'choice': 'on', 'at': '...'}}
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

KEY_PATTERN = re.compile(r'^(cookie|reminder|announcement:\d+|yir:\d{4}|simple_nudge|reminder_amounts|install)$')
REMINDER_WAIT_DAYS = (3, 7, 14, 30)        # after the 4th "Not now" the card stays away (the other cards too)
COOKIE_CHOICES = ('accepted', 'declined')
CONSENT_VERSION = 'v1.0'                   # the privacy policy version the choice was made under
QUIET_AFTER_JOINING = timedelta(days=1)    # nothing is announced to someone in their first day
YIR_FIRST = (12, 15)                       # the year in review shows from 15 December ...
YIR_LAST = (1, 31)                         # ... to 31 January
INSTALL_AFTER_DAYS = 3                     # the install card comes after this many filled days
PHONE_AGENT = re.compile(r'iPhone|iPad|iPod|Android')
IOS_AGENT = re.compile(r'iPhone|iPad|iPod')


def state_of(profile) -> dict:
    state = getattr(profile, 'prompt_state', None)
    return state if isinstance(state, dict) else {}


def dismiss_simple_nudge(profile) -> bool:
    """Never offer the Simple dashboard again to someone who has chosen the Detailed one themselves (in the first-time setup
    or in Settings): they have seen the choice and made it. Sets the state on the profile object, for the caller to save
    with the rest; False when it was already so."""
    state = state_of(profile)
    if 'dismissed' in (state.get('simple_nudge') or {}):
        return False
    profile.prompt_state = {**state, 'simple_nudge': {'dismissed': timezone.now().isoformat()}}
    return True


def cookie_choice(profile) -> str:
    choice = (state_of(profile).get('cookie') or {}).get('choice')
    return choice if choice in COOKIE_CHOICES else ''


def _when(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else timezone.make_aware(parsed)


def _backed_off(record: dict | None, now: datetime) -> dict:
    """The record after one more "Not now": away for longer each time."""
    n = int((record or {}).get('n', 0)) + 1
    days = REMINDER_WAIT_DAYS[min(n, len(REMINDER_WAIT_DAYS)) - 1]
    return {'n': n, 'until': (now + timedelta(days=days)).isoformat()}


def _wait_is_over(record: dict, now: datetime | None) -> bool:
    if int(record.get('n', 0)) >= len(REMINDER_WAIT_DAYS):
        return False
    until = _when(record.get('until'))
    return until is None or (now or timezone.now()) >= until


def apply(state: dict, key: str, action: str, value: str | None = None, now: datetime | None = None) -> dict | None:
    """The new state after `action` on `key`, or None when the pair is not allowed. Pure: nothing is saved."""
    now = now or timezone.now()
    if not KEY_PATTERN.match(key or ''):
        return None
    new = dict(state)
    if key == 'cookie':
        if action != 'choice' or value not in COOKIE_CHOICES:
            return None
        new['cookie'] = {'choice': value, 'at': now.isoformat(), 'version': CONSENT_VERSION}
    elif key == 'reminder':
        if action == 'accept':
            new['reminder'] = {'accepted': True, 'at': now.isoformat()}
        elif action == 'dismiss':
            new['reminder'] = _backed_off(state.get('reminder'), now)
        else:
            return None
    elif key == 'install':
        if action == 'accept':               # it has been opened as an installed app
            new[key] = {'installed': True, 'at': now.isoformat()}
        elif action == 'dismiss':
            new[key] = _backed_off(state.get(key), now)
        else:
            return None
    elif key == 'simple_nudge':
        if action != 'dismiss':
            return None
        if 'dismissed' not in (state.get(key) or {}):
            new[key] = _backed_off(state.get(key), now)
    elif key == 'reminder_amounts':          # (the setting itself is saved by PromptStateView)
        if action != 'choice' or value not in ('on', 'off'):
            return None
        new[key] = {'choice': value, 'at': now.isoformat()}
    else:                                    # an announcement or a year in review
        if action != 'dismiss':
            return None
        new[key] = {'dismissed': now.isoformat()}
    return new


def save(user_id, state: dict) -> None:
    """Write the state without touching anything else (no signals, no cache invalidation: this is only what a
    person has dismissed)."""
    from .models import UserProfile
    UserProfile.objects.filter(user_id=user_id).update(prompt_state=state)


def reminder_due(state: dict, now: datetime | None = None) -> bool:
    record = state.get('reminder') or {}
    return not record.get('accepted') and _wait_is_over(record, now)


def simple_nudge_due(state: dict, now: datetime | None = None) -> bool:
    record = state.get('simple_nudge') or {}
    return 'dismissed' not in record and _wait_is_over(record, now)


def install_due(state: dict, now: datetime | None = None) -> bool:
    record = state.get('install') or {}
    return not record.get('installed') and _wait_is_over(record, now)


def filled_enough(user) -> bool:
    """Whether they have filled INSTALL_AFTER_DAYS days, lately."""
    from .calendar_data import logged_days
    from .models import NothingSpentDay

    today = timezone.localdate()
    since = today - timedelta(days=90)
    days = logged_days(user, since, today)
    if len(days) < INSTALL_AFTER_DAYS:
        days |= set(NothingSpentDay.objects.filter(user=user, date__range=(since, today)).values_list('date', flat=True))
    return len(days) >= INSTALL_AFTER_DAYS


def drawer_question(user, *, amount: str) -> str:
    """What the daily check-in may ask about the 9 pm reminder once a day is filled: 'ask' (turn it on?), 'amounts' (show
    figures in it? asked once, and only when there is a figure to show as an example) or ''. The browser has the last word: it
    knows whether notifications are on, blocked or not possible there (static/js/day_drawer.js)."""
    profile = user.profile
    if user.username == 'demo' or not profile.daily_reminder:         # switched off in Settings: that is an answer
        return ''
    state = state_of(profile)
    if reminder_due(state):
        return 'ask'
    if amount and (state.get('reminder') or {}).get('accepted') and not profile.reminder_amounts and 'reminder_amounts' not in state:
        return 'amounts'
    return ''


def announcement_visible(user, announcement, state: dict, now: datetime | None = None) -> bool:
    """News is for people who were around for it: not in the first day, nothing from before they joined, and
    nothing they have already closed."""
    if announcement is None:
        return False
    now = now or timezone.now()
    if f'announcement:{announcement.id}' in state:
        return False
    joined = getattr(user, 'date_joined', None)
    if joined is None:
        return True
    if now - joined < QUIET_AFTER_JOINING:
        return False
    return announcement.created_at > joined


def yir_year(today: date) -> int | None:
    """The year to look back on: shown from 15 December (that year) to 31 January (the year before)."""
    if (today.month, today.day) >= YIR_FIRST:
        return today.year
    if (today.month, today.day) <= YIR_LAST:
        return today.year - 1
    return None


def inline_flags(request, *, has_any_data: bool, yir_candidate_year: int | None, tour_pending: bool) -> dict:
    """Which cards go in the dashboard's stack. None on a visit that the cookie question, an announcement or the first tour
    has taken. The page's scripts have the last word on two: the reminder card (notifications already on, or not possible
    here) and the install card (already in the installed app, or no way to install)."""
    from .context_processors import global_badge_data_cache_key, pending_announcement

    user = request.user
    flags = {'show_reminder_card': False, 'show_simple_nudge': False, 'show_install_card': False, 'show_year_in_review': False}
    if user.username == 'demo':
        return flags
    profile = user.profile
    state = state_of(profile)
    if not cookie_choice(profile):
        return flags                                   # the cookie question comes first; this visit stays quiet
    if tour_pending or pending_announcement(request) is not None:
        return flags
    subscribed = bool((cache.get(global_badge_data_cache_key(user.pk)) or {}).get('is_webpush_subscribed'))
    # In an iPhone browser the reminder card can only say "install first": not to someone who has just said "Not now" to that
    put_off_install = not install_due(state) and not (state.get('install') or {}).get('installed')
    # (and never to someone who has switched the daily reminder off in Settings)
    flags['show_reminder_card'] = bool(has_any_data and profile.daily_reminder and reminder_due(state) and not subscribed
                                       and not (put_off_install and IOS_AGENT.search(request.META.get('HTTP_USER_AGENT', ''))))
    flags['show_simple_nudge'] = bool(getattr(settings, 'SIMPLE_DASHBOARD_NUDGE_ENABLED', True)
                                      and profile.dashboard_view == profile.DETAILED_DASHBOARD and simple_nudge_due(state))
    flags['show_install_card'] = bool(install_due(state) and PHONE_AGENT.search(request.META.get('HTTP_USER_AGENT', ''))
                                      and filled_enough(user))
    flags['show_year_in_review'] = bool(yir_candidate_year) and f'yir:{yir_candidate_year}' not in state
    return flags

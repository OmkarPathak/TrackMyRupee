"""The daily check-in: the drawer that asks "How was today?" and adds an expense, and the answers it takes.

Events, for whether the check-in works (only with analytics consent, never with amounts, descriptions or dates):
``day_reminder_opened`` (the reminder was tapped), ``day_drawer_opened`` and ``day_filled`` (with "expense", sent by
static/js/day_drawer.js through the composer's event endpoint), ``day_fill_undone`` (Undo on the notification).
How many reminders went out is in the log of ``send_daily_reminders``: a command has no visitor's consent to send under."""
import json
from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.http.request import RawPostDataException
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone, translation
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .. import day_log, prompts
from ..insights import engine, is_engine_on
from ..models import NothingSpentDay
from ..posthog_utils import ph_capture

IMPORT_LIMIT = 366


def _day(raw) -> date | None:
    try:
        return date.fromisoformat(str(raw or ''))
    except ValueError:
        return None


def _body(request) -> dict:
    try:
        data = json.loads(request.body or b'{}')
    except (ValueError, UnicodeDecodeError, RawPostDataException):
        # RawPostDataException: a form-encoded body was already read, so it is not the JSON we expect anyway
        return {}
    return data if isinstance(data, dict) else {}


def _with_extras(user, info: dict, full: bool) -> dict:
    """What only "Today is filled" shows: today's note, and what may be asked about the reminder."""
    if not full:
        return info
    filled = any(d['now'] and d['state'] in day_log.FILLED for d in info['week'])
    note = engine.daily_note(user) if filled and is_engine_on(user) else None
    return {**info, 'note': note, 'reminder': prompts.drawer_question(user, amount=info['tomorrow']),
            'reminder_amounts': user.profile.reminder_amounts}


@login_required
@require_GET
def day_check(request):
    """Where the reminder leads: Home, with the check-in open on it (static/js/day_drawer.js reads `checkin`)."""
    day = _day(request.GET.get('day')) or timezone.localdate()
    ph_capture(request.user, 'day_reminder_opened', {'add': bool(request.GET.get('add'))})
    return redirect(f"{reverse('home')}?checkin={day.isoformat()}{'&add=1' if request.GET.get('add') else ''}")


@login_required
@require_GET
@never_cache
def day_check_drawer(request):
    """The drawer's contents, fetched the first time it is opened so that no page carries the form."""
    return render(request, 'components/day_drawer.html')


@login_required
@require_GET
@never_cache
def day_check_status(request):
    """The week, how much of the month is filled, and which day to ask about. `full` adds what can be spent tomorrow."""
    full = 'full' in request.GET
    info = day_log.status(request.user, timezone.localdate(), _day(request.GET.get('day')), hour=timezone.localtime().hour, tomorrow=full)
    return JsonResponse(_with_extras(request.user, info, full))


@login_required
@require_POST
def day_check_mark(request):
    """Say, or take back, that nothing was spent on a day. `import` takes the days an earlier version kept in the browser.
    The shared demo account gets the answer it would have had, and nothing is saved."""
    data, today, user = _body(request), timezone.localdate(), request.user
    is_demo = user.username == 'demo'
    if isinstance(data.get('import'), list):
        days = {d for d in map(_day, data['import'][:IMPORT_LIMIT]) if d and d <= today}
        if not is_demo:
            NothingSpentDay.objects.bulk_create([NothingSpentDay(user=user, date=d) for d in days], ignore_conflicts=True)
        return JsonResponse({'success': True})
    day = _day(data.get('day'))
    if day is None or day > today:
        return JsonResponse({'success': False}, status=400)
    on = bool(data.get('on', True))
    if not is_demo:
        day_log.mark(user, day, on)
        if on:
            ph_capture(user, 'day_filled', {'how': 'nothing', 'via': 'app', 'today': day == today})
    full = bool(data.get('full'))
    info = day_log.status(user, today, day, hour=timezone.localtime().hour, extra=[day] if is_demo and on else (), tomorrow=full)
    return JsonResponse({'success': True, **_with_extras(user, info, full)})


@csrf_exempt
@require_POST
def day_check_answer(request):
    """An answer tapped on the reminder itself. The signed token says who and which day, so no session is needed (or used)."""
    data = _body(request)
    found = day_log.read_answer_token(str(data.get('token') or ''))
    user = get_user_model().objects.select_related('profile').filter(pk=found[0], is_active=True).first() if found else None
    if user is None or user.username == 'demo':
        return JsonResponse({'success': False}, status=403)
    day, today, on = found[1], timezone.localdate(), bool(data.get('on', True))
    day_log.mark(user, day, on)
    # the service worker's request carries the person's cookies, so their analytics choice applies here too
    if on:
        ph_capture(user, 'day_filled', {'how': 'nothing', 'via': 'notification', 'today': day == today})
    else:
        ph_capture(user, 'day_fill_undone', {'via': 'notification'})
    with translation.override(user.profile.language or 'en'):
        return JsonResponse({'success': True, 'notification': (day_log.answered if on else day_log.asked)(user, day, today, found[2])})

"""HTTP for insights: the panel fragment, the person's actions on a card, their Settings, and the cron triggers."""
from __future__ import annotations

import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core import signing
from django.core.cache import cache
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from ..day_log import is_filled
from ..models import InsightState
from ..views.notifications import _cron_authorized, _dispatch_cron_command
from . import engine, is_engine_on, prefs, registry, version
from .types import Module, Surface

# A page's strip leaves out what the page already says on its own, because one insight is never shown twice in a view:
# the Budget page lists limits passed or nearing and has its "Smart move" banner; the Subscriptions page lists what is due;
# the Accounts page has its own "bill due soon" card (a maturing deposit stays in the strip).
STRIP_SKIPS = {
    Module.BUDGETS: frozenset({'budgets.limit_passed', 'budgets.limit_nearing', 'budgets.room_to_share'}),
    Module.RECURRING: frozenset({'recurring.bills_soon'}),
    Module.ACCOUNTS: frozenset({'accounts.card_billing_soon'}),
}
PANEL_SURFACES = {s.value: s for s in (Surface.DASHBOARD, Surface.MODULE, Surface.ANALYTICS)}


def _int(raw) -> int | None:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _modules(raw: str | None):
    if not raw:
        return None
    wanted = {m for m in raw.split(',') if m in Module._value2member_map_}
    return {Module(m) for m in wanted}          # unknown names narrow to nothing, never to everything


logger = logging.getLogger(__name__)


@login_required
@require_GET
def panel(request):
    """The insight cards, as a fragment the page loads after it has painted. When the person's data has changed
    since the last run, the quick rules are re-run here first (once, and not more than every ten minutes)."""
    if not is_engine_on(request.user):
        return HttpResponse('')
    surface = PANEL_SURFACES.get(request.GET.get('surface', 'dashboard'))
    if surface is None:
        return HttpResponseBadRequest('unknown surface')
    profile = request.user.profile
    strip = request.GET.get('strip') == '1'
    if request.GET.get('note') == '1' and is_filled(request.user, timezone.localdate()):
        # The Simple dashboard: once today is filled, the note the check-in gave takes the place of the insight until midnight
        note = engine.daily_note(request.user, profile=profile)
        if note or engine.note_closed(request.user):
            if engine.needs_refresh(profile) and settings.INSIGHTS_REFRESH_IN_BACKGROUND:
                engine.refresh_in_background(request.user.pk)
            return HttpResponse(render_to_string('expenses/partials/_daily_note.html', {'note': note}, request=request) if note else '')
        # nothing new to say today: the insight stays
    cache_key = None
    if strip:
        cache_key = _strip_key(request.user, surface, request.GET.get('modules', ''), request.GET.get('limit', ''))
        cached = cache.get(cache_key) if cache_key else None
        if cached is not None:
            return HttpResponse(cached)
    refreshing = False
    if engine.needs_refresh(profile):
        # Someone who already has stored insights gets them at once and the refresh runs after the response. A first
        # visit has nothing stored yet: it gets a placeholder that asks again in a moment.
        if settings.INSIGHTS_REFRESH_IN_BACKGROUND and engine.refresh_in_background(request.user.pk):
            refreshing = profile.insights_generated_at is None      # nothing stored yet: show a placeholder, ask again soon
        else:
            try:
                engine.refresh(request.user, costs=('light',), profile=profile)
            except Exception as exc:       # noqa: BLE001 - show what is stored rather than a broken panel
                logger.warning('insight refresh failed type=%s', type(exc).__name__)
    modules = _modules(request.GET.get('modules'))
    asked = _int(request.GET.get('limit'))          # a page may ask for fewer than the surface's usual number (the Simple dashboard asks for one)
    limit = None if asked is None else max(1, min(asked, 5))
    if strip:         # a page's strip says nothing at all when there is nothing to say
        if refreshing:
            return HttpResponse(f'<div hx-get="{escape(request.get_full_path())}" hx-trigger="load delay:2500ms" hx-swap="outerHTML"></div>')
        return HttpResponse(_strip(request, profile, surface, modules, limit, cache_key))
    return HttpResponse(render_to_string('expenses/partials/_insight_cards.html', {
        'items': engine.generate(request.user, surface, modules=modules, profile=profile, limit=limit),
        'learning': engine.is_learning(profile),
        'switched_off': not prefs.get(profile)['enabled'],
        'refresh_url': request.get_full_path() if refreshing else '',
    }, request=request))


def _acted_on(request, state_uuid, action) -> HttpResponse:
    if not InsightState.objects.filter(user=request.user, uuid=state_uuid).exists():
        raise Http404
    action(request.user, state_uuid)
    return HttpResponse('')


def _strip_key(user, surface: Surface, modules: str, limit: str = '') -> str | None:
    """A page's strip is asked for again every time its list is swapped (filter, search, next page): reuse the last one for
    a minute; anything that changes what it says (a run, a dismissal, a setting) retires it."""
    if not settings.INSIGHTS_STRIP_CACHE_SECONDS:
        return None
    return f'insights_strip_{user.pk}_{version(user.pk)}_{get_language()}_{surface.value}_{modules}_{limit}'


def _strip(request, profile, surface: Surface, modules, limit, cache_key) -> str:
    skip = set().union(*(STRIP_SKIPS.get(m, ()) for m in modules or ()))
    items = engine.generate(request.user, surface, modules=modules, profile=profile, skip_rules=skip, limit=limit)
    html = render_to_string('expenses/partials/_insight_strip.html', {'items': items}, request=request) if items else ''
    if cache_key:
        cache.set(cache_key, html, settings.INSIGHTS_STRIP_CACHE_SECONDS)
    return html


def strip_for_page(request, modules: str) -> str | None:
    """A page's own strip, ready to go in the page itself, so nothing below it moves when it arrives. None when it has to
    be asked for after the page has painted: nothing is stored yet, or the rules would have to run first."""
    profile = request.user.profile
    if profile.insights_generated_at is None:
        return None
    stale = engine.needs_refresh(profile)
    if stale and not settings.INSIGHTS_REFRESH_IN_BACKGROUND:
        return None
    try:
        cache_key = _strip_key(request.user, Surface.MODULE, modules)
        html = cache.get(cache_key) if cache_key else None
        if html is None:
            html = _strip(request, profile, Surface.MODULE, _modules(modules), None, cache_key)
    except Exception as exc:       # noqa: BLE001 - the page matters more than its strip
        logger.warning('insight strip failed type=%s', type(exc).__name__)
        return None
    if stale:
        engine.refresh_in_background(request.user.pk)       # the next visit shows the fresh ones, as with the panel
    return html


@login_required
@require_POST
def dismiss(request, state_uuid):
    return _acted_on(request, state_uuid, engine.dismiss)


@login_required
@require_POST
def snooze(request, state_uuid):
    return _acted_on(request, state_uuid, engine.snooze)


@login_required
@require_POST
def helpful(request, state_uuid, verdict):
    row = InsightState.objects.filter(user=request.user, uuid=state_uuid).only('rule_id').first()
    if row is None or verdict not in ('yes', 'no'):
        raise Http404
    engine.feedback(request.user, row.rule_id, verdict == 'yes', profile=request.user.profile)
    return HttpResponse(render_to_string('expenses/partials/_insight_thanks.html', {'helpful': verdict == 'yes'}, request=request))


@login_required
@require_GET
def go(request, state_uuid):
    """The card's next step. Following it counts as resolved. The target comes from the stored insight, never from
    the query string, so this cannot be used to redirect anywhere else."""
    row = InsightState.objects.filter(user=request.user, uuid=state_uuid).first()
    if row is None:
        raise Http404
    engine.acted(request.user, state_uuid)
    action = (row.payload or {}).get('action')
    target = action[1] if action and action[1] and action[1].startswith('/') and not action[1].startswith('//') and '\\' not in action[1] else None
    return redirect(target or reverse('home'))


@login_required
@require_http_methods(['POST'])
def settings_save(request):
    profile = request.user.profile
    prefs.save(
        profile,
        enabled='enabled' in request.POST,
        modules_off=[m.value for m in registry.modules_with_rules() if m.value not in request.POST.getlist('modules')],
        notify=request.POST.get('notify', 'normal'),
        push='push' in request.POST,
        emergency_months=_int(request.POST.get('emergency_months')),
        digest=request.POST.get('digest'),
    )
    messages.success(request, _('Your Insights settings are saved.'))
    return redirect(reverse('profile-settings') + '#insights')


# ---- the email digest's unsubscribe link: signed, works without signing in, one click ----

DIGEST_SALT = 'insights.digest.unsubscribe'


def digest_token(user) -> str:
    return signing.dumps({'u': user.pk}, salt=DIGEST_SALT)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def digest_unsubscribe(request, token):
    """GET shows a button (a mail scanner opening the link changes nothing); POST switches the digest off. Mail apps
    that support one-click unsubscribe post here directly (List-Unsubscribe-Post)."""
    try:
        user_id = signing.loads(token, salt=DIGEST_SALT)['u']
    except (signing.BadSignature, KeyError, TypeError):
        return HttpResponseBadRequest(_('This unsubscribe link is not valid.'))
    user = User.objects.filter(pk=user_id).select_related('profile').first()
    if user is None:
        return HttpResponseBadRequest(_('This unsubscribe link is not valid.'))
    done = request.method == 'POST'
    if done:
        prefs.set_digest(user.profile, 'off')
    return HttpResponse(render_to_string('expenses/insight_digest_unsubscribe.html', {'done': done}, request=request))


# ---- cron (same pattern as the other jobs: a secret, a background thread, a lock) ----

@csrf_exempt
@require_POST
def trigger_generate(request):
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    return _dispatch_cron_command('generate_insights', lock_timeout=1800)


@csrf_exempt
@require_POST
def trigger_digest(request):
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    return _dispatch_cron_command('send_insight_digest', lock_timeout=1800)


@csrf_exempt
@require_POST
def trigger_deliver(request):
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    return _dispatch_cron_command('deliver_insights', lock_timeout=900)

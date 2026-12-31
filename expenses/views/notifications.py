import hmac
import json
import logging
import math
import threading
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.cache import cache
from django.core.management import call_command
from django.db.models import F
from django.http import JsonResponse
from django.http.request import RawPostDataException
from django.shortcuts import redirect, render, resolve_url
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST
from django.views.generic import ListView

from expenses.views.utils import get_safe_redirect_url

from .. import alerts
from ..models import Notification
from .mixins import HtmxPartialTemplateMixin

logger = logging.getLogger(__name__)


def _dispatch_cron_command(command_name, lock_timeout=600, **kwargs):
    """
    Runs a management command in a background thread, guarded by a cache lock so
    overlapping triggers (e.g. a retried external cron call) skip instead of running concurrently.
    Returns a JsonResponse.
    """
    lock_key = f'cron_lock_{command_name}'
    if not cache.add(lock_key, 1, timeout=lock_timeout):
        return JsonResponse({'success': False, 'message': 'Already running'}, status=409)

    def _run():
        try:
            call_command(command_name, **kwargs)
        except Exception:
            logger.exception(f"Background run of {command_name} failed")
        finally:
            cache.delete(lock_key)

    threading.Thread(target=_run, daemon=True).start()
    return JsonResponse({'success': True, 'message': f'{command_name} started'})


def _cron_authorized(request):
    # Prefer header to avoid leaking secrets through URL logs.
    auth_header = request.headers.get('Authorization', '')
    bearer = auth_header[7:].strip() if auth_header.lower().startswith('bearer ') else ''
    provided_secret = (
        request.headers.get('X-Cron-Secret')
        or bearer
        or request.POST.get('secret')
    )
    # The query string ends up in access logs and proxies, so it is opt-in only.
    if not provided_secret and settings.CRON_ALLOW_QUERY_SECRET:
        provided_secret = request.GET.get('secret')

    expected_secret = (settings.CRON_SECRET or '').strip()
    provided_secret = (provided_secret or '').strip()
    if not expected_secret:
        return False

    return hmac.compare_digest(provided_secret, expected_secret)


def _get_int_param(request, key, default):
    raw = request.POST.get(key)
    if raw in (None, ''):
        raw = request.GET.get(key)
    if raw in (None, ''):
        return default
    try:
        return max(1, min(int(raw), 100000))
    except (TypeError, ValueError):
        return default


def _get_threshold_param(request, default):
    raw = request.POST.get('threshold')
    if raw in (None, ''):
        raw = request.GET.get('threshold')
    if raw in (None, ''):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value) or value < 0:
        return default
    return str(value)


SHEET_MAX, UP_NOW_MAX = 9, 30


def alert_sections(user, limit):
    """The alerts that are up now, ready to show: what needs the person first, then what is good to know;
    in each, the soonest day first."""
    found = list(alerts.current(user).order_by(
        '-needs_you', F('expires_on').asc(nulls_last=True), 'id')[:limit])
    for note in found:
        meta = note.metadata if isinstance(note.metadata, dict) else {}
        note.icon = alerts.KINDS[note.kind][1] if note.kind in alerts.KINDS else TYPE_ICONS.get(note.notification_type, 'bi-bell')
        note.icon = meta.get('icon') or note.icon
        note.button = (meta.get('button') or alerts.button_label(meta.get('do', ''))) if note.link else ''     # (an announcement brings its own)
        note.later = meta.get('later', '')
        note.later_text = alerts.later_label(note.kind, note.later)
    return {'alerts_need': [n for n in found if n.needs_you], 'alerts_know': [n for n in found if not n.needs_you]}


TYPE_ICONS = {'RECURRING': 'bi-arrow-repeat', 'ANALYTICS': 'bi-lightning-charge', 'MILESTONE': 'bi-trophy'}


@login_required
def notification_sheet(request):
    """The inside of the bell's drawer on Home, fetched when the bell is tapped."""
    return render(request, 'expenses/partials/_notifications_sheet_body.html', alert_sections(request.user, SHEET_MAX))


@login_required
@require_POST
def notification_answer(request, pk):
    """"Remind me tomorrow", "They're both right" and Undo."""
    try:
        notification = get_notification_by_uuid_or_pk(pk, request.user)
    except Notification.DoesNotExist:
        return JsonResponse({'success': False}, status=404)
    if not alerts.answer(notification, request.POST.get('do', '')):
        return JsonResponse({'success': False}, status=400)
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True, 'count': alerts.current(request.user).count()})
    return redirect('notification-list')


@csrf_exempt
@require_POST
def alert_answer(request):
    """A button tapped on the phone's own notification. The signed token says which alert, so no session is needed (or used)."""
    try:
        data = json.loads(request.body or b'{}')
    except (ValueError, RawPostDataException):
        data = {}
    data = data if isinstance(data, dict) else {}
    notification = alerts.read_answer_token(str(data.get('token') or ''))
    if notification is None or notification.user.username == 'demo':
        return JsonResponse({'success': False}, status=403)
    do = data.get('do')
    link = resolve_url('notification-redirect', pk=notification.uuid)
    with translation.override(notification.user.profile.language or 'en'):
        if do == 'record' and alerts.record_emi(notification):
            head, body = _('EMI recorded'), _('Tap to see the loan.')
            link = resolve_url('loan-detail', pk=notification.metadata['loan'])
        elif do == 'tomorrow' and alerts.answer(notification, do):
            head, body = _('We’ll remind you tomorrow'), notification.title if alerts.prefs(notification.user.profile)['amounts'] else ''
        else:
            return JsonResponse({'success': False}, status=400)
    return JsonResponse({'success': True, 'notification': {'head': head, 'body': body, 'url': link, 'tag': f'alert-{notification.pk}'}})


class NotificationListView(HtmxPartialTemplateMixin, LoginRequiredMixin, ListView):
    model = Notification
    template_name = 'expenses/notification_list.html'
    htmx_template_name = 'expenses/partials/_notification_list.html'
    context_object_name = 'notifications'
    paginate_by = 20

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user).order_by('-created_at')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['unread_count'] = alerts.current(self.request.user).count()
        # a phone's list is under day headings, by the person's own calendar day
        for notification in context['notifications']:
            notification.local_day = timezone.localtime(notification.created_at).date()
        context['today'] = timezone.localdate()
        context['yesterday'] = context['today'] - timedelta(days=1)
        # a phone shows what is up now in its own two parts, on the first page only; the days below leave those out
        up_now = alert_sections(self.request.user, UP_NOW_MAX)
        context['up_now'] = {note.pk for part in up_now.values() for note in part}
        if context['page_obj'] is None or context['page_obj'].number == 1:
            context.update(up_now)
        context['earlier'] = [n for n in context['notifications'] if n.pk not in context['up_now']]
        return context

@login_required
def mark_notifications_read(request):
    if request.method == 'POST':
        alerts.current(request.user).update(is_read=True)          # (one put off until tomorrow still comes back)
        # queryset.update() bypasses post_save, so drop the navbar badge cache explicitly
        from django.core.cache import cache
        from ..context_processors import global_badge_data_cache_key
        cache.delete(global_badge_data_cache_key(request.user.id))
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':   # the Simple dashboard's bell sheet stays open
            return JsonResponse({'success': True})
        messages.success(request, _("All notifications marked as read."))
        return redirect('notification-list')
    return redirect('notification-list')

def get_notification_by_uuid_or_pk(pk, user):
    import uuid
    is_uuid = False
    if isinstance(pk, uuid.UUID):
        is_uuid = True
    elif isinstance(pk, str):
        try:
            uuid.UUID(pk)
            is_uuid = True
        except ValueError:
            pass
    if is_uuid:
        return Notification.objects.get(uuid=pk, user=user)
    return Notification.objects.get(pk=pk, user=user)

@login_required
@require_POST
def mark_single_notification_read(request, pk):
    try:
        notification = get_notification_by_uuid_or_pk(pk, request.user)
        notification.is_read = True
        notification.save()
        return JsonResponse({'success': True})
    except Notification.DoesNotExist:
        return JsonResponse({'success': False, 'error': 'Notification not found'}, status=404)

@login_required
def notification_redirect(request, pk):
    """
    Mark notification as read and redirect to its link.
    """
    try:
        notification = get_notification_by_uuid_or_pk(pk, request.user)
        notification.is_read = True
        notification.save()
        
        target_link = notification.link or 'notification-list'

        
        try:
            resolved_url = resolve_url(target_link)
        except Exception:
            resolved_url = target_link
            
        safe_link = get_safe_redirect_url(request, resolved_url, resolve_url('notification-list'))
        return redirect(safe_link)
    except Notification.DoesNotExist:
        messages.error(request, _("Notification not found."))
        return redirect('notification-list')

@csrf_exempt
@require_POST
def trigger_notifications(request):
    """
    HTTP endpoint to trigger notifications via external cron service.
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    return _dispatch_cron_command('send_notifications', lock_timeout=600)


@csrf_exempt
@require_POST
def trigger_lifecycle_emails(request):
    """
    HTTP endpoint to trigger lifecycle drip emails via external cron service.
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    return _dispatch_cron_command('send_lifecycle_emails', lock_timeout=600)


@csrf_exempt
@require_POST
def trigger_monthly_reports_view(request):
    """
    HTTP endpoint to trigger monthly financial reports via external cron service.
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    return _dispatch_cron_command('send_monthly_report', lock_timeout=900)


@csrf_exempt
@require_POST
def trigger_daily_reminders_view(request):
    """
    HTTP endpoint to trigger daily expense reminders via external cron service.
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    return _dispatch_cron_command('send_daily_reminders', lock_timeout=300)


@csrf_exempt
@require_POST
def trigger_net_worth_snapshots_view(request):
    """
    HTTP endpoint to trigger daily net worth snapshots via external cron service.
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    return _dispatch_cron_command('capture_net_worth_snapshot', lock_timeout=900)


@csrf_exempt
@require_POST
def trigger_announcements(request):
    """
    HTTP endpoint to trigger broadcast announcement sending via external cron service.
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    return _dispatch_cron_command('send_announcements', lock_timeout=600)


@csrf_exempt
@require_POST
def trigger_retry_confirmation_emails(request):
    """
    HTTP endpoint to send a new confirmation link to people whose last one could not be sent.
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    return _dispatch_cron_command('retry_confirmation_emails', lock_timeout=600)


@csrf_exempt
@require_POST
def trigger_ledger_retry_view(request):
    """
    HTTP endpoint to retry failed ledger shadow postings via external cron service.
    Optional query params:
    - limit (default: 200)
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)

    limit = _get_int_param(request, 'limit', 200)
    return _dispatch_cron_command('retry_ledger_shadow_failures', lock_timeout=300, limit=limit)


@csrf_exempt
@require_POST
def trigger_ledger_reconcile_view(request):
    """
    HTTP endpoint to reconcile ledger/account balances via external cron service.
    Optional query params:
    - threshold (default: 0.01)
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)

    threshold = _get_threshold_param(request, '0.01')
    return _dispatch_cron_command('reconcile_ledgers', lock_timeout=600, threshold=threshold)


@csrf_exempt
@require_POST
def trigger_ledger_maintenance_view(request):
    """
    HTTP endpoint to run combined ledger maintenance via external cron service.
    Optional query params:
    - retry_limit (default: 200)
    - threshold (default: 0.01)
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)

    retry_limit = _get_int_param(request, 'retry_limit', 200)
    threshold = _get_threshold_param(request, '0.01')
    return _dispatch_cron_command(
        'run_ledger_maintenance',
        lock_timeout=900,
        retry_limit=retry_limit,
        reconcile=True,
        threshold=threshold,
    )


@csrf_exempt
@require_http_methods(["GET", "POST"])
def trigger_sync_nav_cron_view(request):
    """
    HTTP Cron endpoint to sync daily mutual fund NAVs via external services like cron-job.org.
    Accepts GET or POST requests with X-Cron-Secret header or ?secret= query parameter.
    Runs asynchronously in a background thread by default. Pass ?sync=1 or POST sync=true for synchronous execution.
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)

    force = (request.GET.get('force') or request.POST.get('force', '')).lower() in {'1', 'true', 'yes', 'on'}
    is_sync = (request.GET.get('sync') or request.POST.get('sync', '')).lower() in {'1', 'true', 'yes', 'on'}

    if is_sync:
        if not cache.add('cron_lock_sync_nav_feed', 1, timeout=900):
            return JsonResponse({'success': False, 'message': 'Already running'}, status=409)
        try:
            from ..nav_provider import NAVFetchService
            service = NAVFetchService()
            summary = service.sync_active_holdings_navs(force=force)
            return JsonResponse({
                'success': True,
                'message': 'NAV sync completed successfully',
                'summary': summary,
            })
        except Exception:
            logger.exception("Synchronous cron run failed")
            return JsonResponse({'success': False, 'error': 'Sync failed; see server logs'}, status=500)
        finally:
            cache.delete('cron_lock_sync_nav_feed')

    return _dispatch_cron_command('sync_nav_feed', lock_timeout=900, force=force)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def trigger_sync_funds_cron_view(request):
    """
    HTTP Cron endpoint to sync/refresh the local AMFI mutual fund scheme search catalog (AMFIScheme)
    via external services like cron-job.org or weekly crontab.
    Accepts GET or POST requests with X-Cron-Secret header or ?secret= query parameter.
    Runs asynchronously in a background thread by default. Pass ?sync=1 or POST sync=true for synchronous execution.
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)

    is_sync = (request.GET.get('sync') or request.POST.get('sync', '')).lower() in {'1', 'true', 'yes', 'on'}

    if is_sync:
        if not cache.add('cron_lock_sync_amfi_schemes', 1, timeout=1800):
            return JsonResponse({'success': False, 'message': 'Already running'}, status=409)
        try:
            from ..nav_provider import NAVFetchService
            service = NAVFetchService()
            count = service.sync_amfi_scheme_list()
            return JsonResponse({
                'success': True,
                'message': 'AMFI schemes sync completed successfully',
                'count': count,
            })
        except Exception:
            logger.exception("Synchronous cron run failed")
            return JsonResponse({'success': False, 'error': 'Sync failed; see server logs'}, status=500)
        finally:
            cache.delete('cron_lock_sync_amfi_schemes')

    return _dispatch_cron_command('sync_amfi_schemes', lock_timeout=1800)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def trigger_sync_market_holidays_cron_view(request):
    """
    HTTP Cron endpoint to load the movable market holidays (see expenses/market_holidays.py), meant to run once a year
    from an external service like cron-job.org. Accepts GET or POST with an X-Cron-Secret header.
    Optional query params: year (repeatable, default: this year and the next), prune=1, include_unconfirmed=1.
    Runs in a background thread; the result is in the server log.
    """
    if not _cron_authorized(request):
        return JsonResponse({'error': 'Unauthorized'}, status=403)

    def flag(name):
        return (request.GET.get(name) or request.POST.get(name, '')).lower() in {'1', 'true', 'yes', 'on'}

    years = []
    for raw in request.GET.getlist('year'):
        try:
            years.append(int(raw))
        except ValueError:
            return JsonResponse({'success': False, 'error': f'Not a year: {raw}'}, status=400)
    kwargs = {'prune': flag('prune'), 'include_unconfirmed': flag('include_unconfirmed')}
    if years:
        kwargs['years'] = years
    return _dispatch_cron_command('sync_market_holidays', lock_timeout=300, **kwargs)

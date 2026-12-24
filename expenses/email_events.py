"""What happened to an email after Brevo accepted it, sent to us by Brevo's transactional webhook.

Set it up in Brevo (Transactional > Settings > Webhook): the address is /api/email/brevo-events/, the events are delivered,
soft bounce, hard bounce, invalid email, blocked, error, deferred and spam, and the secret in BREVO_WEBHOOK_SECRET comes
as a bearer token (or as the password of a user:password@ address). Without that variable every request is refused.

Brevo drops an event for good after most error answers and retries only a 429, so a problem on our side answers 429.
"""
import base64
import binascii
import hmac
import json
import logging
import os

from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .email_backends import bare_message_id
from .models import EmailLog

logger = logging.getLogger(__name__)

# event -> (new status, the statuses it may replace): events can arrive late or out of order
CHANGES = {
    'delivered': (EmailLog.DELIVERED, (EmailLog.SENT,)),
    'hard_bounce': (EmailLog.BOUNCED, (EmailLog.SENT, EmailLog.DELIVERED)),
    'invalid_email': (EmailLog.BOUNCED, (EmailLog.SENT, EmailLog.DELIVERED)),
    'blocked': (EmailLog.BLOCKED, (EmailLog.SENT, EmailLog.DELIVERED)),
    'error': (EmailLog.BLOCKED, (EmailLog.SENT, EmailLog.DELIVERED)),
}
NOTES = frozenset({'soft_bounce', 'deferred', 'spam'})      # worth reading on the row, but not a final answer


def _secret_given(request) -> str:
    header = request.headers.get('Authorization', '')
    scheme, _, value = header.partition(' ')
    if scheme.lower() == 'bearer':
        return value.strip()
    if scheme.lower() == 'basic':
        try:
            return base64.b64decode(value.strip()).decode().partition(':')[2]
        except (binascii.Error, UnicodeDecodeError):
            return ''
    return request.headers.get('X-Webhook-Secret', '')


def apply_event(event: dict) -> bool:
    name = str(event.get('event') or '')
    message_id = bare_message_id(event.get('message-id'))
    if not message_id or (name not in CHANGES and name not in NOTES):
        return False
    reason = f"{name}: {event.get('reason') or ''}".rstrip(': ')[:500]
    rows = EmailLog.objects.filter(message_id=message_id)
    if name in NOTES:
        return bool(rows.filter(status__in=(EmailLog.SENT, EmailLog.DELIVERED)).update(error_message=reason))
    status, replaces = CHANGES[name]
    return bool(rows.filter(status__in=replaces).update(
        status=status, error_message=None if status == EmailLog.DELIVERED else reason))


@csrf_exempt
@require_POST
def brevo_events(request):
    expected = os.environ.get('BREVO_WEBHOOK_SECRET', '').strip()
    if not expected or not hmac.compare_digest(_secret_given(request).encode(), expected.encode()):
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    try:
        payload = json.loads(request.body or b'null')
    except ValueError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    events = payload if isinstance(payload, list) else [payload]
    try:
        updated = sum(apply_event(event) for event in events if isinstance(event, dict))
    except DatabaseError:
        logger.exception('Could not record Brevo events')
        return JsonResponse({'error': 'Try again'}, status=429)
    return JsonResponse({'updated': updated})

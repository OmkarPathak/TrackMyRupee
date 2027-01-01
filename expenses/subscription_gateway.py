"""Stopping a subscription at Razorpay, and being sure of it.

A subscription that is not stopped goes on charging somebody, so "stopped" is only said when Razorpay took the request or says the
subscription is over. One that could not be stopped (Razorpay unreachable) is written down and tried again every day.
"""
import logging

import razorpay
from django.conf import settings
from django.db.models import F
from django.utils import timezone

logger = logging.getLogger(__name__)

GATEWAY_TIMEOUT = 20      # seconds; without it a stuck connection to Razorpay would keep the buyer waiting for ever
OVER = frozenset({'cancelled', 'completed', 'expired'})     # (halted is not: Razorpay can make it active again)


def gateway():
    return razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))


def subscription_status(sub_id, client=None):
    """What Razorpay says of it now ('active', 'halted', 'cancelled'...), or '' when it cannot be asked."""
    try:
        entity = (client or gateway()).subscription.fetch(sub_id, timeout=GATEWAY_TIMEOUT)
        return str(entity.get('status') or '') if isinstance(entity, dict) else ''
    except Exception:
        logger.warning("Could not ask Razorpay about subscription %s", sub_id, exc_info=True)
        return ''


def stop_now(sub_id, client=None):
    """Cancel it at once. True only if it will surely charge nothing more by itself."""
    try:
        client = client or gateway()
        client.subscription.cancel(sub_id, timeout=GATEWAY_TIMEOUT)
        return True
    except razorpay.errors.BadRequestError as error:
        # The words of the error are not enough ("...cannot be cancelled" is also a refusal): ask what state it is in.
        # 'created' was never paid: nothing is charged unless its checkout is finished, and then we are told.
        status = subscription_status(sub_id, client)
        logger.info("Razorpay refused to cancel subscription %s (it is %s): %s", sub_id, status or 'unknown', error)
        return status in OVER or status == 'created'
    except Exception:
        logger.warning("Could not reach Razorpay to cancel subscription %s", sub_id, exc_info=True)
        return False


def stop_or_keep_trying(sub_id, client=None):
    """Stop it now, or write it down so that retry_stops() does."""
    from .models import SubscriptionToStop
    if stop_now(sub_id, client):
        SubscriptionToStop.objects.filter(subscription_id=sub_id).delete()
        return True
    SubscriptionToStop.objects.get_or_create(subscription_id=sub_id)
    logger.error("COULD NOT CANCEL SUBSCRIPTION %s: it is tried again every day, or cancel it in the Razorpay dashboard", sub_id)
    return False


def retry_stops():
    """Once a day (it is called by the daily commands, more often does no harm): try the ones that could not be stopped, those
    tried longest ago first, so that some that never can be do not keep the others waiting."""
    from .models import SubscriptionToStop
    stopped = 0
    for row in SubscriptionToStop.objects.order_by(F('last_tried_at').asc(nulls_first=True), 'created_at')[:50]:
        if stop_now(row.subscription_id):
            row.delete()
            stopped += 1
        else:
            SubscriptionToStop.objects.filter(pk=row.pk).update(attempts=F('attempts') + 1, last_tried_at=timezone.now())
            logger.error("Subscription %s still cannot be cancelled (tried %s times)", row.subscription_id, row.attempts + 1)
    return stopped

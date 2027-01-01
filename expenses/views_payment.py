import json
import logging
from datetime import timedelta, timezone as dt_timezone

import razorpay
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.generic import ListView

from finance_tracker.plans import PLAN_DETAILS

from .models import PaymentHistory, SubscriptionPlan, SubscriptionToStop, UserProfile
from .payment_emails import send_upgrade_thank_you
from .subscription_gateway import GATEWAY_TIMEOUT, OVER, stop_now, stop_or_keep_trying, subscription_status

logger = logging.getLogger(__name__)

# What a person is told when a payment step fails. The cause is in the log, never in the response.
PAYMENT_ERROR_MESSAGE = 'Something went wrong while processing your payment. Please try again, or contact support if it keeps happening.'
CANCEL_ERROR_MESSAGE = 'We could not cancel your subscription just now. Please try again, or contact support.'

@login_required
def start_trial(request):
    if request.method == "POST":
        profile = request.user.profile
        began = timezone.now() + timedelta(days=7)
        if profile.has_used_trial and profile.active_tier == 'PRO' and began - timedelta(minutes=10) < profile.subscription_end_date <= began:
            # It started a moment ago, and the answer was lost on the way
            return JsonResponse({'success': True, 'message': '7-Day Pro Trial activated successfully!'})
        if not profile.can_start_trial:
            return JsonResponse({'error': 'Trial already used or not eligible'}, status=400)
        
        # Activate 7-day Pro trial
        profile.tier = 'PRO'
        profile.subscription_end_date = began
        profile.has_used_trial = True
        profile.expiry_reminder_sent = False
        profile.save()
        
        return JsonResponse({'success': True, 'message': '7-Day Pro Trial activated successfully!'})
    return JsonResponse({'error': 'Invalid method'}, status=405)


@login_required
def create_order(request):
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            plan_type = data.get('plan_type')
            duration = data.get('duration', 'YEARLY')
            is_recurring = data.get('is_recurring', True)

            # Only the two paid plans are for sale, and only monthly or yearly (lifetime is granted by
            # hand, never bought here: the one-time price lookup below has no lifetime price).
            if plan_type not in ('PLUS', 'PRO'):
                return JsonResponse({'error': 'Invalid plan'}, status=400)
            if duration not in ('MONTHLY', 'YEARLY'):
                return JsonResponse({'error': 'Invalid duration'}, status=400)

            # Check if this is a recurring plan with a linked Razorpay Plan ID
            db_plan = SubscriptionPlan.objects.filter(tier=plan_type, duration=duration, is_active=True).first()
            
            client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))

            if is_recurring and not (db_plan and db_plan.razorpay_plan_id):
                # Never quietly turn a request for auto-renewal into a one-time payment: the buyer would pay
                # for one period believing it renews.
                return JsonResponse({
                    'error': 'Auto-renewal is not available for this plan right now. Choose a one-time payment '
                             'instead, or try again later.'
                }, status=400)

            if is_recurring and db_plan and db_plan.razorpay_plan_id and duration in ('MONTHLY', 'YEARLY'):
                # A second live subscription would be billed alongside the first. Cancel it (Settings)
                # before starting another; a one-time payment is still possible meanwhile.
                if request.user.profile.auto_renews:
                    return JsonResponse({
                        'error': 'You already have an active auto-renewing subscription. Cancel it from '
                                 'Settings first, or choose "Buy 1 Month/Year" for a one-time payment.'
                    }, status=400)
                # The checkout opened again (another tab, a second click): the same subscription, not one more
                open_already = PaymentHistory.objects.filter(
                    user=request.user, tier=plan_type, duration=duration, status='PENDING', amount=db_plan.price,
                    order_id__startswith='sub_', created_at__gte=timezone.now() - timedelta(hours=1)).order_by('-created_at').first()
                if open_already and subscription_status(open_already.order_id, client) == 'created':
                    UserProfile.objects.filter(user=request.user).update(razorpay_subscription_id=open_already.order_id)
                    return JsonResponse({'id': open_already.order_id, 'type': 'SUBSCRIPTION',
                                         'customer_id': request.user.profile.razorpay_customer_id})
                # One that is still there (halted, ending with its cycle, or left at the checkout) is stopped first: only one id is
                # kept, and what is forgotten could go on charging. The time it paid for stays.
                before = request.user.profile.razorpay_subscription_id
                if before:
                    stop_or_keep_trying(before, client)
                # Handle RECURRING SUBSCRIPTION
                subscription_data = {
                    'plan_id': db_plan.razorpay_plan_id,
                    'customer_notify': 1,
                    'total_count': 100, # Razorpay max limit is 100 for some plan types
                    'notes': {
                        'plan': plan_type,
                        'duration': duration,
                        'user_id': request.user.id
                    }
                }
                subscription = client.subscription.create(data=subscription_data, timeout=GATEWAY_TIMEOUT)

                # Save as pending order for tracking
                PaymentHistory.objects.create(
                    user=request.user,
                    order_id=subscription['id'],  # Using subscription ID here
                    amount=db_plan.price,
                    tier=plan_type,
                    duration=duration,
                    status='PENDING'
                )

                profile = request.user.profile
                profile.razorpay_subscription_id = subscription['id']
                profile.save(update_fields=['razorpay_subscription_id'])

                return JsonResponse({
                    'id': subscription['id'],
                    'type': 'SUBSCRIPTION',
                    'customer_id': request.user.profile.razorpay_customer_id
                })

            # Handle ONE-TIME ORDER (Existing logic or fallbacks)
            
            plan_info = PLAN_DETAILS.get(plan_type)
            if not plan_info:
                return JsonResponse({'error': 'Invalid plan'}, status=400)

            price_key = 'price_yearly' if duration == 'YEARLY' else 'price_monthly'
            price = plan_info.get(price_key)
            if price is None:
                 return JsonResponse({'error': 'Pricing not found for this plan'}, status=400)

            amount_in_paise = int(price * 100)
            
            order_data = {
                'amount': amount_in_paise,
                'currency': 'INR',
                'receipt': f'receipt_order_{request.user.id}_{int(timezone.now().timestamp())}',
                'notes': {
                    'plan': plan_type,
                    'duration': duration,
                    'user_id': request.user.id
                }
            }
            
            order = client.order.create(data=order_data, timeout=GATEWAY_TIMEOUT)
            
            PaymentHistory.objects.create(
                user=request.user,
                order_id=order['id'],
                amount=price,
                tier=plan_type,
                duration=duration,
                status='PENDING'
            )

            return JsonResponse({
                **order, 
                'type': 'ORDER',
                'customer_id': request.user.profile.razorpay_customer_id
            })
        except Exception:
            # The cause goes to the log; the buyer gets a plain message (exception text can name keys, URLs or fields)
            logger.exception("Error creating order")
            return JsonResponse({'error': PAYMENT_ERROR_MESSAGE}, status=500)
    return JsonResponse({'error': 'Invalid method'}, status=405)


NEXT_CHARGE_MAY_BE_LATE = timedelta(days=3)


def _worth(span, tier, in_tier):
    """Time on one plan as time on the other, of the same money: 11 months of Plus are about 5.5 months of Pro."""
    if tier == in_tier or tier not in PLAN_DETAILS or in_tier not in PLAN_DETAILS or not PLAN_DETAILS[in_tier]['price_yearly']:
        return span
    return span * PLAN_DETAILS[tier]['price_yearly'] / PLAN_DETAILS[in_tier]['price_yearly']


def _time_already_paid(profile, exclude=None):
    """What is left of the plan the person paid for (none of it on a free trial, or on a plan that was granted: someone who pays
    during a trial gets the whole period they paid for, and no more)."""
    now, end = timezone.now(), profile.subscription_end_date
    if not end or end <= now:
        return timedelta(0)
    paid = PaymentHistory.objects.filter(user_id=profile.user_id, status='SUCCESS', tier=profile.tier)
    return end - now if paid.exclude(pk=exclude).exists() else timedelta(0)


def _add_paid_time(profile, tier, span, exclude=None, renews=False):
    """Put `span` of `tier` behind the time already paid for. Two plans never mix: the person has the higher one, and the time of
    the lower one counts for what it cost. Nothing paid for is lost, and nothing is given away.

    ``renews``: a subscription paid for `span`. Counted as the higher plan it could run out before the next charge, which would leave
    someone who pays every month on Free for days: then all of it is time on the plan they subscribed to."""
    left = _time_already_paid(profile, exclude)
    together = 'PRO' if left and 'PRO' in (profile.tier, tier) else tier
    total = _worth(span, tier, together) + _worth(left, profile.tier, together)
    if renews and together != tier and total < span + NEXT_CHARGE_MAY_BE_LATE:
        together, total = tier, span + _worth(left, profile.tier, tier)
    profile.tier, profile.subscription_end_date = together, timezone.now() + total


def _already_used(record, payment_id):
    """Has this row, or this very payment, bought something before? A row only gets a payment id when it is applied, so a paid row
    that was later marked FAILED (it could be, by a bad signature) is still a used one."""
    return (record.status == 'SUCCESS' or bool(record.payment_id)
            or PaymentHistory.objects.filter(payment_id=payment_id, status='SUCCESS').exclude(pk=record.pk).exists())


def _apply_payment(records, payment_id, subscription=False):
    """Give what a confirmed payment bought. Returns (record, whether this call applied it).

    Applied exactly once: the row is locked, and only the request that flips it to SUCCESS touches the profile. The browser and
    Razorpay's webhook both report a payment, in either order, and a repeated report (double click, replayed request, an old
    order after an upgrade) changes nothing.
    """
    with transaction.atomic():
        record = records.select_for_update().order_by('-created_at').first()
        if not record or _already_used(record, payment_id):
            return record, False

        record.payment_id = payment_id
        record.status = 'SUCCESS'
        record.save()

        profile = UserProfile.objects.select_for_update().get(user_id=record.user_id)
        before = profile.razorpay_subscription_id
        if subscription:
            profile.razorpay_subscription_id = record.order_id
            profile.cancel_at_cycle_end = profile.subscription_halted = False       # a new one: what was so of the one before is not of this
        else:
            profile.razorpay_order_id = record.order_id

        if record.duration == 'LIFETIME':
            profile.is_lifetime = True
            profile.tier = record.tier
        else:
            # A subscription's real end date arrives with the webhook (Razorpay's current_end);
            # this is the provisional window until then. A one-time payment is final.
            days = 30 if record.duration == 'MONTHLY' else 365
            _add_paid_time(profile, record.tier, timedelta(days=days), exclude=record.pk, renews=subscription)

        profile.expiry_reminder_sent = False
        profile.save()
    record.user.profile = profile
    if subscription:
        _keep_only(record.order_id, before)
    return record, True


def _period(entity, history):
    """How long the period is that a subscription was just charged for."""
    if entity.get('current_start'):
        return timedelta(seconds=entity['current_end'] - entity['current_start'])
    yearly = PaymentHistory.objects.filter(order_id=history.order_id, duration='YEARLY').exists() if history else False
    return timedelta(days=365 if yearly else 30)


def _keep_only(sub_id, before):
    """This subscription was just paid for. Another one of the same person (two checkouts were open) must not go on charging."""
    SubscriptionToStop.objects.filter(subscription_id=sub_id).delete()
    if before and before != sub_id:
        stop_or_keep_trying(before)


def _charged_until(entity, history, paid_until):
    """The end of the plan after a renewal. Time bought on top of the subscription is kept behind the period just charged,
    not swallowed by it. (An end a few days after the last period is only the estimate made before Razorpay said the real one.)"""
    current_end = timezone.datetime.fromtimestamp(entity['current_end'], tz=dt_timezone.utc)
    if not paid_until or not PaymentHistory.objects.filter(
            user=history.user_id if history else None, status='SUCCESS').exclude(order_id=entity['id']).exists():
        return max(current_end, paid_until or current_end)
    on_top = paid_until - (current_end - _period(entity, history))
    return max(current_end + on_top if on_top > timedelta(days=5) else current_end, paid_until)


def _apply_subscription_charge(entity, payment):
    """Razorpay charged a subscription: its first payment, or a renewal. Applied once per payment.

    The payment row and then the profile are locked, in the same order as _apply_payment: the browser reports the first charge at
    about the same moment, and each used to save over what the other had just written.
    """
    sub_id, payment_id = entity['id'], payment['id']
    thank_you_for = None
    with transaction.atomic():
        history = PaymentHistory.objects.select_for_update().filter(order_id=sub_id).order_by('-created_at', '-pk').first()
        profiles = UserProfile.objects.select_for_update()
        profile = profiles.filter(razorpay_subscription_id=sub_id).first()
        if not profile and history and history.user_id:
            profile = profiles.get(user_id=history.user_id)
        if not profile:
            logger.error("subscription.charged: could not find profile for sub_id=%s. Payment %s charged but subscription NOT activated: "
                         "refund it. The subscription is being cancelled.", sub_id, payment_id)
            transaction.on_commit(lambda: stop_or_keep_trying(sub_id))          # (its account is gone, and must not be charged again)
            return
        already = PaymentHistory.objects.filter(payment_id=payment_id).first()
        if already:
            # Razorpay repeats a report it got no answer to; or the browser told us first, and its end date was only an estimate
            current_end = timezone.datetime.fromtimestamp(entity['current_end'], tz=dt_timezone.utc)
            if (already.status == 'SUCCESS' and profile.razorpay_subscription_id == sub_id and profile.tier == already.tier
                    and current_end > timezone.now() and profile.subscription_end_date and profile.subscription_end_date < current_end):
                profile.subscription_end_date = current_end
                profile.save(update_fields=['subscription_end_date'])
            logger.info("subscription.charged: payment_id=%s was applied before.", payment_id)
            return

        now = timezone.now()
        before = profile.razorpay_subscription_id
        # Time already paid for is kept, never cut short by this charge
        left = _time_already_paid(profile)
        # The tier is the one ordered (create_order); the subscription's notes are the fallback. So the plan is activated even
        # if the buyer closed the page before verify_payment ran.
        tier = history.tier if history else (entity.get('notes') or {}).get('plan', profile.tier)

        if history and history.status != 'SUCCESS' and not history.payment_id:
            history.payment_id, history.status = payment_id, 'SUCCESS'
            history.save()
            thank_you_for = history
        else:
            row = PaymentHistory.objects.create(
                user=profile.user, order_id=sub_id, payment_id=payment_id, amount=payment['amount'] / 100, tier=tier,
                duration='RECURRING', status='SUCCESS')
            thank_you_for = None if history else row

        if thank_you_for:
            # The first charge of a new subscription, with time left: that time is added, as verify_payment does
            until = timezone.datetime.fromtimestamp(entity['current_end'], tz=dt_timezone.utc)
            _add_paid_time(profile, tier, until - now, exclude=thank_you_for.pk, renews=True)
            profile.cancel_at_cycle_end = False
        elif left and profile.tier != tier:
            # A renewal of one plan while time on the other is left: what was charged is added to it for what it cost
            _add_paid_time(profile, tier, _period(entity, history), renews=True)
        else:
            if profile.active_tier == 'FREE':
                profile.cancel_at_cycle_end = False         # (a halted one that Razorpay made active again)
            profile.subscription_end_date = _charged_until(entity, history, now + left if left else None)
            profile.tier = tier
        profile.razorpay_subscription_id = sub_id
        profile.subscription_halted = False
        profile.expiry_reminder_sent = False
        profile.save(update_fields=['tier', 'razorpay_subscription_id', 'subscription_end_date', 'expiry_reminder_sent', 'cancel_at_cycle_end',
                                    'subscription_halted'])
    logger.info("subscription.charged: activated tier=%s for sub_id=%s until %s", profile.tier, sub_id, profile.subscription_end_date)
    if thank_you_for:
        _keep_only(sub_id, before)
        send_upgrade_thank_you(profile.user, thank_you_for)


def _end_subscription(sub_id, how):
    """The subscription is over at Razorpay and will charge nothing more: forget it.

    cancelled: the time already paid for stays. halted (its payments kept failing) and completed (every cycle used): the plan it
    paid for ends now. A halted one is not forgotten: Razorpay can make it active again, and then it must still be ours to cancel. What was bought apart from it, a one-time payment or a lifetime plan, is not the subscription's to end.
    """
    with transaction.atomic():
        profile = UserProfile.objects.select_for_update().filter(razorpay_subscription_id=sub_id).first()
        if not profile:
            return
        if how != 'cancelled':
            now, end = timezone.now(), profile.subscription_end_date
            apart = PaymentHistory.objects.filter(user_id=profile.user_id, status='SUCCESS').exclude(order_id=sub_id)
            if profile.is_lifetime or (end and end > now and apart.exists()):
                bought = apart.filter(duration='LIFETIME') if profile.is_lifetime else apart
                if bought.exists() and not bought.filter(tier='PRO').exists():
                    profile.tier = bought.order_by('-created_at', '-pk').first().tier
            else:
                profile.tier = 'FREE'
                if how == 'halted':
                    profile.subscription_end_date = now
            logger.warning("subscription.%s for sub_id=%s: user %s is now on %s", how, sub_id, profile.user_id, profile.tier)
        if how != 'halted':
            profile.razorpay_subscription_id = None
            profile.cancel_at_cycle_end = False
        elif profile.cancel_at_cycle_end:
            # They had cancelled it already: it does not get the chance to start again
            profile.razorpay_subscription_id, profile.cancel_at_cycle_end = None, False
            transaction.on_commit(lambda: stop_or_keep_trying(sub_id))
        profile.subscription_halted = how == 'halted' and bool(profile.razorpay_subscription_id)       # (it does not renew by itself now; a charge says that it does again)
        profile.save(update_fields=['tier', 'subscription_end_date', 'razorpay_subscription_id', 'cancel_at_cycle_end', 'subscription_halted'])


def _take_back(payment_id):
    """The money of a payment went back to the buyer (a full refund, or a dispute they won): what it bought goes too, once.

    The time it bought is taken off the plan; what other payments bought stays. A subscription is stopped, or it would charge again."""
    with transaction.atomic():
        record = PaymentHistory.objects.select_for_update().filter(payment_id=payment_id, status='SUCCESS').first()
        if not record:
            return
        record.status = 'REFUNDED'
        record.save(update_fields=['status'])
        profile = UserProfile.objects.select_for_update().filter(user_id=record.user_id).first() if record.user_id else None
        if profile:
            others = PaymentHistory.objects.filter(user_id=record.user_id, status='SUCCESS')
            if record.duration == 'LIFETIME':
                if not others.filter(duration='LIFETIME').exists():
                    profile.is_lifetime = False
            elif profile.subscription_end_date and not profile.is_lifetime:
                yearly = record.duration == 'YEARLY' or (
                    record.duration == 'RECURRING' and PaymentHistory.objects.filter(order_id=record.order_id, duration='YEARLY').exists())
                profile.subscription_end_date -= _worth(timedelta(days=365 if yearly else 30), record.tier, profile.tier)
            now = timezone.now()
            if not profile.is_lifetime:
                left = profile.subscription_end_date - now if profile.subscription_end_date else timedelta(0)
                kept = others.order_by('-created_at', '-pk')
                if left <= timedelta(0) or not kept.exists():
                    profile.tier, profile.subscription_end_date = 'FREE', min(profile.subscription_end_date or now, now)
                elif profile.tier == 'PRO' and not kept.filter(tier='PRO').exists():
                    profile.subscription_end_date = now + _worth(left, 'PRO', kept.first().tier)
                    profile.tier = kept.first().tier
            if profile.razorpay_subscription_id == record.order_id:
                profile.razorpay_subscription_id = None
                profile.cancel_at_cycle_end = profile.subscription_halted = False
            profile.save(update_fields=['tier', 'is_lifetime', 'subscription_end_date', 'razorpay_subscription_id', 'cancel_at_cycle_end',
                                        'subscription_halted'])
            logger.warning("Payment %s was returned: user %s is now on %s", payment_id, profile.user_id, profile.active_tier)
    if record.order_id.startswith('sub_'):
        stop_or_keep_trying(record.order_id)


@login_required
def verify_payment(request):
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            razorpay_payment_id = data.get('razorpay_payment_id')
            razorpay_signature = data.get('razorpay_signature')
            
            # Can be either order_id or subscription_id
            razorpay_order_id = data.get('razorpay_order_id')
            razorpay_subscription_id = data.get('razorpay_subscription_id')
            
            # Only what the signature is for may be activated: naming a paid subscription and somebody's unpaid order
            # in one request must never activate the order
            target_id = razorpay_subscription_id or razorpay_order_id

            client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
            
            # Verify Signature
            try:
                if razorpay_subscription_id:
                    params_dict = {
                        'razorpay_subscription_id': razorpay_subscription_id,
                        'razorpay_payment_id': razorpay_payment_id,
                        'razorpay_signature': razorpay_signature
                    }
                    client.utility.verify_subscription_payment_signature(params_dict)
                else:
                    params_dict = {
                        'razorpay_order_id': razorpay_order_id,
                        'razorpay_payment_id': razorpay_payment_id,
                        'razorpay_signature': razorpay_signature
                    }
                    client.utility.verify_payment_signature(params_dict)
            except razorpay.errors.SignatureVerificationError:
                # (never a paid one: marking it failed would let the genuine signature be used again)
                PaymentHistory.objects.filter(order_id=target_id, user=request.user, status='PENDING').update(status='FAILED')
                return JsonResponse({'error': 'Signature Verification Failed'}, status=400)

            payment_record, applied = _apply_payment(
                PaymentHistory.objects.filter(order_id=target_id, user=request.user), razorpay_payment_id,
                subscription=bool(razorpay_subscription_id))
            if not payment_record:
                return JsonResponse({'error': 'Order not found'}, status=404)
            if applied:
                send_upgrade_thank_you(payment_record.user, payment_record)
            return JsonResponse({'success': True})
        except PaymentHistory.DoesNotExist:
             return JsonResponse({'error': 'Order not found'}, status=404)
        except Exception:
            logger.exception("Error verifying payment")
            return JsonResponse({'error': PAYMENT_ERROR_MESSAGE}, status=500)
    return JsonResponse({'error': 'Invalid method'}, status=405)


@csrf_exempt
def razorpay_webhook(request):
    if request.method == "POST":
        try:
            webhook_secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', None)
            if not webhook_secret:
                logger.error("RAZORPAY_WEBHOOK_SECRET not set")
                return JsonResponse({'status': 'error'}, status=400)

            client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
            
            # Verify Webhook Signature
            payload = request.body
            signature = request.headers.get('X-Razorpay-Signature')
            
            try:
                client.utility.verify_webhook_signature(payload.decode('utf-8'), signature, webhook_secret)
            except razorpay.errors.SignatureVerificationError:
                return JsonResponse({'status': 'invalid signature'}, status=400)

            event_data = json.loads(payload)
            event = event_data.get('event')
            
            # Handle Subscription Events
            if event == 'subscription.charged':
                _apply_subscription_charge(event_data['payload']['subscription']['entity'], event_data['payload']['payment']['entity'])

            elif event in ('order.paid', 'payment.captured'):
                # A one-time payment. The browser normally reports it (verify_payment), but someone who pays in a UPI app
                # may never come back to the page: without this they would have paid for nothing.
                payment = event_data['payload']['payment']['entity']
                records = PaymentHistory.objects.filter(order_id=payment.get('order_id') or '', user__isnull=False)
                record, applied = _apply_payment(records, payment['id'])
                if applied:
                    send_upgrade_thank_you(record.user, record)
                    logger.info(f"{event}: activated tier={record.tier} for order_id={record.order_id}")

            elif event in ('subscription.cancelled', 'subscription.halted', 'subscription.completed'):
                _end_subscription(event_data['payload']['subscription']['entity']['id'], event.split('.')[1])

            elif event == 'refund.processed':
                payment = event_data['payload']['payment']['entity']
                if payment.get('refund_status') == 'full' or (payment.get('amount_refunded') or 0) >= payment['amount']:
                    _take_back(payment['id'])
                else:
                    logger.info("refund.processed: part of payment %s was returned, the plan stays.", payment['id'])

            elif event == 'payment.dispute.lost':
                _take_back(event_data['payload']['dispute']['entity']['payment_id'])

            elif event == 'payment.dispute.created':
                logger.error("A payment is disputed, answer it in the Razorpay dashboard: %s", event_data['payload']['dispute']['entity'].get('payment_id'))

            elif event == 'subscription.pending':
                # Razorpay is retrying a failed charge — no action needed yet, but
                # log it so we know a halted event may follow if retries are exhausted.
                sub_id = event_data['payload']['subscription']['entity']['id']
                logger.info(f"subscription.pending: payment retry in progress for sub_id={sub_id}")

            return JsonResponse({'status': 'ok'})
        except Exception:
            logger.exception("Webhook Error")
            return JsonResponse({'status': 'error'}, status=500)
    return JsonResponse({'error': 'Invalid method'}, status=405)


@login_required
def cancel_subscription(request):
    if request.method == "POST":
        try:
            profile = request.user.profile
            sub_id = profile.razorpay_subscription_id
            
            if not sub_id:
                return JsonResponse({'error': 'No active subscription found'}, status=400)
            
            if profile.cancel_at_cycle_end:
                return JsonResponse({
                    'success': True,
                    'message': 'Subscription is already scheduled to be cancelled at the end of your current cycle.'
                })
            
            client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
            
            if profile.subscription_halted:
                # It has no cycle to wait for, and could start charging again: it is stopped now, and only said to be when it is
                if not stop_now(sub_id, client):
                    return JsonResponse({'error': CANCEL_ERROR_MESSAGE}, status=502)
                UserProfile.objects.filter(pk=profile.pk, razorpay_subscription_id=sub_id).update(
                    razorpay_subscription_id=None, subscription_halted=False, cancel_at_cycle_end=False)
                return JsonResponse({'success': True, 'message': 'Your subscription has ended. Nothing more will be charged.'})

            # Cancel at the end of the billing cycle
            # This ensures the user gets what they paid for until the expiry date
            try:
                client.subscription.cancel(sub_id, {'cancel_at_cycle_end': 1}, timeout=GATEWAY_TIMEOUT)
            except razorpay.errors.BadRequestError as e:
                # What the refusal says is not enough to call it cancelled: ask Razorpay what state it is in
                status = subscription_status(sub_id, client)
                if status in OVER or (status in ('halted', 'pending', 'authenticated') and stop_now(sub_id, client)):
                    logger.info("Subscription %s of user %s was %s and charges nothing more", sub_id, request.user.id, status)
                    profile.cancel_at_cycle_end = True
                    profile.save(update_fields=['cancel_at_cycle_end'])
                    return JsonResponse({
                        'success': True,
                        'message': 'Your subscription has ended. Nothing more will be charged.'
                    })
                logger.warning("Razorpay refused to cancel subscription %s of user %s (it is %s): %s", sub_id, request.user.id, status or 'unknown', e)
                return JsonResponse({'error': CANCEL_ERROR_MESSAGE}, status=400)
            except (razorpay.errors.GatewayError, razorpay.errors.ServerError) as e:
                logger.warning(f"Razorpay gateway error cancelling subscription {sub_id} for user {request.user.id}: {e}")
                return JsonResponse({'error': 'Payment gateway error. Please try again later.'}, status=502)
            
            # Update local state immediately for UI feedback
            profile.cancel_at_cycle_end = True
            profile.save(update_fields=['cancel_at_cycle_end'])
            
            return JsonResponse({
                'success': True,
                'message': 'Subscription cancelled successfully. You will have access until the end of your current cycle.'
            })
        except Exception:
            logger.exception("Error cancelling subscription")
            return JsonResponse({'error': CANCEL_ERROR_MESSAGE}, status=500)
    return JsonResponse({'error': 'Invalid method'}, status=405)


class PaymentHistoryView(LoginRequiredMixin, ListView):
    model = PaymentHistory
    template_name = 'expenses/payment_history.html'
    context_object_name = 'payments'
    paginate_by = 10

    def get_queryset(self):
        return PaymentHistory.objects.filter(user=self.request.user).order_by('-created_at')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['profile'] = self.request.user.profile
        return context

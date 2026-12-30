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

from .models import PaymentHistory, SubscriptionPlan, UserProfile
from .payment_emails import send_upgrade_thank_you

logger = logging.getLogger(__name__)

GATEWAY_TIMEOUT = 20      # seconds; without it a stuck connection to Razorpay would keep the buyer waiting for ever

# What a person is told when a payment step fails. The cause is in the log, never in the response.
PAYMENT_ERROR_MESSAGE = 'Something went wrong while processing your payment. Please try again, or contact support if it keeps happening.'
CANCEL_ERROR_MESSAGE = 'We could not cancel your subscription just now. Please try again, or contact support.'

@login_required
def start_trial(request):
    if request.method == "POST":
        profile = request.user.profile
        if not profile.can_start_trial:
            return JsonResponse({'error': 'Trial already used or not eligible'}, status=400)
        
        # Activate 7-day Pro trial
        profile.tier = 'PRO'
        profile.subscription_end_date = timezone.now() + timedelta(days=7)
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


def _paid_period_start(profile, payment_record):
    """When the period this payment buys begins: at the end of time already paid for, else now.

    Time left on a free trial, or on a plan that was granted rather than bought, is not "paid for",
    so it is not stretched: someone who pays during a trial gets the whole period they paid for.
    """
    now = timezone.now()
    end = profile.subscription_end_date
    if end and end > now and PaymentHistory.objects.filter(
        user=profile.user, status='SUCCESS'
    ).exclude(pk=payment_record.pk).exists():
        return end
    return now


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
        profile.tier = record.tier
        if subscription:
            profile.razorpay_subscription_id = record.order_id
            profile.cancel_at_cycle_end = False       # a new one: an earlier cancellation was of the one before
        else:
            profile.razorpay_order_id = record.order_id

        if record.duration == 'LIFETIME':
            profile.is_lifetime = True
        else:
            # A subscription's real end date arrives with the webhook (Razorpay's current_end);
            # this is the provisional window until then. A one-time payment is final.
            days = 30 if record.duration == 'MONTHLY' else 365
            profile.subscription_end_date = _paid_period_start(profile, record) + timedelta(days=days)

        profile.expiry_reminder_sent = False
        profile.save()
    record.user.profile = profile
    return record, True


def _charged_until(entity, history, paid_until):
    """The end of the plan after a renewal. Time bought on top of the subscription is kept behind the period just charged,
    not swallowed by it. (An end a few days after the last period is only the estimate made before Razorpay said the real one.)"""
    current_end = timezone.datetime.fromtimestamp(entity['current_end'], tz=dt_timezone.utc)
    if not paid_until or not PaymentHistory.objects.filter(
            user=history.user_id if history else None, status='SUCCESS').exclude(order_id=entity['id']).exists():
        return max(current_end, paid_until or current_end)
    if entity.get('current_start'):
        started = timezone.datetime.fromtimestamp(entity['current_start'], tz=dt_timezone.utc)
    else:
        yearly = PaymentHistory.objects.filter(order_id=history.order_id, duration='YEARLY').exists() if history else False
        started = current_end - timedelta(days=365 if yearly else 30)
    on_top = paid_until - started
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
            logger.error("subscription.charged: could not find profile for sub_id=%s. Payment charged but subscription NOT activated.", sub_id)
            return
        if PaymentHistory.objects.filter(payment_id=payment_id).exists():        # (Razorpay repeats a report it got no answer to)
            logger.info("subscription.charged: duplicate delivery for payment_id=%s, skipping.", payment_id)
            return

        now = timezone.now()
        paid = PaymentHistory.objects.filter(user=profile.user, status='SUCCESS')
        # Time and a higher plan already paid for are kept, never cut short by this charge
        end = profile.subscription_end_date
        paid_until = end if end and end > now and paid.exists() else None
        keeps_pro = bool(paid_until and profile.is_pro and paid.filter(tier='PRO').exists())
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
            until += paid_until - now if paid_until else timedelta(0)
            profile.cancel_at_cycle_end = False
        else:
            until = _charged_until(entity, history, paid_until)
        profile.tier = 'PRO' if keeps_pro else tier
        profile.razorpay_subscription_id = sub_id
        profile.subscription_end_date = until
        profile.expiry_reminder_sent = False
        profile.save(update_fields=['tier', 'razorpay_subscription_id', 'subscription_end_date', 'expiry_reminder_sent', 'cancel_at_cycle_end'])
    logger.info("subscription.charged: activated tier=%s for sub_id=%s until %s", profile.tier, sub_id, profile.subscription_end_date)
    if thank_you_for:
        send_upgrade_thank_you(profile.user, thank_you_for)


def _end_subscription(sub_id, how):
    """The subscription is over at Razorpay and will charge nothing more: forget it.

    cancelled: the time already paid for stays. halted (its payments kept failing) and completed (every cycle used): the plan it
    paid for ends now. What was bought apart from it, a one-time payment or a lifetime plan, is not the subscription's to end.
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
        profile.razorpay_subscription_id = None
        profile.cancel_at_cycle_end = False
        profile.save(update_fields=['tier', 'subscription_end_date', 'razorpay_subscription_id', 'cancel_at_cycle_end'])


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
            
            # Cancel at the end of the billing cycle
            # This ensures the user gets what they paid for until the expiry date
            try:
                client.subscription.cancel(sub_id, {'cancel_at_cycle_end': 1}, timeout=GATEWAY_TIMEOUT)
            except razorpay.errors.BadRequestError as e:
                err_msg = str(e).strip()
                err_msg_lower = err_msg.lower()
                # Handle cases where the subscription is already cancelled, completed, expired, or non-cancellable
                if any(term in err_msg_lower for term in ['cancel', 'completed', 'expired', 'not cancellable', 'halted']):
                    logger.info(
                        f"Subscription {sub_id} for user {request.user.id} was already inactive/cancelled in Razorpay: {err_msg}"
                    )
                    profile.cancel_at_cycle_end = True
                    profile.save(update_fields=['cancel_at_cycle_end'])
                    return JsonResponse({
                        'success': True,
                        'message': 'Subscription is already cancelled or scheduled to end at the end of your current cycle.'
                    })
                # Other BadRequestErrors (e.g. invalid parameter)
                logger.warning(f"Razorpay BadRequestError cancelling subscription {sub_id} for user {request.user.id}: {err_msg}")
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

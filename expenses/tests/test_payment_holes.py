"""Ways a payment could buy more than was paid for, or lose what was paid for (each was possible once)."""
import hashlib
import hmac
import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from expenses.models import PaymentHistory, UserProfile
from expenses.views.settings import delete_user_account

SECRET = 'rzp_secret'


def sign(text, key=SECRET):
    return hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest()


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', RAZORPAY_KEY_ID='k', RAZORPAY_KEY_SECRET=SECRET,
                   RAZORPAY_WEBHOOK_SECRET='hook')
class Base(TestCase):
    """Nothing is patched: the signatures are real ones, checked by Razorpay's own library."""
    def setUp(self):
        self.user = User.objects.create_user('buyer', email='buyer@example.com', password='x')
        self.client.force_login(self.user)

    @property
    def profile(self):
        return UserProfile.objects.get(user=self.user)

    def days_left(self):
        return round((self.profile.subscription_end_date - timezone.now()).total_seconds() / 86400)

    def row(self, order_id, tier='PLUS', duration='MONTHLY', status='PENDING', payment_id=None, days_ago=0):
        row = PaymentHistory.objects.create(user=self.user, order_id=order_id, amount=49, tier=tier, duration=duration, status=status, payment_id=payment_id)
        PaymentHistory.objects.filter(pk=row.pk).update(created_at=timezone.now() - timedelta(days=days_ago))
        return row

    def plan(self, tier, days, sub=None, **more):
        UserProfile.objects.filter(user=self.user).update(
            tier=tier, subscription_end_date=timezone.now() + timedelta(days=days), razorpay_subscription_id=sub, **more)

    def verify(self, **data):
        return self.client.post(reverse('verify-payment'), json.dumps(data), content_type='application/json')

    def paid_order(self, order_id, payment_id, signature=None):
        return self.verify(razorpay_order_id=order_id, razorpay_payment_id=payment_id, razorpay_signature=signature or sign(f'{order_id}|{payment_id}'))

    def paid_subscription(self, sub_id, payment_id, **more):
        return self.verify(razorpay_subscription_id=sub_id, razorpay_payment_id=payment_id, razorpay_signature=sign(f'{payment_id}|{sub_id}'), **more)

    def webhook(self, event, sub_id='sub_1', payment_id='pay_new', start=0, end=30):
        now = timezone.now()
        body = json.dumps({'event': event, 'payload': {
            'subscription': {'entity': {'id': sub_id, 'current_start': int((now + timedelta(days=start)).timestamp()),
                                        'current_end': int((now + timedelta(days=end)).timestamp())}},
            'payment': {'entity': {'id': payment_id, 'amount': 4900}}}})
        answer = self.client.post(reverse('razorpay-webhook'), body, content_type='application/json', HTTP_X_RAZORPAY_SIGNATURE=sign(body, 'hook'))
        self.assertEqual(answer.status_code, 200, answer.content)


class FreePlanTests(Base):
    def test_a_subscription_payment_does_not_activate_an_unpaid_order_named_beside_it(self):
        self.row('sub_1')
        self.assertEqual(self.paid_subscription('sub_1', 'pay_1').status_code, 200)
        order = self.row('order_pro', 'PRO', 'YEARLY')
        self.paid_subscription('sub_1', 'pay_1', razorpay_order_id='order_pro')
        order.refresh_from_db()
        self.assertEqual((order.status, self.profile.tier, self.days_left()), ('PENDING', 'PLUS', 30))

    def test_a_bad_signature_never_reopens_a_payment_that_was_used(self):
        row = self.row('order_1')
        self.paid_order('order_1', 'pay_1')
        self.plan('PLUS', 5)                            # (25 days later)
        for _ in range(3):
            self.assertEqual(self.paid_order('order_1', 'pay_1', 'forged').status_code, 400)
            self.assertEqual(self.paid_order('order_1', 'pay_1').status_code, 200)
        row.refresh_from_db()
        self.assertEqual((row.status, self.days_left()), ('SUCCESS', 5))

    def test_a_payment_someone_already_reopened_that_way_cannot_be_used_again(self):
        self.row('order_1', status='FAILED', payment_id='pay_1')
        self.plan('PLUS', 5)
        self.paid_order('order_1', 'pay_1')
        self.assertEqual(self.days_left(), 5)

    def test_a_first_try_with_a_bad_signature_does_not_stop_the_real_payment(self):
        self.row('order_1')
        self.paid_order('order_1', 'pay_1', 'garbled')
        self.paid_order('order_1', 'pay_1')
        self.assertEqual((self.profile.tier, self.days_left()), ('PLUS', 30))

    def test_a_failed_check_and_the_webhook_together_apply_the_first_charge_once(self):
        self.row('sub_1')
        self.verify(razorpay_subscription_id='sub_1', razorpay_payment_id='pay_1', razorpay_signature='garbled')
        self.webhook('subscription.charged', payment_id='pay_1')
        self.paid_subscription('sub_1', 'pay_1')
        self.assertEqual(self.days_left(), 30)
        self.assertEqual(PaymentHistory.objects.count(), 1)


class SubscriptionAndMoreTests(Base):
    """A subscription, with something else bought beside it."""
    def subscribed(self, days, tier='PLUS', on_top=None):
        self.row('sub_1', tier, status='SUCCESS', payment_id='pay_0', days_ago=29)
        if on_top:
            self.row('order_1', on_top, 'YEARLY', status='SUCCESS', payment_id='pay_top', days_ago=2)
        self.plan(on_top or tier, days, 'sub_1')

    def test_a_renewal_keeps_the_year_bought_on_top_and_adds_its_month(self):
        self.subscribed(365, on_top='PLUS')
        self.webhook('subscription.charged', payment_id='pay_2')
        self.assertEqual(self.days_left(), 395)
        self.webhook('subscription.charged', payment_id='pay_3', start=30, end=60)
        self.assertEqual(self.days_left(), 425)

    def test_a_plain_renewal_ends_when_razorpay_says(self):
        self.subscribed(1)
        self.webhook('subscription.charged', payment_id='pay_2')
        self.assertEqual(self.days_left(), 30)

    def test_buying_once_does_not_hide_the_subscription(self):
        self.subscribed(365, on_top='PLUS')
        self.assertTrue(self.profile.auto_renews)
        self.assertTrue(self.profile.bought_time_on_top)
        self.assertContains(self.client.get(reverse('payment-history')), 'Access expires on')
        self.assertNotContains(self.client.get(reverse('settings-home')), 'Next billing date')
        with patch('expenses.subscription_gateway.razorpay.Client') as client:
            delete_user_account(self.user.pk)
        self.assertEqual([c.args for c in client.return_value.subscription.cancel.call_args_list], [('sub_1',)])

    def test_a_second_subscription_is_refused_while_the_first_still_charges(self):
        from expenses.models import SubscriptionPlan
        SubscriptionPlan.objects.update_or_create(tier='PRO', duration='YEARLY', defaults={'price': 999, 'razorpay_plan_id': 'plan_x', 'is_active': True})
        self.subscribed(365, on_top='PLUS')
        with patch('expenses.views_payment.razorpay.Client') as client:
            answer = self.client.post(reverse('create-order'), json.dumps({'plan_type': 'PRO', 'duration': 'YEARLY'}), content_type='application/json')
        self.assertEqual(answer.status_code, 400)
        client.return_value.subscription.create.assert_not_called()

    def test_a_subscription_that_stopped_charging_long_ago_is_not_running(self):
        self.row('sub_1', status='SUCCESS', payment_id='pay_0', days_ago=90)
        self.row('order_1', duration='YEARLY', status='SUCCESS', payment_id='pay_top')
        self.plan('PLUS', 365, 'sub_1')
        self.assertFalse(self.profile.auto_renews)

    def test_the_end_of_a_subscription_leaves_a_year_bought_apart(self):
        for event in ('subscription.halted', 'subscription.completed', 'subscription.cancelled'):
            with self.subTest(event):
                PaymentHistory.objects.all().delete()
                self.subscribed(300, on_top='PRO')
                self.webhook(event)
                self.assertEqual((self.profile.active_tier, self.days_left(), self.profile.auto_renews), ('PRO', 300, False))

    def test_the_end_of_a_subscription_leaves_a_lifetime_plan(self):
        for event in ('subscription.halted', 'subscription.completed'):
            with self.subTest(event):
                PaymentHistory.objects.all().delete()
                self.subscribed(3)
                UserProfile.objects.filter(user=self.user).update(is_lifetime=True, tier='PRO')
                self.webhook(event)
                self.assertEqual(self.profile.active_tier, 'PRO')

    def test_a_pro_subscription_that_ends_goes_back_to_the_plus_bought_apart(self):
        self.subscribed(200, tier='PRO', on_top='PLUS')
        UserProfile.objects.filter(user=self.user).update(tier='PRO')
        self.webhook('subscription.halted')
        self.assertEqual((self.profile.active_tier, self.days_left()), ('PLUS', 200))

    def test_the_webhook_works_from_what_is_stored_now(self):
        """The browser's report and the webhook's arrive together: whichever comes second must see what the first one wrote."""
        self.row('sub_1')
        self.plan('PRO', 100)
        self.row('order_1', 'PRO', 'YEARLY', status='SUCCESS', payment_id='pay_top')
        self.paid_subscription('sub_1', 'pay_1')
        self.webhook('subscription.charged', payment_id='pay_1')
        self.assertEqual((self.days_left(), self.profile.razorpay_subscription_id), (115, 'sub_1'))       # (a month of Plus is half a month of Pro)
        self.assertEqual(PaymentHistory.objects.filter(payment_id='pay_1').count(), 1)

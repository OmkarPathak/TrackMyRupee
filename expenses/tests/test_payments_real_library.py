"""Every way of paying, through Razorpay's own library: real requests, real signatures, only the network is replaced."""
import hashlib
import hmac
import itertools
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import requests
from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from expenses.models import PaymentHistory, SubscriptionPlan
from finance_tracker.plans import PLAN_DETAILS

KEY, SECRET, HOOK = 'rzp_test_key', 'key-secret', 'hook-secret'


def sign(text, secret=SECRET):
    return hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest()


@override_settings(RAZORPAY_KEY_ID=KEY, RAZORPAY_KEY_SECRET=SECRET, RAZORPAY_WEBHOOK_SECRET=HOOK,
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RealLibraryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('buyer', 'buyer@example.com', 'pw')
        self.client.force_login(self.user)
        mail.outbox = []
        for tier in ('PLUS', 'PRO'):
            for duration, key in (('MONTHLY', 'price_monthly'), ('YEARLY', 'price_yearly')):
                SubscriptionPlan.objects.update_or_create(tier=tier, duration=duration, defaults={
                    'name': tier, 'price': PLAN_DETAILS[tier][key], 'razorpay_plan_id': f'plan_{tier}_{duration}', 'is_active': True})
        self.sent, ids = [], itertools.count(1)

        def post(url, data=None, **options):
            self.sent.append((url, json.loads(data) if data else {}, options))
            kind = 'sub' if 'subscriptions' in url else 'order'
            return MagicMock(status_code=200, json=lambda n=next(ids): {'id': f'{kind}_{n}', 'status': 'created'})
        patcher = patch.object(requests.Session, 'post', side_effect=post)
        self.post = patcher.start()
        self.addCleanup(patcher.stop)

    @property
    def profile(self):
        self.user.profile.refresh_from_db()
        return self.user.profile

    def days_left(self):
        return round((self.profile.subscription_end_date - timezone.now()).total_seconds() / 86400)

    def send(self, name, data):
        return self.client.post(reverse(name), json.dumps(data), content_type='application/json')

    def order(self, tier, duration, recurring):
        return self.send('create-order', {'plan_type': tier, 'duration': duration, 'is_recurring': recurring})

    def confirm(self, order_id, payment_id, signature=None):
        renews = order_id.startswith('sub')
        text = f'{payment_id}|{order_id}' if renews else f'{order_id}|{payment_id}'
        return self.send('verify-payment', {
            'razorpay_subscription_id' if renews else 'razorpay_order_id': order_id,
            'razorpay_payment_id': payment_id, 'razorpay_signature': signature or sign(text)})

    def hook(self, event, payment_id, order_id, end=None):
        payload = {'payment': {'entity': {'id': payment_id, 'amount': 9900, 'order_id': order_id}}}
        if order_id.startswith('sub'):
            payload['subscription'] = {'entity': {'id': order_id, 'current_end': int((timezone.now() + timedelta(days=end or 31)).timestamp()), 'notes': {}}}
        body = json.dumps({'event': event, 'payload': payload})
        return self.client.generic('POST', reverse('razorpay-webhook'), body, content_type='application/json',
                                   HTTP_X_RAZORPAY_SIGNATURE=sign(body, HOOK))

    def fresh(self):
        PaymentHistory.objects.all().delete()
        type(self.user.profile).objects.filter(user=self.user).update(
            tier='FREE', subscription_end_date=None, razorpay_subscription_id='', cancel_at_cycle_end=False)

    def test_every_plan_period_and_way_of_paying(self):
        for tier, duration, renews in itertools.product(('PLUS', 'PRO'), ('MONTHLY', 'YEARLY'), (True, False)):
            with self.subTest(tier=tier, duration=duration, renews=renews):
                self.fresh()
                order = self.order(tier, duration, renews)
                self.assertEqual(order.status_code, 200, order.content)
                url, data, options = self.sent[-1]
                price = PLAN_DETAILS[tier]['price_monthly' if duration == 'MONTHLY' else 'price_yearly']
                if renews:
                    self.assertTrue(url.endswith('/subscriptions'))
                    self.assertEqual(data['plan_id'], f'plan_{tier}_{duration}')
                else:
                    self.assertTrue(url.endswith('/orders'))
                    self.assertEqual((data['amount'], data['currency']), (int(price * 100), 'INR'))
                self.assertEqual(options['auth'], (KEY, SECRET))
                self.assertTrue(options['timeout'])
                self.assertEqual(self.confirm(order.json()['id'], 'pay_1').json(), {'success': True})
                self.assertEqual((self.profile.active_tier, self.days_left()), (tier, 30 if duration == 'MONTHLY' else 365))
                self.assertEqual(self.profile.auto_renews, renews)
                self.assertEqual(PaymentHistory.objects.get().amount, Decimal(str(price)))

    def test_someone_who_never_comes_back_from_the_upi_app_still_gets_the_plan(self):
        for event in ('order.paid', 'payment.captured'):
            with self.subTest(event):
                self.fresh()
                mail.outbox = []
                order = self.order('PRO', 'YEARLY', False).json()['id']
                self.assertEqual(self.hook(event, 'pay_1', order).status_code, 200)
                self.assertEqual((self.profile.active_tier, self.days_left()), ('PRO', 365))
                self.hook(event, 'pay_1', order)                          # delivered twice
                self.assertTrue(self.confirm(order, 'pay_1').json()['success'])       # and the page after all
                self.assertEqual((self.days_left(), len(mail.outbox)), (365, 1))

    def test_the_page_first_and_the_webhook_after_gives_the_time_once(self):
        order = self.order('PLUS', 'MONTHLY', False).json()['id']
        self.confirm(order, 'pay_1')
        self.hook('payment.captured', 'pay_1', order)
        self.assertEqual((self.days_left(), PaymentHistory.objects.count()), (30, 1))

    def test_a_subscription_reported_by_both_in_either_order(self):
        for page_first in (True, False):
            with self.subTest(page_first=page_first):
                self.fresh()
                sub = self.order('PRO', 'MONTHLY', True).json()['id']
                steps = [lambda: self.confirm(sub, 'pay_1'), lambda: self.hook('subscription.charged', 'pay_1', sub)]
                for step in steps if page_first else steps[::-1]:
                    self.assertEqual(step().status_code, 200)
                self.assertIn(self.days_left(), (30, 31))
                self.assertEqual((self.profile.active_tier, PaymentHistory.objects.count()), ('PRO', 1))
                self.hook('subscription.charged', 'pay_2', sub, end=62)
                self.assertEqual((self.days_left(), PaymentHistory.objects.count()), (62, 2))

    def test_a_captured_payment_of_a_subscription_or_a_stranger_changes_nothing(self):
        for order_id in ('order_unknown', '', None):
            body = json.dumps({'event': 'payment.captured', 'payload': {'payment': {'entity': {'id': 'pay_x', 'order_id': order_id}}}})
            r = self.client.generic('POST', reverse('razorpay-webhook'), body, content_type='application/json',
                                    HTTP_X_RAZORPAY_SIGNATURE=sign(body, HOOK))
            self.assertEqual(r.status_code, 200)
        self.assertEqual(self.profile.tier, 'FREE')

    def test_a_forged_confirmation_gives_nothing_and_the_real_one_still_counts(self):
        order = self.order('PRO', 'YEARLY', False).json()['id']
        self.assertEqual(self.confirm(order, 'pay_1', signature='0' * 64).status_code, 400)
        self.assertEqual(self.profile.tier, 'FREE')
        self.assertEqual(self.confirm(order, 'pay_1').status_code, 200)
        self.assertEqual(self.profile.active_tier, 'PRO')

    def test_a_payment_of_someone_else_cannot_be_claimed(self):
        order = self.order('PRO', 'YEARLY', False).json()['id']
        self.client.force_login(User.objects.create_user('other', 'other@example.com', 'pw'))
        self.assertEqual(self.confirm(order, 'pay_1').status_code, 404)

    def test_a_problem_at_razorpay_is_told_plainly_and_nothing_is_changed(self):
        bad = MagicMock(status_code=400, json=lambda: {'error': {'code': 'BAD_REQUEST_ERROR', 'description': 'secret detail'}})
        for problem in (dict(side_effect=requests.exceptions.ConnectionError('x')), dict(side_effect=requests.exceptions.Timeout('x')),
                        dict(side_effect=None, return_value=bad)):
            for renews in (True, False):
                self.post.configure_mock(**problem)
                r = self.order('PRO', 'YEARLY', renews)
                self.assertIn('Please try again', r.json()['error'])
                self.assertNotContains(r, 'secret detail', status_code=500)
        self.assertEqual((self.profile.tier, PaymentHistory.objects.count()), ('FREE', 0))

    def test_cancelling_then_subscribing_to_pro_keeps_the_time_and_can_be_cancelled_again(self):
        self.confirm(self.order('PLUS', 'YEARLY', True).json()['id'], 'pay_1')
        self.assertEqual(self.order('PRO', 'YEARLY', True).status_code, 400)      # never two at once
        self.assertTrue(self.send('cancel-subscription', {}).json()['success'])
        self.assertTrue(self.sent[-1][0].endswith('/cancel'))
        self.confirm(self.order('PRO', 'YEARLY', True).json()['id'], 'pay_2')
        self.assertEqual((self.profile.active_tier, self.days_left()), ('PRO', 365 + 182))
        self.assertTrue(self.profile.auto_renews)
        self.assertTrue(self.send('cancel-subscription', {}).json()['success'])
        self.assertTrue(self.profile.cancel_at_cycle_end)

"""One subscription at a time, money that goes back, cancelling for real, and the real renewal date."""
import json
from datetime import timedelta
from unittest.mock import patch

import razorpay
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from expenses.models import PaymentHistory, SubscriptionPlan, SubscriptionToStop, UserProfile
from expenses.subscription_gateway import retry_stops
from expenses.tests.test_payment_holes import Base, sign
from expenses.views.settings import delete_user_account

REFUSED = razorpay.errors.BadRequestError('This subscription cannot be cancelled in its current state')


class GatewayBase(Base):
    def setUp(self):
        super().setUp()
        for part in ('fetch', 'cancel', 'create'):
            patcher = patch(f'razorpay.resources.subscription.Subscription.{part}')
            setattr(self, part, patcher.start())
            self.addCleanup(patcher.stop)
        self.fetch.return_value = {'status': 'active'}
        self.create.side_effect = [{'id': f'sub_{n}'} for n in range(1, 9)]
        for tier, price in (('PLUS', 49), ('PRO', 99)):
            SubscriptionPlan.objects.update_or_create(tier=tier, duration='MONTHLY', defaults={
                'price': price, 'razorpay_plan_id': f'plan_{tier}', 'is_active': True})

    def checkout(self, tier='PRO'):
        answer = self.client.post(reverse('create-order'), json.dumps({'plan_type': tier, 'duration': 'MONTHLY'}), content_type='application/json')
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json()['id']

    def stopped(self):
        return [call.args[0] for call in self.cancel.call_args_list]

    def event(self, name, **payload):
        body = json.dumps({'event': name, 'payload': {k: {'entity': v} for k, v in payload.items()}})
        answer = self.client.generic('POST', reverse('razorpay-webhook'), body, content_type='application/json',
                                     HTTP_X_RAZORPAY_SIGNATURE=sign(body, 'hook'))
        self.assertEqual(answer.status_code, 200)

    def running(self, tier='PRO', sub='sub_1', payment='pay_1', days=30):
        self.row(sub, tier, status='SUCCESS', payment_id=payment)
        self.plan(tier, days, sub)


class OneSubscriptionTests(GatewayBase):
    def test_opening_the_checkout_twice_gives_the_same_subscription(self):
        self.fetch.return_value = {'status': 'created'}
        self.assertEqual((self.checkout(), self.checkout()), ('sub_1', 'sub_1'))
        self.assertEqual(self.create.call_count, 1)

    def test_paying_in_both_of_two_tabs_leaves_only_one_that_charges(self):
        first, second = self.checkout('PLUS'), self.checkout('PRO')
        self.cancel.reset_mock()
        self.paid_subscription(first, 'pay_1')
        self.assertEqual(self.stopped(), [second])
        self.cancel.reset_mock()
        self.paid_subscription(second, 'pay_2')
        self.assertEqual((self.stopped(), self.profile.razorpay_subscription_id), ([first], second))
        self.assertEqual((self.profile.tier, self.days_left()), ('PRO', 45))

    def test_the_webhook_alone_stops_the_other_one_too(self):
        first, second = self.checkout('PLUS'), self.checkout('PRO')
        self.cancel.reset_mock()
        self.webhook('subscription.charged', sub_id=first, payment_id='pay_1')
        self.assertEqual(self.stopped(), [second])

    def test_a_halted_one_is_stopped_before_a_new_one_starts(self):
        self.running()
        self.webhook('subscription.halted')
        self.assertEqual((self.profile.active_tier, self.profile.auto_renews, self.profile.razorpay_subscription_id), ('FREE', False, 'sub_1'))
        self.create.side_effect = [{'id': 'sub_new'}]
        self.assertEqual(self.checkout(), 'sub_new')
        self.assertEqual(self.stopped(), ['sub_1'])

    def test_a_halted_one_that_becomes_active_again_gives_the_plan_back_and_can_be_cancelled(self):
        self.running()
        self.webhook('subscription.halted')
        self.webhook('subscription.charged', payment_id='pay_2', start=0, end=30)
        self.assertEqual((self.profile.active_tier, self.days_left(), self.profile.auto_renews), ('PRO', 30, True))
        self.assertTrue(self.client.post(reverse('cancel-subscription')).json()['success'])


class CancellingTests(GatewayBase):
    def cancel_it(self):
        self.running()
        return self.client.post(reverse('cancel-subscription'))

    def test_a_refusal_that_mentions_cancelling_is_not_a_cancellation(self):
        self.cancel.side_effect = REFUSED
        for state in ({'status': 'active'}, {}, None):
            with self.subTest(state=state):
                PaymentHistory.objects.all().delete()
                self.fetch.return_value = state
                self.assertEqual(self.cancel_it().status_code, 400)
                self.assertFalse(self.profile.cancel_at_cycle_end)

    def test_one_that_is_over_at_razorpay_is_said_to_be_over(self):
        self.cancel.side_effect = REFUSED
        self.fetch.return_value = {'status': 'completed'}
        self.assertEqual(self.cancel_it().status_code, 200)
        self.assertTrue(self.profile.cancel_at_cycle_end)

    def test_a_halted_one_has_no_cycle_to_wait_for_and_ends_at_once(self):
        self.cancel.side_effect = [REFUSED, {}]
        self.fetch.return_value = {'status': 'halted'}
        self.assertEqual(self.cancel_it().status_code, 200)

    def test_a_deleted_account_is_stopped_later_if_it_cannot_be_now(self):
        for error in (REFUSED, ConnectionError('down')):
            with self.subTest(error=str(error)):
                self.running()
                self.cancel.side_effect = error
                delete_user_account(self.user.pk)
                self.assertEqual(list(SubscriptionToStop.objects.values_list('subscription_id', flat=True)), ['sub_1'])
                retry_stops()
                self.assertEqual(SubscriptionToStop.objects.get().attempts, 1)
                self.cancel.side_effect = None
                call_command('process_recurring_transactions', verbosity=0)
                self.assertFalse(SubscriptionToStop.objects.exists())
                self._again()

    def _again(self):
        from django.contrib.auth.models import User
        PaymentHistory.objects.all().delete()
        self.user = User.objects.create_user('buyer', email='buyer@example.com', password='x')

    def test_a_charge_for_an_account_that_is_gone_stops_the_subscription(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.webhook('subscription.charged', sub_id='sub_gone', payment_id='pay_gone')
        self.assertEqual(self.stopped(), ['sub_gone'])


class MoneyGoesBackTests(GatewayBase):
    def refund(self, payment_id='pay_1', part=None):
        self.event('refund.processed', refund={'payment_id': payment_id},
                   payment={'id': payment_id, 'amount': 9900, 'amount_refunded': part or 9900, 'refund_status': 'partial' if part else 'full'})

    def test_a_full_refund_ends_the_plan_and_the_subscription(self):
        self.running()
        self.refund()
        self.assertEqual((self.profile.active_tier, self.profile.razorpay_subscription_id, self.stopped()), ('FREE', None, ['sub_1']))
        self.assertEqual(PaymentHistory.objects.get().status, 'REFUNDED')
        self.assertContains(self.client.get(reverse('payment-history')), 'Refunded')

    def test_part_of_the_money_back_leaves_the_plan(self):
        self.running()
        self.refund(part=100)
        self.assertEqual((self.profile.active_tier, self.stopped()), ('PRO', []))

    def test_what_other_payments_bought_stays_and_it_counts_once(self):
        self.row('order_1', 'PLUS', 'MONTHLY', status='SUCCESS', payment_id='pay_0', days_ago=1)
        self.row('order_2', 'PRO', 'MONTHLY', status='SUCCESS', payment_id='pay_1')
        self.plan('PRO', 45)                                    # (a month of Pro, and the month of Plus as half of one)
        for _again in range(2):
            self.refund()
            self.assertEqual((self.profile.active_tier, self.days_left()), ('PLUS', 30))

    def test_a_dispute_that_was_lost_is_the_same_as_a_refund(self):
        self.running()
        self.event('payment.dispute.lost', dispute={'id': 'disp_1', 'payment_id': 'pay_1'}, payment={'id': 'pay_1', 'amount': 9900})
        self.assertEqual((self.profile.active_tier, self.stopped()), ('FREE', ['sub_1']))

    def test_a_refund_for_somebody_who_left_or_a_payment_we_do_not_know_changes_nothing(self):
        self.refund('pay_unknown')
        self.assertEqual(self.stopped(), [])


class RealRenewalDateTests(GatewayBase):
    def test_the_date_razorpay_says_is_used_when_the_browser_was_first(self):
        self.row('sub_1', 'PRO')
        UserProfile.objects.filter(user=self.user).update(razorpay_subscription_id='sub_1')
        self.paid_subscription('sub_1', 'pay_1')
        self.assertEqual(self.days_left(), 30)
        for _again in range(2):
            self.webhook('subscription.charged', payment_id='pay_1', end=31)
            self.assertEqual(self.days_left(), 31)

    def test_time_bought_before_is_not_cut_to_that_date(self):
        self.row('order_1', 'PRO', 'YEARLY', status='SUCCESS', payment_id='pay_0', days_ago=2)
        self.row('sub_1', 'PRO')
        self.plan('PRO', 300)
        self.paid_subscription('sub_1', 'pay_1')
        self.webhook('subscription.charged', payment_id='pay_1', end=31)
        self.assertEqual(self.days_left(), 330)

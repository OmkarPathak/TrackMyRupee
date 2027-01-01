"""One subscription at a time, money that goes back, cancelling for real, and the real renewal date."""
import json
from datetime import timedelta
from unittest.mock import patch

import razorpay
from django.contrib.auth.models import User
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


class HaltedTests(GatewayBase):
    """Its payments kept failing and Razorpay stopped trying, but it can start again: until it is cancelled it can still charge."""

    def halted(self, lifetime=False, apart=True):
        self.running('PLUS')
        if apart:
            self.row('order_1', 'PRO', 'LIFETIME' if lifetime else 'YEARLY', status='SUCCESS', payment_id='pay_apart')
            self.plan('PRO', 200, 'sub_1')
        if lifetime:
            UserProfile.objects.filter(user=self.user).update(is_lifetime=True)
        self.webhook('subscription.halted')

    def pages(self):
        return [self.client.get(reverse(name)) for name in ('payment-history', 'settings-home')]

    def test_it_is_not_called_cancelled_and_can_be_cancelled(self):
        for name, how in (('one-time', {}), ('lifetime', {'lifetime': True}), ('on Free now', {'apart': False})):
            with self.subTest(name):
                PaymentHistory.objects.all().delete()
                UserProfile.objects.filter(user=self.user).update(is_lifetime=False, cancel_at_cycle_end=False)
                self.halted(**how)
                self.assertFalse(self.profile.auto_renews)
                billing, settings_page = self.pages()
                self.assertContains(billing, 'id="cancelSubscriptionBtn"')
                self.assertContains(settings_page, 'data-bs-target="#cancelSubscriptionModal"')
                self.assertNotContains(settings_page, '>Cancelled<')
                tier = self.profile.active_tier
                self.cancel.reset_mock()
                self.assertTrue(self.client.post(reverse('cancel-subscription')).json()['success'])
                self.assertEqual(self.stopped(), ['sub_1'])
                self.assertEqual(self.profile.active_tier, tier)                       # what was bought apart from it stays
                billing, settings_page = self.pages()
                self.assertNotContains(billing, 'id="cancelSubscriptionBtn"')
                self.assertNotContains(settings_page, 'data-bs-target="#cancelSubscriptionModal"')

    def test_it_can_be_cancelled_however_long_ago_it_last_charged(self):
        self.halted()
        PaymentHistory.objects.filter(order_id='sub_1').update(created_at=timezone.now() - timedelta(days=90))
        self.assertContains(self.pages()[0], 'id="cancelSubscriptionBtn"')

    def test_one_that_could_not_be_stopped_is_not_said_to_be(self):
        self.halted()
        self.cancel.side_effect = ConnectionError('down')
        self.assertFalse(self.client.post(reverse('cancel-subscription')).json().get('success', False))
        self.assertContains(self.pages()[0], 'id="cancelSubscriptionBtn"')

    def test_the_admin_finds_those_that_were_kept_as_cancelled(self):
        """A halted one was kept as cancelled for a while. Razorpay is asked about each, and only asked."""
        from expenses import subscription_gateway
        boss = User.objects.create_superuser('boss', 'boss@example.com', 'x')
        says = {'sub_1': 'halted', 'sub_2': 'cancelled', 'sub_3': 'active', 'sub_4': '', 'sub_5': 'halted'}
        self.running()
        for n, (sub, _said) in enumerate(says.items()):
            user = self.user if n == 0 else User.objects.create_user(f'payer{n}', password='x')
            UserProfile.objects.filter(user=user).update(razorpay_subscription_id=sub, cancel_at_cycle_end=sub != 'sub_5')
        self.client.force_login(boss)
        self.cancel.reset_mock()
        with patch.object(subscription_gateway, 'subscription_status', side_effect=lambda sub: says[sub]) as asked:
            page = self.client.post(reverse('admin:expenses_userprofile_changelist'), {
                'action': 'check_with_razorpay', '_selected_action': list(UserProfile.objects.values_list('pk', flat=True))}, follow=True)
        self.assertEqual(asked.call_count, 4)                                   # (not one that is not cancelled)
        self.assertEqual(list(UserProfile.objects.filter(subscription_halted=True).values_list('razorpay_subscription_id', 'cancel_at_cycle_end')),
                         [('sub_1', False)])
        self.assertEqual(UserProfile.objects.filter(cancel_at_cycle_end=True).count(), 3)
        self.cancel.assert_not_called()
        for words in ('Halted at Razorpay', 'Over at Razorpay', 'Not over at Razorpay yet', 'Razorpay did not answer'):
            self.assertContains(page, words)
        self.client.force_login(self.user)
        self.assertContains(self.pages()[0], 'id="cancelSubscriptionBtn"')

    def test_one_they_had_cancelled_already_is_stopped_for_good(self):
        self.running()
        UserProfile.objects.filter(user=self.user).update(cancel_at_cycle_end=True)
        with self.captureOnCommitCallbacks(execute=True):
            self.webhook('subscription.halted')
        self.assertEqual((self.stopped(), self.profile.razorpay_subscription_id, self.profile.subscription_halted), (['sub_1'], None, False))

    def test_charging_again_makes_it_an_ordinary_one(self):
        self.halted()
        self.webhook('subscription.charged', payment_id='pay_2')
        self.assertTrue(self.profile.auto_renews)
        self.assertContains(self.pages()[0], 'Auto-Renewing')

    def test_a_plan_that_will_end_is_still_warned_of(self):
        from expenses.management.commands.send_notifications import Command
        self.halted()
        UserProfile.objects.filter(user=self.user).update(subscription_end_date=timezone.now() + timedelta(days=2))
        command = Command()
        command.today = timezone.localdate()
        with patch.object(Command, '_deliver') as deliver:
            command._process_subscription_reminders(self.profile)
        self.assertEqual(deliver.call_count, 1)


class NoGapTests(GatewayBase):
    def test_a_monthly_plus_with_a_little_pro_left_lasts_until_its_next_charge(self):
        self.row('order_1', 'PRO', 'MONTHLY', status='SUCCESS', payment_id='pay_pro', days_ago=27)
        self.plan('PRO', 3)
        self.row('sub_1')
        self.paid_subscription('sub_1', 'pay_1')
        self.assertEqual(self.profile.tier, 'PLUS')
        self.assertGreaterEqual(self.days_left(), 30)
        self.webhook('subscription.charged', payment_id='pay_1')
        self.assertGreaterEqual(self.days_left(), 30)

    def test_the_same_when_only_the_webhook_tells_of_it_and_at_a_renewal(self):
        self.row('order_1', 'PRO', 'MONTHLY', status='SUCCESS', payment_id='pay_pro', days_ago=27)
        self.plan('PRO', 3)
        self.row('sub_1')
        self.webhook('subscription.charged', payment_id='pay_1')
        self.assertEqual(self.profile.active_tier, 'PLUS')
        self.assertGreaterEqual(self.days_left(), 30)
        self.plan('PRO', 4, 'sub_1')
        self.webhook('subscription.charged', payment_id='pay_2')
        self.assertEqual(self.profile.active_tier, 'PLUS')
        self.assertGreaterEqual(self.days_left(), 30)


class ManyToStopTests(GatewayBase):
    def test_ones_that_never_stop_do_not_keep_newer_ones_waiting(self):
        for n in range(60):
            SubscriptionToStop.objects.create(subscription_id=f'sub_dead_{n}')
        SubscriptionToStop.objects.create(subscription_id='sub_new')
        self.fetch.return_value = {}

        def cancel(sub_id, *args, **kwargs):
            if sub_id != 'sub_new':
                raise REFUSED
        self.cancel.side_effect = cancel
        for _day in range(2):
            retry_stops()
        self.assertFalse(SubscriptionToStop.objects.filter(subscription_id='sub_new').exists())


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

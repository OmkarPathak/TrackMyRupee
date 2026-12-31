"""Audit of checkout: what a payment buys, what it cannot be made to buy, and that it is applied once."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from expenses.models import PaymentHistory, SubscriptionPlan

RZP = dict(RAZORPAY_KEY_ID='k', RAZORPAY_KEY_SECRET='s')


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', **RZP)
class CheckoutBase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='buyer', email='buyer@example.com', password='pw')
        self.client.force_login(self.user)

    @property
    def profile(self):
        self.user.profile.refresh_from_db()
        return self.user.profile

    def order(self, plan='PLUS', duration='YEARLY', recurring=False):
        with patch('expenses.views_payment.razorpay.Client') as client:
            client.return_value.order.create.return_value = {'id': f'order_{PaymentHistory.objects.count() + 1}'}
            client.return_value.subscription.create.return_value = {'id': f'sub_{PaymentHistory.objects.count() + 1}'}
            return self.client.post(reverse('create-order'), json.dumps(
                {'plan_type': plan, 'duration': duration, 'is_recurring': recurring}), content_type='application/json')

    def verify(self, order_id, payment_id=None, subscription=False):
        key = 'razorpay_subscription_id' if subscription else 'razorpay_order_id'
        with patch('expenses.views_payment.razorpay.Client'):
            return self.client.post(reverse('verify-payment'), json.dumps({
                key: order_id, 'razorpay_payment_id': payment_id or f'pay_{order_id}', 'razorpay_signature': 'x'}),
                content_type='application/json')

    def buy(self, plan='PLUS', duration='YEARLY'):
        resp = self.order(plan, duration)
        self.assertEqual(resp.status_code, 200, resp.content)
        return self.verify(resp.json()['id'])


class WhatAPaymentBuysTests(CheckoutBase):
    def test_a_yearly_payment_gives_a_year_from_now(self):
        self.buy('PLUS', 'YEARLY')
        end = self.profile.subscription_end_date
        self.assertEqual(self.profile.tier, 'PLUS')
        self.assertAlmostEqual((end - timezone.now()).days, 365, delta=1)

    def test_a_monthly_payment_gives_thirty_days(self):
        self.buy('PRO', 'MONTHLY')
        self.assertAlmostEqual((self.profile.subscription_end_date - timezone.now()).days, 30, delta=1)

    def test_paying_during_the_free_trial_gives_the_full_paid_period_not_the_trial_days_left(self):
        self.client.post(reverse('start-trial'))
        self.assertAlmostEqual((self.profile.subscription_end_date - timezone.now()).days, 7, delta=1)
        self.buy('PLUS', 'YEARLY')
        self.assertAlmostEqual((self.profile.subscription_end_date - timezone.now()).days, 365, delta=1)

    def test_paying_again_while_a_paid_plan_is_active_adds_to_it_instead_of_being_lost(self):
        self.buy('PLUS', 'YEARLY')
        first_end = self.profile.subscription_end_date
        self.buy('PLUS', 'YEARLY')
        self.assertAlmostEqual((self.profile.subscription_end_date - first_end).days, 365, delta=1)

    def test_upgrading_tier_mid_term_switches_tier_and_keeps_the_time_already_paid_for(self):
        self.buy('PLUS', 'YEARLY')
        self.buy('PRO', 'MONTHLY')
        self.assertEqual(self.profile.tier, 'PRO')
        # The year of Plus counts for what it cost: half a year of Pro
        self.assertAlmostEqual((self.profile.subscription_end_date - timezone.now()).days, 30 + 182, delta=1)

    def test_buying_plus_with_pro_time_left_stays_on_pro(self):
        self.buy('PRO', 'MONTHLY')
        self.buy('PLUS', 'YEARLY')
        self.assertEqual(self.profile.tier, 'PRO')
        self.assertAlmostEqual((self.profile.subscription_end_date - timezone.now()).days, 30 + 182, delta=1)

    def test_an_expired_plan_restarts_from_now(self):
        self.user.profile.tier = 'PLUS'
        self.user.profile.subscription_end_date = timezone.now() - timedelta(days=40)
        self.user.profile.save()
        PaymentHistory.objects.create(user=self.user, order_id='old', payment_id='p', amount=49, tier='PLUS',
                                      duration='MONTHLY', status='SUCCESS')
        self.buy('PLUS', 'MONTHLY')
        self.assertAlmostEqual((self.profile.subscription_end_date - timezone.now()).days, 30, delta=1)


class WhatCannotBeBoughtTests(CheckoutBase):
    def test_lifetime_is_not_for_sale_through_checkout(self):
        resp = self.order('PRO', 'LIFETIME')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(PaymentHistory.objects.count(), 0)

    def test_the_free_plan_cannot_be_ordered(self):
        self.assertEqual(self.order('FREE', 'YEARLY').status_code, 400)
        self.assertEqual(self.order('GOLD', 'YEARLY').status_code, 400)
        self.assertEqual(PaymentHistory.objects.count(), 0)

    def test_the_order_amount_comes_from_the_server_price_list_not_the_browser(self):
        from finance_tracker.plans import PLAN_DETAILS
        with patch('expenses.views_payment.razorpay.Client') as client:
            client.return_value.order.create.return_value = {'id': 'order_x'}
            self.client.post(reverse('create-order'), json.dumps(
                {'plan_type': 'PLUS', 'duration': 'MONTHLY', 'is_recurring': False, 'amount': 1}),
                content_type='application/json')
            sent = client.return_value.order.create.call_args.kwargs['data']
        self.assertEqual(sent['amount'], PLAN_DETAILS['PLUS']['price_monthly'] * 100)
        self.assertEqual(PaymentHistory.objects.get().tier, 'PLUS')

    def test_the_tier_activated_is_the_one_ordered_not_one_named_at_verification(self):
        resp = self.order('PLUS', 'MONTHLY')
        with patch('expenses.views_payment.razorpay.Client'):
            self.client.post(reverse('verify-payment'), json.dumps({
                'razorpay_order_id': resp.json()['id'], 'razorpay_payment_id': 'p', 'razorpay_signature': 'x',
                'plan_type': 'PRO'}), content_type='application/json')
        self.assertEqual(self.profile.tier, 'PLUS')

    def test_a_failed_signature_activates_nothing(self):
        import razorpay
        resp = self.order('PRO', 'YEARLY')
        with patch('expenses.views_payment.razorpay.Client') as client:
            client.return_value.utility.verify_payment_signature.side_effect = razorpay.errors.SignatureVerificationError('bad')
            r = self.client.post(reverse('verify-payment'), json.dumps({
                'razorpay_order_id': resp.json()['id'], 'razorpay_payment_id': 'p', 'razorpay_signature': 'x'}),
                content_type='application/json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.profile.tier, 'FREE')
        self.assertEqual(PaymentHistory.objects.get().status, 'FAILED')

    def test_verifying_twice_applies_the_payment_once(self):
        resp = self.order('PLUS', 'MONTHLY')
        self.verify(resp.json()['id'])
        end = self.profile.subscription_end_date
        self.verify(resp.json()['id'])
        self.assertEqual(self.profile.subscription_end_date, end)

    def test_anonymous_users_cannot_order_or_verify(self):
        self.client.logout()
        self.assertEqual(self.client.post(reverse('create-order'), '{}', content_type='application/json').status_code, 302)
        self.assertEqual(self.client.post(reverse('verify-payment'), '{}', content_type='application/json').status_code, 302)


class WebhookTests(CheckoutBase):
    def post(self, event, sub_id='sub_w', payment_id='pay_w', amount=4900, signature_ok=True):
        end = int((timezone.now() + timedelta(days=30)).timestamp())
        payload = {'event': event, 'payload': {
            'subscription': {'entity': {'id': sub_id, 'current_end': end}},
            'payment': {'entity': {'id': payment_id, 'amount': amount}}}}
        with patch('expenses.views_payment.razorpay.Client') as client, self.settings(RAZORPAY_WEBHOOK_SECRET='w'):
            if not signature_ok:
                import razorpay
                client.return_value.utility.verify_webhook_signature.side_effect = razorpay.errors.SignatureVerificationError('bad')
            return self.client.post(reverse('razorpay-webhook'), json.dumps(payload),
                                    content_type='application/json', HTTP_X_RAZORPAY_SIGNATURE='sig')

    def subscribed(self, tier='PLUS'):
        p = self.user.profile
        p.tier, p.razorpay_subscription_id = tier, 'sub_w'
        p.subscription_end_date = timezone.now() + timedelta(days=10)
        p.save()
        PaymentHistory.objects.create(user=self.user, order_id='sub_w', payment_id='pay_0', amount=49, tier=tier,
                                      duration='MONTHLY', status='SUCCESS')

    def test_a_forged_webhook_changes_nothing(self):
        self.subscribed()
        before = self.profile.subscription_end_date
        self.assertEqual(self.post('subscription.charged', signature_ok=False).status_code, 400)
        self.assertEqual(self.profile.subscription_end_date, before)
        self.assertEqual(PaymentHistory.objects.count(), 1)

    def test_a_webhook_with_no_secret_configured_is_refused(self):
        with patch('expenses.views_payment.razorpay.Client'), self.settings(RAZORPAY_WEBHOOK_SECRET=''):
            r = self.client.post(reverse('razorpay-webhook'), '{}', content_type='application/json')
        self.assertEqual(r.status_code, 400)

    def test_a_renewal_extends_the_plan_and_is_logged_once_even_if_delivered_twice(self):
        self.subscribed()
        self.post('subscription.charged', payment_id='pay_renew')
        self.post('subscription.charged', payment_id='pay_renew')
        self.assertAlmostEqual((self.profile.subscription_end_date - timezone.now()).days, 30, delta=1)
        self.assertEqual(PaymentHistory.objects.filter(payment_id='pay_renew').count(), 1)

    def test_a_renewal_resets_the_expiry_reminder(self):
        self.subscribed()
        UserProfile = type(self.user.profile)
        UserProfile.objects.filter(user=self.user).update(expiry_reminder_sent=True)
        self.post('subscription.charged', payment_id='pay_renew2')
        self.assertFalse(self.profile.expiry_reminder_sent)

    def test_repeated_payment_failure_ends_access_immediately(self):
        self.subscribed('PRO')
        self.post('subscription.halted')
        self.assertEqual(self.profile.active_tier, 'FREE')
        self.assertEqual(self.profile.tier, 'FREE')

    def test_all_billing_cycles_used_downgrades(self):
        self.subscribed('PRO')
        self.post('subscription.completed')
        self.assertEqual(self.profile.tier, 'FREE')

    def test_a_cancellation_keeps_access_until_the_paid_period_ends(self):
        self.subscribed('PLUS')
        self.post('subscription.cancelled')
        self.assertEqual(self.profile.active_tier, 'PLUS')

    def test_a_retry_in_progress_changes_nothing(self):
        self.subscribed('PLUS')
        before = self.profile.subscription_end_date
        self.assertEqual(self.post('subscription.pending').status_code, 200)
        self.assertEqual(self.profile.subscription_end_date, before)

    def test_a_charge_for_an_unknown_subscription_is_acknowledged_without_activating_anyone(self):
        self.assertEqual(self.post('subscription.charged', sub_id='sub_unknown').status_code, 200)
        self.assertEqual(PaymentHistory.objects.count(), 0)
        self.assertEqual(self.profile.tier, 'FREE')

    def test_moving_to_a_renewing_plan_keeps_the_time_already_paid_for(self):
        p = self.user.profile
        p.tier, p.subscription_end_date, p.razorpay_subscription_id, p.cancel_at_cycle_end = 'PLUS', timezone.now() + timedelta(days=100), 'sub_w', True
        p.save()
        PaymentHistory.objects.create(user=self.user, order_id='order_old', payment_id='pay_old', amount=499, tier='PLUS', status='SUCCESS')
        PaymentHistory.objects.create(user=self.user, order_id='sub_w', amount=99, tier='PRO', duration='MONTHLY', status='PENDING')
        self.post('subscription.charged', payment_id='pay_first')
        self.assertEqual(self.profile.tier, 'PRO')
        self.assertAlmostEqual((self.profile.subscription_end_date - timezone.now()).days, 30 + 50, delta=1)     # (100 days of Plus are 50 of Pro)
        self.assertFalse(self.profile.cancel_at_cycle_end)      # so the new one can be cancelled
        self.assertTrue(self.profile.auto_renews)

    def test_a_plus_renewal_does_not_take_away_pro_that_is_paid_for(self):
        self.subscribed('PLUS')
        PaymentHistory.objects.create(user=self.user, order_id='order_pro', payment_id='pay_pro', amount=999, tier='PRO', status='SUCCESS')
        p = self.profile
        p.tier, p.subscription_end_date = 'PRO', timezone.now() + timedelta(days=375)
        p.save()
        self.post('subscription.charged', payment_id='pay_plus_again')
        self.assertEqual(self.profile.tier, 'PRO')
        self.assertAlmostEqual((self.profile.subscription_end_date - timezone.now()).days, 390, delta=1)     # (the month of Plus just paid adds half a month)

    def test_subscribing_to_plus_during_the_trial_gives_plus_for_the_time_paid(self):
        self.client.post(reverse('start-trial'))
        PaymentHistory.objects.create(user=self.user, order_id='sub_w', amount=49, tier='PLUS', duration='MONTHLY', status='PENDING')
        self.post('subscription.charged', payment_id='pay_first')
        self.assertEqual(self.profile.tier, 'PLUS')
        self.assertAlmostEqual((self.profile.subscription_end_date - timezone.now()).days, 30, delta=1)

    def test_an_unhandled_event_is_acknowledged(self):
        self.assertEqual(self.post('payment.authorized').status_code, 200)

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(reverse('razorpay-webhook')).status_code, 405)


class ExpiryTests(CheckoutBase):
    def set_plan(self, tier, end, lifetime=False):
        p = self.user.profile
        p.tier, p.subscription_end_date, p.is_lifetime = tier, end, lifetime
        p.save()

    def test_a_plan_past_its_end_date_behaves_as_free_at_once(self):
        self.set_plan('PRO', timezone.now() - timedelta(minutes=1))
        p = self.profile
        self.assertEqual(p.active_tier, 'FREE')
        self.assertTrue(p.subscription_expired)
        self.assertFalse(p.can_track_loans)

    def test_an_active_plan_has_its_features(self):
        self.set_plan('PLUS', timezone.now() + timedelta(days=1))
        p = self.profile
        self.assertEqual(p.active_tier, 'PLUS')
        self.assertTrue(p.can_track_loans)
        self.assertFalse(p.subscription_expired)

    def test_lifetime_never_expires(self):
        self.set_plan('PRO', timezone.now() - timedelta(days=900), lifetime=True)
        self.assertEqual(self.profile.active_tier, 'PRO')

    def test_trial_is_offered_once_and_only_to_free_accounts(self):
        self.assertTrue(self.profile.can_start_trial)
        self.assertEqual(self.client.post(reverse('start-trial')).status_code, 200)
        self.assertEqual(self.profile.active_tier, 'PRO')
        end = self.profile.subscription_end_date
        self.assertEqual(self.client.post(reverse('start-trial')).status_code, 200)  # sent again because the answer was lost: the same seven days
        self.assertEqual(self.profile.subscription_end_date, end)
        self.set_plan('PRO', end - timedelta(days=1))
        self.assertEqual(self.client.post(reverse('start-trial')).status_code, 400)
        self.set_plan('FREE', None)
        self.assertEqual(self.client.post(reverse('start-trial')).status_code, 400)  # already used

    def test_the_pricing_page_defines_the_function_its_trial_button_calls(self):
        # pricing.html sits on marketing_base.html, which has none of base.html's scripts
        page = self.client.get(reverse('pricing'))
        self.assertContains(page, 'onclick="startTrial()"')
        self.assertContains(page, 'window.startTrial = function')

    def test_a_paying_user_cannot_start_a_trial(self):
        self.set_plan('PLUS', timezone.now() + timedelta(days=30))
        self.assertEqual(self.client.post(reverse('start-trial')).status_code, 400)


class FeatureGatingTests(CheckoutBase):
    def tier(self, tier):
        p = self.user.profile
        p.tier, p.subscription_end_date = tier, (timezone.now() + timedelta(days=30) if tier != 'FREE' else None)
        p.save()

    def test_exporting_your_own_data_is_open_to_every_plan(self):
        for tier in ('FREE', 'PLUS', 'PRO'):
            self.tier(tier)
            self.assertEqual(self.client.get(reverse('export-expenses')).status_code, 200, tier)
            self.assertEqual(self.client.get(reverse('export-data')).status_code, 200, tier)
            r = self.client.post(reverse('export-data'), {'entities': ['expenses']})
            self.assertEqual(r.status_code, 200, tier)
            self.assertIn('attachment', r['Content-Disposition'], tier)

    def test_year_in_review_is_paid_only(self):
        self.assertRedirects(self.client.get(reverse('year_in_review', args=[2025])), reverse('pricing'),
                             fetch_redirect_response=False)
        self.tier('PLUS')
        # (this year: a year before anything was tracked now goes to the nearest year that makes sense)
        from django.utils import timezone
        self.assertEqual(self.client.get(reverse('year_in_review', args=[timezone.localdate().year])).status_code, 200)

    def test_net_worth_history_is_limited_by_plan(self):
        from finance_tracker.plans import get_limit
        for tier, months in (('FREE', 2), ('PLUS', 6)):
            self.tier(tier)
            self.assertEqual(self.profile.net_worth_history_limit, months)
        self.tier('PRO')
        self.assertEqual(self.profile.net_worth_history_limit, -1)
        self.assertEqual(get_limit('FREE', 'net_worth_history'), 2)

    def test_the_inline_category_creator_stops_at_the_plan_limit(self):
        from expenses.models import Category
        from finance_tracker.plans import get_limit
        limit = get_limit('FREE', 'budget_categories')
        existing = Category.objects.filter(user=self.user).count()
        for i in range(limit - existing):
            Category.objects.create(user=self.user, name=f'C{i}')
        r = self.client.post(reverse('category-create-ajax'), json.dumps({'name': 'One too many'}),
                             content_type='application/json')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Category.objects.filter(user=self.user, name='One too many').exists())
        self.tier('PLUS')
        r = self.client.post(reverse('category-create-ajax'), json.dumps({'name': 'One too many'}),
                             content_type='application/json')
        self.assertTrue(r.json()['success'])


class PlanTableTests(TestCase):
    """The price list and limits are one table; the rest of the app and the emails read it."""

    def test_each_higher_plan_is_at_least_as_generous_as_the_one_below(self):
        from finance_tracker.plans import PLAN_DETAILS
        def rank(v):
            return float('inf') if v == -1 else v
        for key in ('accounts', 'loans', 'recurring_transactions', 'budget_categories', 'savings_goals',
                    'expenses_per_month', 'net_worth_history'):
            values = [rank(PLAN_DETAILS[t]['limits'][key]) for t in ('FREE', 'PLUS', 'PRO')]
            self.assertEqual(values, sorted(values), key)

    def test_a_year_costs_less_than_twelve_months_and_pro_more_than_plus(self):
        from finance_tracker.plans import PLAN_DETAILS
        for tier in ('PLUS', 'PRO'):
            self.assertLess(PLAN_DETAILS[tier]['price_yearly'], PLAN_DETAILS[tier]['price_monthly'] * 12)
        self.assertGreater(PLAN_DETAILS['PRO']['price_monthly'], PLAN_DETAILS['PLUS']['price_monthly'])
        self.assertGreater(PLAN_DETAILS['PRO']['price_yearly'], PLAN_DETAILS['PLUS']['price_yearly'])

    def test_unknown_tiers_get_the_free_limits(self):
        from finance_tracker.plans import get_limit
        self.assertEqual(get_limit('NOPE', 'accounts'), get_limit('FREE', 'accounts'))


class SecondSubscriptionTests(CheckoutBase):
    def setUp(self):
        super().setUp()
        for tier, duration, price in (('PLUS', 'MONTHLY', 49), ('PRO', 'MONTHLY', 99)):
            SubscriptionPlan.objects.create(tier=tier, duration=duration, name=f'{tier} {duration}', price=price,
                                            razorpay_plan_id=f'plan_{tier}_{duration}')

    def start_subscription(self, tier='PLUS'):
        resp = self.order(tier, 'MONTHLY', recurring=True)
        self.assertEqual(resp.json()['type'], 'SUBSCRIPTION', resp.content)
        return self.verify(resp.json()['id'], subscription=True)

    def test_an_active_subscription_blocks_starting_another_that_would_bill_twice(self):
        self.start_subscription('PLUS')
        r = self.order('PRO', 'MONTHLY', recurring=True)
        self.assertEqual(r.status_code, 400)
        self.assertIn('Cancel', r.json()['error'])
        self.assertEqual(PaymentHistory.objects.count(), 1)

    def test_a_one_time_payment_is_still_possible_while_subscribed(self):
        self.start_subscription('PLUS')
        self.assertEqual(self.order('PRO', 'MONTHLY', recurring=False).status_code, 200)

    def test_after_cancelling_a_new_subscription_can_be_started(self):
        self.start_subscription('PLUS')
        type(self.user.profile).objects.filter(user=self.user).update(cancel_at_cycle_end=True)
        self.assertEqual(self.order('PRO', 'MONTHLY', recurring=True).status_code, 200)


class PriceConsistencyTests(TestCase):
    """The prices written into pages must be the prices charged (PLAN_DETAILS)."""

    def test_price_text_on_the_pricing_and_landing_pages_matches_the_price_list(self):
        from finance_tracker.plans import PLAN_DETAILS
        expected = [f"₹{PLAN_DETAILS['PLUS']['price_monthly']}/mo", f"₹{PLAN_DETAILS['PLUS']['price_yearly']}/yr",
                    f"₹{PLAN_DETAILS['PRO']['price_monthly']}/mo", f"₹{PLAN_DETAILS['PRO']['price_yearly']}/yr"]
        pages = {'the home page': self.client.get(reverse('landing')).content.decode(),
                 'the pricing page': self.client.get(reverse('pricing')).content.decode()}
        for name, text in pages.items():
            for price in expected:
                self.assertIn(price, text, f'{name} does not mention {price}')
            self.assertNotIn('9999999999', text)

    def test_the_yearly_saving_is_not_overstated(self):
        from finance_tracker.plans import PLAN_DETAILS, yearly_saving
        for tier in ('PLUS', 'PRO'):
            plan = PLAN_DETAILS[tier]
            self.assertLessEqual(plan['price_yearly'], plan['price_monthly'] * 12 * (100 - yearly_saving()) / 100)
        for page in ('pricing', 'landing'):
            self.assertContains(self.client.get(reverse(page)), f'Save {yearly_saving()}%')


class PricingPageTests(CheckoutBase):
    def page(self):
        return self.client.get(reverse('pricing'))

    def test_someone_on_the_free_trial_can_pay_for_pro(self):
        self.assertContains(self.page(), '7 days free, no card needed')
        self.client.post(reverse('start-trial'))
        page = self.page()
        self.assertContains(page, "startPayment('PRO', this)")
        self.assertContains(page, 'Your free trial ends on')
        PaymentHistory.objects.create(user=self.user, order_id='o1', amount=999, tier='PRO', status='SUCCESS')
        self.assertNotContains(self.page(), "Your free trial ends on")

    def plan(self, tier, days, paid='order_1', sub='', cancelled=False, lifetime=False):
        p = self.user.profile
        p.tier, p.is_lifetime, p.cancel_at_cycle_end, p.razorpay_subscription_id = tier, lifetime, cancelled, sub
        p.subscription_end_date = timezone.now() + timedelta(days=days) if days is not None else None
        p.save()
        PaymentHistory.objects.all().delete()
        if paid:
            PaymentHistory.objects.create(user=self.user, order_id=paid, payment_id='p0', amount=1, tier=tier, status='SUCCESS')

    def test_every_kind_of_plan_gets_the_button_that_helps(self):
        PLUS, PRO, MORE = "startPayment('PLUS', this)", "startPayment('PRO', this)", 'btn-emerald rounded-pill fw-bold py-2-5 px-4 shadow-sm btn-add-time'
        for name, args, plus, pro, more, text in (
            ('paid once for Pro', dict(tier='PRO', days=90), False, True, True, 'Ends on'),
            ('cancelled Pro', dict(tier='PRO', days=90, paid='sub_1', sub='sub_1', cancelled=True), False, True, True, 'Ends on'),
            ('Pro that renews', dict(tier='PRO', days=90, paid='sub_1', sub='sub_1'), False, False, False, 'Renews on'),
            ('Pro for life', dict(tier='PRO', days=None, lifetime=True), False, False, False, 'Current Plan'),
            ('Pro that was given', dict(tier='PRO', days=90, paid=''), False, False, False, 'Ends on'),
            ('Pro that was given, last week', dict(tier='PRO', days=5, paid=''), False, True, True, 'Ends on'),
            ('paid once for Plus', dict(tier='PLUS', days=90), True, True, True, 'Ends on'),
            ('Plus that renews', dict(tier='PLUS', days=90, paid='sub_1', sub='sub_1'), False, False, False, 'Go to my subscription'),
            ('Pro that has ended', dict(tier='PRO', days=-2), True, True, False, 'Subscribe to Pro'),
        ):
            with self.subTest(name):
                self.plan(**args)
                page = self.page().content.decode()
                self.assertEqual((PLUS in page, PRO in page, MORE in page), (plus, pro, more))
                self.assertIn(text, page)

    def test_every_plan_reads_the_same_date_on_the_payments_page(self):
        self.plan('PRO', 90)
        self.assertContains(self.client.get(reverse('payment-history')), 'Access expires on')
        self.plan('PRO', 90, paid='sub_1', sub='sub_1')
        self.assertContains(self.client.get(reverse('payment-history')), 'Next billing date')

    def test_connecting_an_assistant_is_named_only_when_all_of_pro_can(self):
        for on, some, named in ((True, (), True), (True, (1,), False), (False, (), False)):
            with self.settings(MCP_ENABLED=on, MCP_ALLOWED_USER_IDS=some):
                self.assertEqual('Connect Claude or ChatGPT' in self.page().content.decode(), named)

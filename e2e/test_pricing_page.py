"""The pricing page: the monthly and yearly switch from a keyboard, readable buttons in both themes, the way back on a
phone, and paying from start to finish, with Razorpay's window replaced by one that pays at once."""
from datetime import timedelta
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from expenses.models import PaymentHistory, SubscriptionPlan

from .base import E2ETestCase, make_user

CONTRAST = """() => {
  const rgb = s => s.match(/[\\d.]+/g).slice(0, 3).map(Number);
  const lum = c => { const v = c.map(x => { x /= 255; return x <= .03928 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4; }); return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]; };
  return [...document.querySelectorAll('.btn-emerald, .badge-most-popular, .billing-pill-option.active')].map(e => {
    const s = getComputedStyle(e), a = lum(rgb(s.color)), b = lum(rgb(s.backgroundColor));
    return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
  });
}"""


class PricingPageTests(E2ETestCase):
    def free_user(self):
        user = make_user('pricing-free')
        user.profile.tier = 'FREE'
        user.profile.save()
        return user

    def test_the_switch_works_from_a_keyboard(self):
        page = self.new_page()
        self.open(page, reverse('pricing'))
        self.assertIn('₹499', page.locator('.plan-price').first.inner_text())
        page.locator('#label-monthly').focus()
        page.keyboard.press('Enter')
        self.assertIn('₹49', page.locator('.plan-price').first.inner_text())
        self.assertEqual(page.locator('.alt-price').first.inner_text(), 'or ₹499/yr')
        self.assertEqual(page.locator('#label-monthly').get_attribute('aria-pressed'), 'true')

    def test_the_buttons_can_be_read_in_both_themes(self):
        user = self.free_user()
        for theme in ('light', 'dark'):
            with self.subTest(theme):
                page = self.new_page(user)
                page.add_init_script(f"localStorage.setItem('theme', '{theme}')")
                self.open(page, reverse('pricing'))
                self.wait_until(lambda: min(page.evaluate(CONTRAST)) >= 4.5, 'white on a pale green')

    def test_on_a_phone_the_paid_plans_come_first_and_there_is_a_way_back(self):
        page = self.new_page(self.free_user(), phone=True)
        self.open(page, reverse('pricing'))
        tops = page.evaluate("[...document.querySelectorAll('.pricing-card')].map(c => c.getBoundingClientRect().top)")      # free, plus, pro
        self.assertEqual(sorted(tops), [tops[1], tops[2], tops[0]])
        page.locator('.phone-bar__back').click()
        page.wait_for_url('**' + reverse('settings-home'))


CHECKOUT = """window.opened = [];
window.Razorpay = function (o) { this.open = () => { window.opened.push(o.order_id || o.subscription_id);
  o.handler({razorpay_payment_id: 'pay_e2e', razorpay_signature: 's', razorpay_order_id: o.order_id, razorpay_subscription_id: o.subscription_id}); }; };"""


class PayingTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        patcher = patch('expenses.views_payment.razorpay.Client')
        self.razorpay = patcher.start().return_value
        self.addCleanup(patcher.stop)
        self.razorpay.order.create.return_value = {'id': 'order_e2e'}
        self.razorpay.subscription.create.return_value = {'id': 'sub_e2e'}
        for tier, price in (('PLUS', 499), ('PRO', 999)):
            for duration in ('YEARLY', 'MONTHLY'):
                SubscriptionPlan.objects.update_or_create(tier=tier, duration=duration, defaults={
                    'price': price, 'razorpay_plan_id': f'plan_{tier}_{duration}', 'is_active': True})

    def person(self, tier='FREE', days=None, paid='', sub=''):
        user = make_user('payer')
        p = user.profile
        p.tier, p.razorpay_subscription_id = tier, sub
        p.subscription_end_date = timezone.now() + timedelta(days=days) if days else None
        p.save()
        if paid:
            PaymentHistory.objects.create(user=user, order_id=paid, payment_id='pay_0', amount=1, tier=tier, status='SUCCESS')
        self.user = user
        return user

    def pricing(self, user, phone=False):
        page = self.new_page(user, phone=phone)
        page.route('https://checkout.razorpay.com/**', lambda r: r.fulfill(content_type='text/javascript', body=CHECKOUT))
        self.said = []
        page.on('dialog', lambda d: (self.said.append(d.message), d.accept()))
        self.open(page, reverse('pricing'))
        return page

    def profile(self):
        self.user.profile.refresh_from_db()
        return self.user.profile

    def days_left(self):
        return round((self.profile().subscription_end_date - timezone.now()).total_seconds() / 86400)

    def paid(self, page):
        page.wait_for_url('**upgraded=true')

    def test_subscribing_from_a_phone(self):
        page = self.pricing(self.person(), phone=True)
        page.get_by_role('button', name='Subscribe to Plus').click()
        self.paid(page)
        self.assertEqual((self.profile().tier, self.days_left()), ('PLUS', 365))
        self.assertTrue(self.profile().auto_renews)

    def test_paying_once_for_a_month(self):
        page = self.pricing(self.person())
        page.locator('#label-monthly').click()
        page.locator('#autoRenewToggle').uncheck()
        self.assertEqual(page.locator('#renewNote').inner_text(), 'Pays for one period only. It does not renew.')
        page.locator('.btn-upgrade[data-plan="Pro"]').click()
        self.paid(page)
        self.assertEqual((self.profile().tier, self.days_left()), ('PRO', 30))
        self.assertEqual(self.razorpay.order.create.call_args.kwargs['data']['amount'], 9900)
        self.assertFalse(self.profile().auto_renews)

    def test_the_free_trial_and_then_paying_during_it(self):
        page = self.pricing(self.person())
        page.get_by_role('button', name='Start 7-Day Free Trial').click()
        page.get_by_text('Your free trial ends on').wait_for()
        self.assertEqual((self.profile().tier, self.days_left()), ('PRO', 7))
        page.get_by_role('button', name='Subscribe to Pro').click()
        self.paid(page)
        self.assertEqual((self.profile().tier, self.days_left()), ('PRO', 365))

    def test_adding_a_year_to_a_plan_that_would_end(self):
        page = self.pricing(self.person('PRO', 20, paid='order_1'))
        self.assertEqual(page.locator('.form-switch').count(), 0)
        page.get_by_role('button', name='Add 1 more year').click()
        self.paid(page)
        self.assertEqual(self.days_left(), 385)
        self.razorpay.subscription.create.assert_not_called()

    def test_two_quick_taps_start_one_payment(self):
        page = self.pricing(self.person())
        page.evaluate("() => { const b = document.querySelector('.btn-upgrade'); b.click(); startPayment('PLUS', b); }")
        self.paid(page)
        self.assertEqual(PaymentHistory.objects.count(), 1)

    def test_a_dropped_connection_after_paying_is_tried_again(self):
        page = self.pricing(self.person())
        drops = [1, 1]
        page.route('**' + reverse('verify-payment'), lambda r: r.abort() if drops and drops.pop() else r.continue_())
        page.get_by_role('button', name='Subscribe to Pro').click()
        self.paid(page)
        self.assertEqual(self.profile().tier, 'PRO')

    def test_a_payment_that_cannot_be_confirmed_says_so(self):
        page = self.pricing(self.person())
        page.route('**' + reverse('verify-payment'), lambda r: r.abort())
        page.get_by_role('button', name='Subscribe to Pro').click()
        self.wait_until(lambda: page.evaluate('1') and self.said, 'no word after paying', seconds=20)
        self.assertIn("don't pay again", self.said[0])
        self.assertIn('pay_e2e', self.said[0])

    def test_a_payment_that_cannot_start_can_be_tried_again(self):
        page = self.pricing(self.person())
        SubscriptionPlan.objects.update(razorpay_plan_id='')
        button = page.get_by_role('button', name='Subscribe to Pro')
        button.click()
        self.wait_until(lambda: page.evaluate('1') and self.said, 'no word of the problem')
        self.assertIn('Auto-renewal is not available', self.said[0])
        SubscriptionPlan.objects.update(razorpay_plan_id='plan_1')
        button.click()
        self.paid(page)

    def test_a_plan_that_cannot_renew_by_itself_is_sold_for_one_period(self):
        SubscriptionPlan.objects.filter(duration='YEARLY').update(razorpay_plan_id='')
        page = self.pricing(self.person())
        self.assertTrue(page.locator('#autoRenewToggle').is_disabled())
        page.locator('#label-monthly').click()
        self.assertTrue(page.locator('#autoRenewToggle').is_enabled())
        page.locator('#label-yearly').click()
        page.locator('.btn-upgrade[data-plan="Pro"]', has_text='Buy 1 Year').click()
        self.paid(page)
        self.assertEqual((self.profile().tier, self.days_left(), self.said), ('PRO', 365, []))

    def test_closing_the_payment_window_and_trying_again(self):
        page = self.pricing(self.person())
        page.evaluate("window.Razorpay = function () { this.open = () => { window.closed_once = true; }; }")
        button = page.get_by_role('button', name='Subscribe to Pro')
        button.click()
        page.wait_for_function('window.closed_once')
        self.assertEqual((self.profile().tier, self.said), ('FREE', []))
        page.evaluate(CHECKOUT)
        button.click()
        self.paid(page)
        self.assertEqual(self.profile().tier, 'PRO')

    def test_a_renewing_plus_is_sent_to_cancel_it_first(self):
        page = self.pricing(self.person('PLUS', 40, paid='sub_1', sub='sub_1'))
        self.assertEqual(page.locator('.btn-upgrade, .btn-add-time').count(), 0)
        page.get_by_role('link', name='Go to my subscription').click()
        page.locator('#cancelSubscriptionBtn').wait_for()

    def test_someone_signed_out_meanwhile_is_taken_to_sign_in(self):
        for cookies in ({'name': 'sessionid'}, {}):
            page = self.pricing(self.user if cookies == {} else self.person())
            page.context.clear_cookies(**cookies)
            page.get_by_role('button', name='Subscribe to Plus').click()
            page.wait_for_url('**' + reverse('account_login') + '?next=' + reverse('pricing'))

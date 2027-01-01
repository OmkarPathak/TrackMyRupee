"""What paying, not paying and running out does, over five months: see test_whole_life.py for how these journeys work.

Razorpay is played by the test: its window pays at once, and `razorpay()` sends the reports it would send.
"""
import json
from datetime import timedelta

import razorpay
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from e2e.test_whole_life import CHECKOUT, D, Person
from expenses.models import Expense, Loan, LoanRepayment, Notification, PaymentHistory, RecurringTransaction

MONTHLY, YEARLY = 30, 365


@override_settings(RAZORPAY_WEBHOOK_SECRET='hook')
class PlansAndPaymentsTests(Person):
    STEPS = ('the_ninetieth_expense', 'a_trial_that_runs_out', 'a_payment_that_fails', 'subscribing_with_a_month_bought_on_top',
             'what_plus_includes', 'a_renewal_reported_twice', 'a_renewal_that_fails', 'locked_when_it_ends', 'open_again_and_caught_up',
             'moving_up_to_pro')

    def test_plans_and_payments(self):
        self.hold_the_clock()
        self.settle_in('FREE', Main_Bank=50000, Second_Bank=1000)
        self.began = self.today
        self.live()

    # -- small helpers ---------------------------------------------------------
    def day(self, number):
        return self.began + timedelta(days=number)

    @property
    def plan(self):
        """The plan now, and the whole days left of it."""
        profile = self.me.profile
        end = profile.subscription_end_date
        return profile.active_tier, round((end - timezone.now()).total_seconds() / 86400) if end and profile.active_tier != 'FREE' else None

    def razorpay_says(self, event, sub_id, payment_id='', start=0, end=MONTHLY):
        now = timezone.now()
        body = {'event': f'subscription.{event}', 'payload': {
            'subscription': {'entity': {'id': sub_id, 'current_start': int((now + timedelta(days=start)).timestamp()),
                                        'current_end': int((now + timedelta(days=end)).timestamp())}},
            'payment': {'entity': {'id': payment_id, 'amount': 4900}}}}
        answer = self.client.post(reverse('razorpay-webhook'), json.dumps(body), content_type='application/json', HTTP_X_RAZORPAY_SIGNATURE='s')
        self.assertEqual(answer.status_code, 200, answer.content)

    def paid(self, page=None):
        (page or self.page).wait_for_url('**upgraded=true')

    def refused(self, text):
        """Typing one more expense: it is not saved, and the page says why."""
        before = self.mine(Expense).count()
        self.type_expense(text)
        self.page.click('#tmr-add')
        self.shows('You have reached the monthly limit of 90 expenses')
        self.assertEqual(self.mine(Expense).count(), before)

    def bring_in(self, *rows):
        """Import a statement and return how many rows were saved."""
        before = self.mine(Expense).count()
        self.import_statement(*rows)
        button = self.import_button
        if button.is_disabled():
            return 0
        with self.page.expect_navigation():
            button.click()
        self.wait_until(lambda: self.mine(Expense).count() > before, 'nothing was imported')
        return self.mine(Expense).count() - before

    # -- 1. Free ------------------------------------------------------------------
    def the_ninetieth_expense(self):
        """Ninety expenses a month, however they come in, and each month has its own ninety."""
        self.assertEqual(self.bring_in(*((self.today, f'Shop {n}', n) for n in range(1, 89))), 88)
        self.books[self.bank] -= sum(range(1, 89))
        self.add_expense('tea 201', 201)
        last_month = self.today.replace(day=1) - timedelta(days=1)
        saved = self.bring_in((self.today, 'Fits', 301), (self.today, 'Too many', 302), (self.today, 'Also too many', 303), (last_month, 'Last month', 304))
        self.assertEqual(saved, 2)
        self.assertEqual(set(self.mine(Expense, amount__gte=301).values_list('description', flat=True)), {'Fits', 'Last month'})
        self.books[self.bank] -= 301 + 304
        self.check_books()
        self.refused('one more 60')
        self.assertEqual(self.bring_in((self.today, 'Still too many', 305)), 0)

        self.edit('expense-delete', self.mine(Expense).get(amount=201))              # taking one away makes room for one
        self.confirm_delete()
        self.books[self.bank] += 201
        self.add_expense('coffee 202', 202)
        self.refused('one more 60')

    # -- 2. The trial --------------------------------------------------------------
    def a_trial_that_runs_out(self):
        page = self.page
        self.go('pricing')
        page.get_by_role('button', name='Start 7-Day Free Trial').click()
        page.get_by_text('Your free trial ends on').wait_for()
        self.assertEqual(self.plan, ('PRO', 7))
        self.add_expense('cinema 400', 400)                          # no longer counted
        self.new_account('SAVINGS_ACCOUNT', 'Third Bank', balance='20000')

        self.move_to(self.day(6))
        self.assertEqual(self.me.profile.active_tier, 'PRO')
        self.move_to(self.day(8))                                    # nobody pays: it ends by itself
        self.assertEqual(self.me.profile.active_tier, 'FREE')
        self.go('account-list', '?status=active')
        self.assertIn('Third Bank', page.locator('.acx-row.is-locked').inner_text())
        self.go('pricing')
        self.assertEqual(page.get_by_role('button', name='Start 7-Day Free Trial').count(), 0)        # once only
        self.assertEqual(self.client.post(reverse('start-trial')).status_code, 302)                   # (nor without signing in)

    # -- 3. Buying Plus --------------------------------------------------------------
    def a_payment_that_fails(self):
        page = self.page
        self.said.clear()
        self.go('pricing')
        page.locator('#label-monthly').click()
        button = page.get_by_role('button', name='Subscribe to Plus')
        page.evaluate("window.Razorpay = function () { this.open = () => { window.closed_once = true; }; }")
        button.click()                                               # they close Razorpay's window
        page.wait_for_function('window.closed_once')
        self.assertEqual((self.me.profile.active_tier, self.said), ('FREE', []))

        page.evaluate(CHECKOUT)                                      # what comes back is not signed by Razorpay
        check = self.razorpay.utility.verify_subscription_payment_signature
        check.side_effect = razorpay.errors.SignatureVerificationError('no', 'signature')
        button.click()
        self.wait_until(lambda: page.evaluate('1') and self.said, 'no word that the payment failed', seconds=20)
        check.side_effect = None
        self.assertEqual(self.me.profile.active_tier, 'FREE')
        self.assertFalse(self.mine(PaymentHistory, status='SUCCESS').exists())
        self.go('payment-history')
        self.shows('Failed')

    def subscribing_with_a_month_bought_on_top(self):
        """Two tabs of the pricing page: a subscription is started in one, and a single month is bought in the other."""
        page, other = self.page, self.new_page()
        other.context.add_cookies(page.context.cookies())
        other.clock.install(time=timezone.now())
        other.route('https://checkout.razorpay.com/**', lambda r: r.fulfill(content_type='text/javascript', body=CHECKOUT))
        self.open(other, reverse('pricing'))
        other.locator('#label-monthly').click()
        other.locator('#autoRenewToggle').uncheck()

        self.go('pricing')
        page.locator('#label-monthly').click()
        page.get_by_role('button', name='Subscribe to Plus').click()
        self.paid()
        self.sub = self.me.profile.razorpay_subscription_id
        self.assertEqual((self.plan, self.me.profile.auto_renews), (('PLUS', MONTHLY), True))
        self.go('payment-history')
        self.shows('Next billing date')

        other.locator('.btn-upgrade[data-plan="Plus"]').click()
        self.paid(other)
        other.close()
        self.assertEqual((self.plan, self.me.profile.auto_renews), (('PLUS', 2 * MONTHLY), True))
        self.go('payment-history')                                   # it still renews, and says so
        self.shows('Auto-Renewing')
        self.shows('Access expires on')
        self.assertTrue(page.locator('#cancelSubscriptionBtn').is_visible())
        self.go('pricing')                                           # and a second one cannot be started beside it
        self.assertEqual(page.locator('.btn-upgrade').count(), 0)

    def what_plus_includes(self):
        page = self.page
        self.go('account-list', '?status=active')
        self.assertEqual(page.locator('.acx-row.is-locked').count(), 0)
        self.add_expense('book 250 third bank', 250, account='Third Bank')      # open again, and no monthly number
        self.add_loan('Car Loan', 120000, 'CAR')
        self.go('loan-create', '?quick=1')                           # one loan, not two
        self.loan_form('One loan too many', kind='PERSONAL')
        self.assertIn(reverse('pricing'), page.url)
        self.assertEqual(self.mine(Loan).count(), 1)

        # three schedules for later: one on the account and one on the loan that will be locked
        first, third = self.account(self.bank), self.account('Third Bank')
        self.add_recurring('EXPENSE', 'Tiffin', 210, self.day(100), frequency='WEEKLY', account=first.pk, category='Food')
        self.add_recurring('EXPENSE', 'Gym', 510, self.day(100), frequency='WEEKLY', account=third.pk, category='Bills')
        self.add_recurring('LOAN', 'Car EMI', 6000, self.day(101), account=first.pk, loan=self.loan('Car Loan').pk)

    # -- 4. Renewals ------------------------------------------------------------------
    def a_renewal_reported_twice(self):
        self.move_to(self.day(8 + MONTHLY))
        self.assertEqual(self.plan, ('PLUS', MONTHLY))               # the month bought on top
        for _ in range(2):
            self.razorpay_says('charged', self.sub, 'pay_renewal')
        self.assertEqual(self.plan, ('PLUS', 2 * MONTHLY))           # renewed once, and the other month is still there
        self.assertEqual(self.mine(PaymentHistory, payment_id='pay_renewal').count(), 1)

    def a_renewal_that_fails(self):
        page = self.page
        self.move_to(self.day(8 + 2 * MONTHLY))
        self.razorpay_says('pending', self.sub)                      # Razorpay is still trying
        self.assertEqual((self.plan, self.me.profile.auto_renews), (('PLUS', MONTHLY), True))
        self.move_to(self.day(8 + 2 * MONTHLY + 5))
        self.razorpay_says('halted', self.sub)                       # and gives up: only the month bought apart from it is left
        self.assertEqual((self.plan, self.me.profile.auto_renews), (('PLUS', MONTHLY - 5), False))
        self.go('payment-history')
        self.shows('Access expires on')
        self.shows('paused because its payments failed')
        self.assertEqual(page.locator('#cancelSubscriptionBtn').count(), 1)       # (Razorpay can start it again, so it is still theirs to cancel)

    # -- 5. On Free again ----------------------------------------------------------------
    def locked_when_it_ends(self):
        page = self.page
        self.move_to(self.day(115))
        self.assertEqual(self.me.profile.active_tier, 'FREE')
        self.nightly()
        self.go('home')
        self.books[self.bank] -= 3 * 210                             # only the one on an open account: days 100, 107 and 114
        self.check_books()
        self.assertFalse(self.mine(Expense, amount=510).exists())
        self.assertFalse(LoanRepayment.objects.filter(loan__user=self.me).exists())
        paused = self.mine(Notification, slug__startswith='paused-').get()
        self.assertIn('Gym', paused.message)
        self.assertIn('Car EMI', paused.message)
        self.go('recurring-list')
        self.shows('Account locked')
        self.shows('Loan locked')

        third, loan = self.account('Third Bank'), self.loan('Car Loan')
        for name, record in (('account-detail', third), ('account-edit', third), ('loan-detail', loan), ('loan-edit', loan)):
            self.edit(name, record)
            self.assertNotIn(str(record.uuid), page.url, name)       # (sent away, whichever page they were given instead)
        self.go('income-create')
        offered = page.locator('#id_account option').all_text_contents()
        self.assertTrue(any(self.bank in name for name in offered))
        self.assertFalse(any('Third Bank' in name for name in offered), offered)
        for name in ('Gym', 'Car EMI'):                              # "Run now" is no way round it
            schedule = self.mine(RecurringTransaction).get(description=name)
            self.edit_post('recurring-run-now', schedule)
        self.assertEqual(LoanRepayment.objects.filter(loan__user=self.me).count(), 0)
        self.assertFalse(self.mine(Expense, amount=510).exists())
        worth = self.net_worth()                                     # what is locked still counts
        self.assertEqual(worth, sum(self.books.values()) - 120000)

    def edit_post(self, name, record):
        """Press a button that is not on the page: what a page left open since yesterday would send."""
        self.go('home')
        status = self.page.evaluate("""async (url) => (await fetch(url, {method: 'POST',
            headers: {'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value}})).status""", reverse(name, args=[record.uuid]))
        self.assertLess(status, 500)

    def open_again_and_caught_up(self):
        page = self.page
        self.go('pricing')
        page.locator('#label-monthly').click()
        page.get_by_role('button', name='Subscribe to Plus').click()
        self.paid()
        self.assertEqual(self.plan, ('PLUS', MONTHLY))               # nothing was left over from before
        self.nightly()
        self.go('home')
        self.books['Third Bank'] -= 3 * 510
        self.books[self.bank] -= 6000
        self.check_books()
        self.assertEqual(sorted(self.mine(Expense, amount=510).values_list('date', flat=True)), [self.day(100), self.day(107), self.day(114)])
        self.assertEqual(LoanRepayment.objects.get(loan__user=self.me).date, self.day(101))
        self.assertTrue(self.mine(Notification, slug__startswith='caught-up-').exists())
        self.go('home')
        self.nightly()                                               # and nothing twice

    # -- 6. Pro -----------------------------------------------------------------------------
    def moving_up_to_pro(self):
        """A renewing Plus is cancelled first; the 20 days already paid for count for what they cost: 10 of Pro."""
        page, old = self.page, self.me.profile.razorpay_subscription_id
        self.move_to(self.day(125))
        self.go('home')
        self.books['Third Bank'] -= 510                              # another week of the two schedules (day 121)
        self.books[self.bank] -= 210
        self.go('pricing')
        page.get_by_role('link', name='Go to my subscription').click()
        with page.expect_navigation():
            page.locator('#cancelSubscriptionBtn').click()
        self.wait_until(lambda: not self.me.profile.auto_renews, 'the subscription was not cancelled')
        self.assertEqual(self.plan, ('PLUS', 20))
        self.go('pricing')
        page.get_by_role('button', name='Subscribe to Pro').click()
        self.paid()
        self.assertEqual((self.plan, self.me.profile.auto_renews), (('PRO', YEARLY + 10), True))
        self.razorpay_says('cancelled', old)                         # the end of the old one is not the end of the new one
        self.assertEqual((self.plan, self.me.profile.auto_renews), (('PRO', YEARLY + 10), True))
        self.add_loan('Second Loan', 50000, 'OTHER')
        self.assertEqual(self.net_worth(), sum(self.books.values()) - sum(D(loan.remaining_principal) for loan in self.mine(Loan)))

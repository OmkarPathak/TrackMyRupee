"""What just changed (static/js/moments.js): figures roll, bars grow and the gold tick plays, only when something changed, and nothing is asked
of the server for it."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from e2e.loan_helpers import make_loan, make_repayment
from expenses.models import Category, Expense, SavingsGoal, UserProfile

# every text the watched figure showed, every movement, every layout shift, and where the first paint fell among them
WATCH = """
window.__said = []; window.__moves = []; window.__shift = 0;
new PerformanceObserver(l => l.getEntries().forEach(e => { if (!e.hadRecentInput) window.__shift += e.value; })).observe({type: 'layout-shift', buffered: true});
document.addEventListener('animationstart', e => window.__moves.push(e.animationName), true);
const own = Element.prototype.animate;
Element.prototype.animate = function (...a) { window.__moves.push(this.dataset.grow ? 'grow' : this.dataset.row ? 'row' : 'other'); return own.apply(this, a); };
const sample = () => { const el = document.querySelector('[data-roll]'); if (el) { const t = el.textContent.trim(); if (window.__said.at(-1) !== t) window.__said.push(t); } };
// (a new ResizeObserver reports once in its own frame, after the scripts and just before the paint: what it reads is what is seen)
(function look() { if (document.documentElement) new ResizeObserver((_, me) => { me.disconnect(); sample(); }).observe(document.documentElement); requestAnimationFrame(look); })();
"""


class MomentsTests(E2ETestCase):
    figures_roll = True

    def setUp(self):
        super().setUp()
        self.user = make_user('moments')
        self.today = timezone.localdate()
        self.bank = make_account(self.user, 'HDFC Bank', balance=90000)
        Category.objects.update_or_create(user=self.user, name='Food', defaults={'limit': Decimal(31000)})
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        self.spend(500, 'Tea')

    def spend(self, amount, what):
        return Expense.objects.create(user=self.user, amount=Decimal(amount), base_amount=Decimal(amount), currency='₹', account=self.bank,
                                      description=what, category='Food', date=self.today)

    def page_of(self, phone=True, calm=False):
        page = self.new_page(self.user, phone=phone)
        page.emulate_media(reduced_motion='reduce' if calm else 'no-preference')
        page.add_init_script(WATCH)
        return page

    def settled(self, page):
        page.wait_for_timeout(2900)
        return page.evaluate('window.__said')

    def figure(self, page, key):
        return page.locator(f'[data-roll="{key}"]').first.inner_text()

    def test_home_shows_what_an_expense_did(self):
        for phone in (True, False):
            page = self.page_of(phone)
            requests = []
            self.open(page, reverse('home'))
            self.assertEqual(len(self.settled(page)), 1)                                   # a first visit is as it came
            page.on('request', lambda r: requests.append(r.url))
            page.reload()
            self.assertEqual(len(self.settled(page)), 1)                                   # and so is a page with nothing new
            usual, before, shift = len(requests), self.figure(page, 'safe'), page.evaluate('window.__shift')
            self.spend(3100, 'Dinner')
            requests.clear()
            page.reload()
            said = self.settled(page)
            self.assertLessEqual(len(requests), usual)                                     # nothing more is asked of the server
            self.assertEqual(said[0], before)                                              # the new figure is never seen first
            self.assertGreater(len(said), 8)
            self.assertNotIn(before, said[1:])
            self.assertEqual(said[-1], self.figure(page, 'safe'))
            moves = page.evaluate('window.__moves')
            self.assertIn('grow', moves)
            self.assertIn('tmr-row-new', moves)
            self.assertLess(page.evaluate('window.__shift') - shift, 0.01)                # (the page has a little of its own)
            self.assertEqual(page.locator('.tmr-grown').count(), 0)
            shown = page.evaluate("[...document.querySelectorAll('[data-roll]')].map(e => e.textContent)")
            fresh = self.page_of(phone)                                                    # the end is exactly what the server says
            self.open(fresh, reverse('home'))
            self.assertEqual(fresh.evaluate("[...document.querySelectorAll('[data-roll]')].map(e => e.textContent)"), shown)
            page.close()
            fresh.close()

    def test_less_motion_and_leaving_early(self):
        calm = self.page_of(calm=True)
        self.open(calm, reverse('home'))
        self.spend(3100, 'Dinner')
        calm.reload()
        self.assertEqual(len(self.settled(calm)), 1)
        self.assertNotIn('grow', calm.evaluate('window.__moves'))

    def test_other_digits_and_commas(self):
        """The step between two texts: commas of the right kind, decimals, Devanagari digits, and no roll between different sentences."""
        page = self.page_of()
        self.open(page, reverse('home'))
        got = page.evaluate("""async (pairs) => {
            const src = document.querySelector('script[src*="moments.js"]').src;
            const code = (await (await fetch(src)).text()).replace("'use strict';", '').replace('if (window.TMRMoments) return;', '').replace('window.TMRMoments = {', 'window.__between = between; window.TMRMoments = {');
            (0, eval)(code);
            return pairs.map(([a, b, k]) => { const step = window.__between(a, b); return step && step(k); });
        }""", [['₹90,000', '₹1,10,000', .5], ['$90,000', '$110,000', .75], ['₹1,30,000', '₹2,30,000', .5], ['50.0%', '65.0%', .5], ['₹1.5L', '₹2L', .5],
               ['₹१,२३०', '₹१,१३०', .5], ['₹9,000 left of ₹31,000', '₹8,000 left of ₹31,000', .5], ['₹99,000', '₹1L', .5], ['Over by ₹50', '₹50 left', .5], ['₹5', '₹5', .5], ['₹-900', '₹-100', .5]])
        self.assertEqual(got, ['₹1,00,000', '$105,000', '₹1,80,000', '57.5%', '₹1.8L', '₹१,१८०', '₹8,500 left of ₹31,000', None, None, None, '₹-500'])

    def test_budget_and_goal_bars_grow(self):
        goal = SavingsGoal.objects.create(user=self.user, name='Goa trip', target_amount=Decimal(40000), current_amount=Decimal(20000), currency='₹',
                                          target_date=self.today + timedelta(days=200))
        page = self.page_of()
        for url, change in ((reverse('budget'), lambda: self.spend(3100, 'Dinner')),
                            (reverse('goal-detail', args=[goal.uuid]), lambda: SavingsGoal.objects.filter(pk=goal.pk).update(current_amount=Decimal(26000)))):
            self.open(page, url)
            self.settled(page)
            change()
            page.reload()
            said = self.settled(page)
            self.assertGreater(len(said), 5, url)
            self.assertIn('grow', page.evaluate('window.__moves'))
            self.assertLess(page.evaluate('window.__shift'), 0.02)
        self.assertEqual(page.evaluate("document.querySelector('.goal-progress-bar').style.width"), '65%')

    def test_a_changed_limit_is_remembered(self):
        """The Budget page swaps itself after a save: the next visit compares with that, and does not play the change again."""
        page = self.page_of(phone=False)
        self.open(page, reverse('budget'))
        page.locator('[data-bdx-cat][data-name="Food"] [data-bdx-edit]').click()
        page.wait_for_selector('#bdx-sheet.show')
        page.fill('#bdx-amount', '62000')
        page.click('#bdx-save')
        page.wait_for_function("document.querySelector('[data-bdx-meta]').textContent.includes('62,000')")
        self.settled(page)
        page.reload()
        self.assertEqual(len(self.settled(page)), 1)
        self.assertNotIn('grow', page.evaluate('window.__moves'))

    def test_the_last_loan_payment_earns_a_tick_once(self):
        loan = make_loan(self.user, 'Bike loan', 90000, 12, '9', days_ago=300, loan_type='PERSONAL')
        make_repayment(loan, self.bank, 82000)
        for phone in (True, False):
            page = self.page_of(phone)
            self.open(page, reverse('loan-detail', args=[loan.uuid]))
            self.assertEqual(page.locator('#loan-hero .tmr-done').count(), 0)
            last = make_repayment(loan, self.bank, 8000)
            page.reload()
            self.settled(page)
            self.assertIn('tmr-done-in', page.evaluate('window.__moves'))
            self.level(page, '#loan-hero .ld-hero-amt', '#loan-hero .tmr-done')
            page.reload()                                                                  # the tick stays; the movement does not repeat
            self.settled(page)
            self.assertTrue(page.locator('#loan-hero .tmr-done').is_visible())
            self.assertNotIn('tmr-done-in', page.evaluate('window.__moves'))
            last.delete()
            page.close()

    def test_a_cleared_card_earns_a_tick(self):
        card = make_account(self.user, 'Regalia', 'CREDIT_CARD', -8000)
        page = self.page_of()
        self.open(page, reverse('account-detail', args=[card.uuid]))
        self.assertFalse(page.locator('.tmr-done').is_visible())
        type(card).objects.filter(pk=card.pk).update(balance=0)
        page.reload()
        self.settled(page)
        self.assertTrue(page.locator('.tmr-done').is_visible())
        self.level(page, '[data-roll="balance"]', '.tmr-done')

    def test_a_full_week_says_so(self):
        page = self.page_of()
        days = [{'name': n, 'num': str(i + 11), 'label': 'Logged', 'state': 'logged', 'now': i == 6} for i, n in enumerate(('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'))]
        full = {'on': False}

        def answer(route):
            week = [dict(d) for d in days]
            if not full['on']:
                week[6]['state'] = 'today'
            route.fulfill(json={'filled_text': '17 of 17 days filled' if full['on'] else '16 of 17 days filled', 'week': week, 'ask': None, 'marks': []})
        page.route('**' + reverse('day-check') + '**', answer)
        self.open(page, reverse('home'))
        page.wait_for_function("document.querySelector('[data-filled]').textContent.startsWith('16')")
        self.assertFalse(page.locator('#simple-calendar .tmr-done').is_visible())
        full['on'] = True
        page.reload()
        self.settled(page)
        self.assertEqual(page.locator('#sdx-cal-title').inner_text().strip(), 'A full week')
        moves = page.evaluate('window.__moves')
        self.assertEqual((moves.count('sdx-hop'), 'tmr-done-in' in moves), (7, True))
        self.level(page, '#simple-calendar [data-filled]', '#simple-calendar .tmr-done')

    def level(self, page, text, mark):
        """The tick is centred on the line of the words or figure beside it."""
        off = page.evaluate("""([a, b]) => { const m = s => { const r = document.querySelector(s).getBoundingClientRect(); return r.top + r.height / 2; }; return Math.abs(m(a) - m(b)); }""", [text, mark])
        self.assertLess(off, 1.1)

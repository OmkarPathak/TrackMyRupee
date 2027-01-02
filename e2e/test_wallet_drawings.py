"""The wallet drawings on the pages that have nothing to show: there, the right one, the right size, and readable on a dark page."""
from datetime import date

from django.test import override_settings
from django.urls import reverse

from expenses.models import Account, Category

from .base import *

VISIBLE = """() => [...document.querySelectorAll('.tmr-ill')].filter(el => el.checkVisibility() && el.getBoundingClientRect().width).map(el => {
    const box = el.getBoundingClientRect(), css = s => getComputedStyle(el.querySelector(s) || el);
    return {scene: el.dataset.scene, left: box.left, right: box.right, width: box.width, height: box.height, paper: css('.p').fill, lines: css('.o').stroke};
})"""
# Nothing around the drawing is a card: no border and no background of its own, up to the page itself.
BOXES = """() => [...document.querySelectorAll('.tmr-ill')].filter(el => el.checkVisibility() && !el.closest('.cal-none')).flatMap(el => {
    const found = [], clear = c => c === 'transparent' || /, 0\\)$|\\/ 0\\)$/.test(c);
    for (let box = el.parentElement; box && box.tagName !== 'MAIN' && !box.matches('.main-content-container'); box = box.parentElement) {
        const css = getComputedStyle(box);
        for (const side of ['Top', 'Right', 'Bottom', 'Left'])
            if (parseFloat(css[`border${side}Width`]) && css[`border${side}Style`] !== 'none' && !clear(css[`border${side}Color`])) found.push([box.className, side, css[`border${side}Color`]]);
        if (!clear(css.backgroundColor)) found.push([box.className, 'background', css.backgroundColor]);
        if (css.boxShadow !== 'none') found.push([box.className, 'shadow', css.boxShadow]);
    }
    return found;
})"""
BUTTONS = """() => [...document.querySelectorAll('.tmr-blank .btn:not(.btn-link), .offline-btn')].filter(el => el.checkVisibility()).map(el => {
    const box = el.getBoundingClientRect(), css = getComputedStyle(el);
    return {text: el.innerText.trim(), height: Math.round(box.height), round: parseFloat(css.borderTopLeftRadius) >= box.height / 2, size: css.fontSize};
})"""
SIDEWAYS = "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"

# page, the drawing it shows, words beside it
NOTHING_ADDED = [
    (lambda: reverse('expense-list'), 'receipt', 'Nothing spent yet. Suspicious.'),
    (lambda: reverse('all-transactions') + '?time_period=all', 'lens', 'We looked everywhere'),
    (lambda: reverse('income-list'), 'income', 'No Income Records'),
    (lambda: reverse('transfer-list') + '?time_period=all', 'transfer', 'No transfers yet'),
    (lambda: reverse('recurring-list'), 'calendar', 'Rent day comes every month'),
    (lambda: reverse('goal-list'), 'pig', 'This pig is hungry'),
    (lambda: reverse('loan-list'), 'chai', 'No loans found'),
    (lambda: reverse('account-list'), 'cards', 'Gather your cards'),
    (lambda: reverse('category-list'), 'tags', 'No Categories Yet'),
    (lambda: reverse('budget'), 'tags', 'No budgets yet'),
    (lambda: reverse('capital-event-list'), 'house', 'No big purchases yet'),
    (lambda: reverse('holding-list'), 'plant', 'Plant the first one'),
    (lambda: reverse('notification-list'), 'sleep', 'All quiet. Even your wallet is asleep.'),
    (lambda: reverse('activity'), 'sleep', 'Nothing here yet'),
    (lambda: reverse('import-history'), 'receipt', 'You have not imported any files yet.'),
    (lambda: reverse('family-home'), 'family', 'One umbrella for everyone'),
    (lambda: reverse('pay-emi'), 'chai', 'You have not added a loan yet'),
    (lambda: '/no-such-page/', 'map', 'We took a wrong turn'),
    (lambda: '/offline/', 'unplugged', 'Somebody pulled the plug'),
]


def bare_user(name='asha'):
    """Somebody who has added nothing at all."""
    user = make_user(name)
    Account.objects.filter(user=user).delete()
    Category.objects.filter(user=user).delete()
    return user


@override_settings(FAMILY_ENABLED=True)
class WalletDrawingsTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = bare_user()

    def look(self, page, where, scene, words):
        page.goto(self.live_server_url + where)
        self.wait_until(lambda: scene in [d['scene'] for d in page.evaluate(VISIBLE)], message=f'{where} shows no {scene}: {page.evaluate(VISIBLE)}')
        drawing = next(d for d in page.evaluate(VISIBLE) if d['scene'] == scene)
        self.assertIn(words, page.inner_text('body'), where)
        self.assertTrue(120 <= drawing['width'] <= 241, (where, drawing))
        self.assertAlmostEqual(drawing['width'] / drawing['height'], 1.2, delta=.03, msg=where)       # (not squashed)
        self.assertEqual(page.evaluate(BOXES), [], f'{where}: the drawing sits straight on the page')
        for button in page.evaluate(BUTTONS):
            self.assertTrue(button['round'] and button['size'] == '15px' and 38 <= button['height'] <= 42, (where, button))
        self.assertGreaterEqual(drawing['left'], 0, where)
        self.assertLessEqual(drawing['right'], page.viewport_size['width'], where)
        self.assertLessEqual(page.evaluate(SIDEWAYS), 1, where)
        return drawing

    def check_all(self, *, phone):
        for theme in ('light', 'dark'):
            page = self.new_page(self.user, phone=phone)
            page.add_init_script(f"localStorage.setItem('theme', '{theme}')")
            for where, scene, words in NOTHING_ADDED:
                drawing = self.look(page, where(), scene, words)
                self.assertEqual(drawing['paper'], 'rgb(255, 255, 255)' if theme == 'light' else 'rgb(228, 224, 214)', where())
                self.assertEqual(drawing['lines'], 'rgb(23, 23, 21)' if theme == 'light' else 'rgb(122, 128, 120)', where())

    def test_every_empty_page_on_a_phone(self):
        self.check_all(phone=True)

    def test_every_empty_page_on_a_computer(self):
        self.check_all(phone=False)

    def test_a_search_that_finds_nothing_says_so(self):
        """Somebody with records is told nothing matched, not that they have added nothing."""
        account = make_account(self.user, 'Bank')
        from expenses.models import Expense
        Expense.objects.create(user=self.user, account=account, date=date.today(), amount=Decimal('120'), description='Lunch', category='Food')
        for phone in (True, False):
            page = self.new_page(self.user, phone=phone)
            for name in ('expense-list', 'all-transactions'):
                self.look(page, reverse(name) + '?search=zebra', 'lens', 'We looked everywhere')
                self.assertNotIn('Nothing spent yet', page.inner_text('body'))
            self.look(page, reverse('account-list') + '?search=zebra', 'lens', 'No accounts match your search')

    def test_a_page_with_records_carries_no_drawing(self):
        account = make_account(self.user, 'Bank')
        from expenses.models import Expense
        Expense.objects.create(user=self.user, account=account, date=date.today(), amount=Decimal('120'), description='Lunch', category='Food')
        page = self.new_page(self.user)
        for name in ('expense-list', 'all-transactions', 'account-list'):
            self.open(page, reverse(name))
            self.assertEqual(page.locator('.tmr-ill').count(), 0, name)

    def test_the_other_empty_lists(self):
        """Tabs, filters and details whose own list is empty."""
        from datetime import timedelta

        from expenses.models import Income, SavingsGoal
        account = make_account(self.user, 'Bank')
        Income.objects.create(user=self.user, account=account, date=date.today(), amount=Decimal('900'), source='Salary')
        goal = SavingsGoal.objects.create(user=self.user, name='Trip', target_amount=Decimal('5000'), target_date=date.today() + timedelta(days=90))
        for phone in (True, False):
            page = self.new_page(self.user, phone=phone)
            page.add_init_script("localStorage.setItem('theme', 'dark')")
            for where, scene, words in (
                    (reverse('income-list') + '?search=zebra', 'lens', ''),
                    (reverse('transfer-list') + '?search=zebra', 'lens', ''),
                    (reverse('category-list') + '?search=zebra', 'lens', ''),
                    (reverse('activity') + '?search=zebra', 'lens', ''),
                    (reverse('goal-detail', args=[goal.pk]), 'pig', ''),
                    (reverse('payment-history'), 'receipt', 'No transaction history found.')):
                with self.subTest(where, phone=phone):
                    self.look(page, where, scene, words)
            self.look(page, reverse('holding-list'), 'plant', 'Plant the first one')
            tabs = page.locator('main [role=tab]:visible')
            for n in range(tabs.count()):
                with self.subTest('investments', tab=n, phone=phone):
                    tabs.nth(n).click()
                    page.wait_for_timeout(400)
                    self.assertEqual(len(page.evaluate(VISIBLE)), 1)
                    self.assertEqual(page.evaluate(BOXES), [])
                    self.assertTrue(all(b['round'] and 38 <= b['height'] <= 42 for b in page.evaluate(BUTTONS)), page.evaluate(BUTTONS))

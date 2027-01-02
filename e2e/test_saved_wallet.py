"""The wallet that stands on the toast after an expense, an income or a move is saved."""
from decimal import Decimal

from django.urls import reverse

from expenses.models import Category, Expense, UserProfile

from .base import *

FORM = '#tmr-money-sheet [data-kind]:not([hidden]) '


class SavedWalletTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('asha')
        self.account = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 25000)

    def add(self, page, text, another=False):
        self.open(page, reverse('expense-create'))
        self.type_in(page, text)
        page.click('#tmr-add-another' if another else '#tmr-add')
        if not another:
            page.wait_for_url('**/expenses/')
        page.wait_for_selector('.tmr-toast')

    def type_in(self, page, text):
        page.fill('#tmr-quick-input', text)
        page.click('#tmr-go')
        page.wait_for_selector('#tmr-add', state='visible')
        if page.locator('[data-row="category"] .is-unsure').count():
            self.set_select(page, '#tmr-category', 'Food')

    def stands(self, page, scene='expense_added', on='.tmr-toast'):
        """On the top edge, in the middle, whole on the screen, never in the way of a tap, and done when it has finished moving."""
        page.wait_for_selector(f'{on} [data-scene="{scene}"]', state='visible')
        page.wait_for_function("document.getAnimations().every(a => a.playState !== 'running' || !a.effect.target.closest('.tmr-toast, .tmr-toast__art'))")
        art, box = page.locator(f'{on} .tmr-toast__art svg').bounding_box(), page.locator(on).bounding_box()
        self.assertAlmostEqual(art['x'] + art['width'] / 2, box['x'] + box['width'] / 2, delta=1.5)
        self.assertAlmostEqual(art['y'] + art['height'] * 176 / 200, box['y'], delta=3)
        self.assertGreaterEqual(art['y'], 0)
        self.assertEqual(page.evaluate("""() => { const r = document.querySelector('.tmr-toast__art').getBoundingClientRect();
            return !!document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2).closest('.tmr-toast__art'); }"""), False)
        shown = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.tmr-toast__art [class^="a-"]')].map(e => [e.getAttribute('class'), getComputedStyle(e).opacity]))""")
        gone = {'expense_added': set(), 'income_added': {'a-c1', 'a-c2', 'a-c3'}, 'money_moved': {'a-coin', 'a-look'}}[scene]
        self.assertEqual({name for name, opacity in shown.items() if opacity == '0'}, gone)

    def test_it_stands_on_the_toast_on_a_phone_and_undo_still_works(self):
        page = self.new_page(self.user, phone=True)
        self.add(page, 'tea 40')
        self.stands(page)
        page.click('.tmr-toast__btn:has-text("Undo")')
        self.wait_until(lambda: not Expense.objects.filter(user=self.user).exists(), 'the expense was not taken back')

    def test_a_computer_keeps_the_plain_message(self):
        page = self.new_page(self.user)
        self.add(page, 'tea 40')
        self.assertEqual(page.locator('.tmr-toast__art').count(), 0)
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.tmr-toast')).marginTop"), '0px')
        page.wait_for_function("!document.querySelector('.tmr-toast').getAnimations().some(a => a.playState === 'running')")
        self.assertEqual(round(page.locator('.tmr-toast').bounding_box()['y']), 72)        # (where it has always been)

    def test_only_the_first_of_several_brings_it(self):
        page = self.new_page(self.user, phone=True)
        self.add(page, 'tea 40', another=True)
        self.assertEqual(page.locator('.tmr-toast__art').count(), 1)
        self.type_in(page, 'snack 60')
        page.click('#tmr-add-another')
        self.wait_until(lambda: Expense.objects.filter(user=self.user).count() == 2, 'the second expense was not saved')
        page.wait_for_selector('.tmr-toast:has-text("60")')
        self.assertEqual(page.locator('.tmr-toast__art').count(), 0)

    def test_not_over_budget(self):
        food = Category.objects.get(user=self.user, name='Food')
        food.limit = Decimal('30')
        food.save()
        page = self.new_page(self.user, phone=True)
        self.add(page, 'tea 40')
        self.assertEqual(page.locator('.tmr-toast__art').count(), 0)

    def test_it_stands_still_for_somebody_who_asked_for_less_movement(self):
        page = self.new_page(self.user, phone=True)
        page.emulate_media(reduced_motion='reduce')
        self.add(page, 'tea 40')
        self.stands(page)

    def sheet(self, page, kind, text):
        self.open(page, reverse('income-list'))
        page.click('[data-bs-target="#addActionsSheet"]')
        page.click(f'#addActionsSheet.show [data-money-sheet="{kind}"]')
        page.wait_for_selector('#tmr-money-sheet.show:not(.showing)')
        page.wait_for_selector(FORM + ('[data-usual-box]:not([hidden]) button' if kind == 'income' else '[data-line]'))
        page.fill(FORM + '[data-line]', text)
        page.click(FORM + '[data-go]')
        page.wait_for_selector(FORM + '[data-step="check"]', state='visible')

    def finish(self, page):
        with page.expect_navigation():
            page.click(FORM + '[data-add]')

    def test_income(self):
        page = self.new_page(self.user, phone=True)
        self.sheet(page, 'income', 'salary 60000 in hdfc')
        self.finish(page)
        self.stands(page, 'income_added')

    def test_money_moved(self):
        make_account(self.user, 'Pocket Cash', 'CASH_WALLET', 500)
        page = self.new_page(self.user, phone=True)
        self.sheet(page, 'move', '2000 from hdfc to cash')
        self.finish(page)
        self.stands(page, 'money_moved')

    def test_the_end_of_each_is_right_without_movement(self):
        make_account(self.user, 'Pocket Cash', 'CASH_WALLET', 500)
        page = self.new_page(self.user, phone=True)
        page.emulate_media(reduced_motion='reduce')
        for kind, text, scene in (('income', 'salary 60000 in hdfc', 'income_added'), ('move', '2000 from hdfc to cash', 'money_moved')):
            self.sheet(page, kind, text)
            self.finish(page)
            self.stands(page, scene)

    def test_the_full_forms_bring_it_too(self):
        cash = make_account(self.user, 'Pocket Cash', 'CASH_WALLET', 500)
        page = self.new_page(self.user, phone=True)
        for name, scene, values in (
                ('income-create', 'income_added', {'amount': '5000', 'source': 'Gift', 'date': None, 'currency': '\u20b9', 'account': self.account.pk}),
                ('transfer-create', 'money_moved', {'amount': '200', 'date': None, 'from_account': self.account.pk, 'to_account': cash.pk})):
            self.open(page, reverse(name))
            page.evaluate("""values => { const form = [...document.forms].find(f => f.elements.amount && f.method === 'post');
                for (const [name, value] of Object.entries(values)) if (value !== null && form.elements[name]) form.elements[name].value = value;
                HTMLFormElement.prototype.submit.call(form); }""", values)
            self.stands(page, scene, '.tmr-toast.show')

    def test_it_can_be_turned_off_in_settings(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('profile-settings'))
        switch = page.locator('#id_wallet_animations')
        self.assertTrue(switch.is_checked())                       # on, until they say otherwise
        switch.click()
        page.click('#pf-savebar button[type=submit]')
        self.wait_until(lambda: not UserProfile.objects.get(user=self.user).wallet_animations, 'the switch was not saved')
        self.add(page, 'tea 40')
        self.assertIn('Added', page.inner_text('.tmr-toast'))
        self.sheet(page, 'income', 'salary 60000 in hdfc')
        self.finish(page)
        page.wait_for_selector('.tmr-toast')
        self.assertEqual(page.locator('.tmr-toast__art').count(), 0)
        self.open(page, reverse('profile-settings'))
        self.assertFalse(page.locator('#id_wallet_animations').is_checked())
        page.click('#id_wallet_animations')
        page.click('#pf-savebar button[type=submit]')
        self.wait_until(lambda: UserProfile.objects.get(user=self.user).wallet_animations, 'the switch was not saved')
        self.add(page, 'tea 50')
        self.stands(page)

    def test_a_failed_save_says_so_plainly(self):
        page = self.new_page(self.user, phone=True)
        page.route('**/save/', lambda route: route.abort())
        self.open(page, reverse('expense-create'))
        self.type_in(page, 'tea 40')
        page.click('#tmr-add')
        page.wait_for_selector('#tmr-b-error', state='visible')
        self.assertEqual(page.locator('.tmr-toast__art').count(), 0)
        self.sheet(page, 'income', 'salary 700 in hdfc')
        page.click(FORM + '[data-add]')
        page.wait_for_selector(FORM + '[data-error]', state='visible')
        self.assertEqual(page.locator('.tmr-toast__art').count(), 0)

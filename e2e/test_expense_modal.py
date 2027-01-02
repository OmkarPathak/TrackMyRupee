"""On a wide screen every "Add expense" opens the form over the page, as Add income and Move Money do."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Category, Expense

MODAL = '#tmr-day-drawer.show:not(.showing) '


class ExpenseModalTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('modal')
        make_account(self.user, 'ICICI Savings 2041', 'SAVINGS_ACCOUNT', 25000)
        Category.objects.get_or_create(user=self.user, name='Food')

    def add(self, page, text):
        page.wait_for_selector(MODAL + '#tmr-quick-input')
        page.fill('#tmr-quick-input', text)
        page.press('#tmr-quick-input', 'Enter')
        page.wait_for_selector(MODAL + '#tmr-sum-amount', state='visible')

    def test_from_the_add_menu_and_back_to_the_same_page(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-list'))
        page.click('#tour-add-menu')
        page.click('.dropdown-menu.show [data-day-drawer]')
        self.add(page, 'food 250')
        self.assertFalse(page.is_visible('.dropdown-menu.show'))
        page.click(MODAL + '#tmr-add')
        page.wait_for_function('() => !document.querySelector("#tmr-composer")?.getClientRects().length')
        self.assertIn(reverse('account-list'), page.url)
        self.assertEqual(Expense.objects.filter(user=self.user, amount=250).count(), 1)

    def test_from_the_sidebar_and_the_empty_screens(self):
        page = self.new_page(self.user)
        for name, link in (('income-list', '.btn-sidebar-add[data-day-drawer]'), ('analytics', '.tmr-blank [data-day-drawer]')):
            with self.subTest(page=name):
                self.open(page, reverse(name))
                page.click(link)
                page.wait_for_selector(MODAL + '#tmr-quick-input')
                self.assertIn('icici', page.evaluate('() => new Promise(r => setTimeout(() => r(document.querySelector("#tmr-quick-input").placeholder), 700))'))
                self.assertIn(reverse(name), page.url)
                page.click(MODAL + '#tmr-state-a [data-cancel]')
                page.wait_for_selector('#tmr-day-drawer', state='hidden')

    def test_no_add_expense_button_leaves_the_page(self):
        page = self.new_page(self.user)
        for name in ('home', 'expense-list', 'all-transactions', 'income-list', 'calendar', 'analytics', 'account-list'):
            with self.subTest(page=name):
                self.open(page, reverse(name) + ('?view=detailed' if name == 'home' else ''))
                left = page.eval_on_selector_all(f'a[href^="{reverse("expense-create")}"]:not([href*="again="]):not([data-day-drawer])', 'n => n.map(x => x.outerHTML)')
                self.assertEqual(left, [])

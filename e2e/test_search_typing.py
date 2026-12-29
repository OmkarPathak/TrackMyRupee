"""A pause while typing in a list's search box: the list updates and the cursor stays, so the rest of the word is not lost."""
from decimal import Decimal

from django.urls import reverse

from expenses.models import Category, SavingsGoal

from .base import E2ETestCase, make_account, make_user

ACTIVE = "document.activeElement.classList.contains('tmr-search-input') ? document.activeElement.value : ''"


class SearchTypingTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('typer')
        make_account(self.user, 'Savings')
        Category.objects.create(user=self.user, name='Aquarium')
        goal = SavingsGoal.objects.create(user=self.user, name='Trip', target_amount=Decimal('1000'))
        self.pages = [reverse(n) for n in ('expense-list', 'income-list', 'transfer-list', 'all-transactions', 'capital-event-list',
                                           'recurring-list', 'account-list', 'category-list', 'budget')]
        self.pages.append(reverse('goal-detail', args=[goal.uuid]))

    def check(self, phone):
        page = self.new_page(self.user, phone=phone)
        for path in self.pages:
            with self.subTest(path=path, phone=phone):
                self.open(page, path)
                opener = page.locator('[data-tx-search]:visible')
                (opener if opener.count() else page.locator('.tmr-search-input:visible')).first.click()
                page.wait_for_function("document.activeElement.classList.contains('tmr-search-input')")
                typed = ''
                for part in ('aq', 'zz'):
                    typed += part
                    page.keyboard.type(part)
                    page.wait_for_url(f'**search={typed}*')
                    page.wait_for_load_state('networkidle')
                    page.wait_for_function(f"({ACTIVE}) === '{typed}'", timeout=5000)
                page.keyboard.press('Control+A')
                page.keyboard.press('Backspace')
                page.wait_for_url(lambda url: 'search=' not in url)

    def test_on_a_computer(self):
        self.check(phone=False)

    def test_on_a_phone(self):
        self.check(phone=True)


class SelectionTests(E2ETestCase):
    def test_text_selected_while_the_list_is_replaced_stays_selected(self):
        """Selected and deleted just as the answer arrived, only the last letter went: the new box had the cursor at its end."""
        user = make_user('selector')
        make_account(user, 'Savings')
        for phone in (False, True):
            with self.subTest(phone=phone):
                page = self.new_page(user, phone=phone)
                self.open(page, reverse('transfer-list'))
                held = []
                page.route('**/*search=saving*', lambda route: held.append(route))
                opener = page.locator('[data-tx-search]:visible')
                (opener if opener.count() else page.locator('.tmr-search-input:visible')).first.click()
                page.wait_for_function("document.activeElement.classList.contains('tmr-search-input')")
                page.keyboard.type('saving')
                for _ in range(50):
                    if held:
                        break
                    page.wait_for_timeout(100)
                page.keyboard.press('Control+A')
                page.evaluate("window.oldBox = document.activeElement")
                held.pop().continue_()
                page.wait_for_function("!window.oldBox.isConnected")
                page.wait_for_timeout(300)
                self.assertEqual(page.evaluate("getSelection().toString() || document.activeElement.value.slice(document.activeElement.selectionStart, document.activeElement.selectionEnd)"), 'saving')
                page.keyboard.press('Backspace')
                page.wait_for_url(lambda url: 'search=' not in url)


class SteadyTypingTests(E2ETestCase):
    def test_no_letter_is_lost_however_the_typing_and_the_updates_fall(self):
        user = make_user('steady')
        make_account(user, 'Savings')
        for phone in (False, True):
            for pauses in ((30, 470, 30, 520, 90, 560), (480, 480, 480, 480, 480, 480), (500, 60, 540, 60, 580, 60)):
                with self.subTest(phone=phone, pauses=pauses):
                    page = self.new_page(user, phone=phone)      # (a list remembers its last search)
                    self.open(page, reverse('transfer-list'))
                    opener = page.locator('[data-tx-search]:visible')
                    (opener if opener.count() else page.locator('.tmr-search-input:visible')).first.click()
                    page.wait_for_function("document.activeElement.classList.contains('tmr-search-input')")
                    for letter, pause in zip('saving', pauses):
                        page.keyboard.type(letter)
                        page.wait_for_timeout(pause)
                    page.wait_for_url('**search=saving*')
                    page.wait_for_function(f"({ACTIVE}) === 'saving'", timeout=5000)

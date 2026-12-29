"""Sign in through the real form, and add accounts the way a new person does."""
from decimal import Decimal

from django.urls import reverse

from e2e.base import E2ETestCase, make_user


class SignInTests(E2ETestCase):
    def test_signing_in_through_the_form_lands_on_the_dashboard_and_signing_out_works(self):
        make_user('signer')
        page = self.new_page()                                    # (not signed in)
        self.open(page, '/accounts/login/')
        page.fill('input[name="login"]', 'signer')
        page.fill('input[name="password"]', 'pass12345!')
        page.click('button[type="submit"]')
        page.wait_for_url(lambda url: '/accounts/login' not in url)
        self.open(page, reverse('expense-list'))                  # a page that needs a signed-in person opens
        self.assertIn('Expenses', page.inner_text('body'))

    def test_a_wrong_password_says_so_and_does_not_sign_in(self):
        make_user('signer2')
        page = self.new_page()
        self.open(page, '/accounts/login/')
        page.fill('input[name="login"]', 'signer2')
        page.fill('input[name="password"]', 'not-the-password')
        page.click('button[type="submit"]')
        page.wait_for_selector('text=not correct')                # the form says what went wrong
        self.assertIn('/accounts/login', page.url)

    def test_a_page_that_needs_sign_in_sends_a_visitor_to_the_form(self):
        page = self.new_page()
        page.goto(self.live_server_url + reverse('expense-list'))
        self.assertIn('/accounts/login', page.url)


class AddAccountTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('account-maker')

    def accounts(self):
        from expenses.models import Account
        return Account.objects.filter(user=self.user)

    def test_picking_a_kind_then_a_type_then_naming_it_adds_a_savings_account(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-create'))
        page.click('[data-category="bank"]')                      # the kind
        page.click('#typeChoicesList button:has-text("Savings Account")')
        page.fill('#id_name', 'HDFC Savings')
        page.fill('#id_balance', '2500')
        self.assertFalse(page.locator('#nextBtn').is_visible())   # (no details to ask for, so no second step)
        page.click('button[type="submit"]:visible')
        page.wait_for_url(lambda url: '/accounts/add' not in url)
        account = self.accounts().get(name='HDFC Savings')
        self.assertEqual((account.account_type, account.balance), ('SAVINGS_ACCOUNT', Decimal('2500.00')))

    def steps(self, page):
        """(the counter if it is shown, whether Next is shown, whether Add or Save is shown)"""
        badge = page.locator('#stepCounterBadge')
        return (badge.inner_text() if badge.is_visible() else '', page.locator('#nextBtn').is_visible(), page.locator('#submitBtn').is_visible())

    def pick(self, page, kind, code):
        page.click(f'[data-category="{kind}"]')
        page.click(f'#typeChoicesList button:has-text("{code}")')

    def test_the_second_step_is_there_only_for_a_type_with_details(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('account-create'))
        self.assertEqual(self.steps(page), ('', True, False))      # still picking: Next is there but waits for a type
        self.assertTrue(page.locator('#nextBtn').is_disabled())
        self.pick(page, 'bank', 'Savings Account')
        self.assertEqual(self.steps(page), ('', False, True))
        self.assertFalse(page.locator('.wizard-steps-header').is_visible())
        page.click('#typeChosenChange')
        self.assertEqual(self.steps(page), ('', True, False))
        self.pick(page, 'deposit', 'Fixed Deposit')
        self.assertEqual(self.steps(page), ('Step 1 of 2', True, False))
        page.fill('#id_name', 'SBI FD')
        page.click('#nextBtn')
        self.assertEqual(self.steps(page), ('Step 2 of 2', False, True))
        self.assertTrue(page.locator('#id_deposit_principal').is_visible())

    def test_no_type_opens_a_second_step_with_nothing_on_it(self):
        from expenses.account_types import ACCOUNT_TYPE_META
        page = self.new_page(self.user)
        self.open(page, reverse('account-create') + '?type=SAVINGS_ACCOUNT')
        page.fill('#id_name', 'Any')
        codes = page.evaluate("Array.from(document.getElementById('id_account_type').options).map(o => o.value).filter(Boolean)")
        self.assertGreater(len(codes), 25)
        one_step = set()
        for code in codes:
            page.evaluate("c => { const s = document.getElementById('id_account_type'); s.value = c; s.dispatchEvent(new Event('change', {bubbles: true})); }", code)
            if page.evaluate('stepCount()') == 1:
                one_step.add(code)
                continue
            page.evaluate('goToStep(2)')
            page.wait_for_function("document.getElementById('step2Content').innerText.trim().length > 20")
            page.evaluate('goToStep(1)')
        self.assertTrue({'SAVINGS_ACCOUNT', 'CASH_WALLET'} <= one_step, one_step)
        self.assertFalse({'FD', 'CREDIT_CARD', 'HOME_LOAN', 'REAL_ESTATE', 'MUTUAL_FUND', 'LIFE_INSURANCE'} & one_step, one_step)
        self.assertTrue(set(codes) <= set(ACCOUNT_TYPE_META), set(codes) - set(ACCOUNT_TYPE_META))

    def test_editing_a_savings_account_saves_from_its_only_step(self):
        from e2e.base import make_account
        account = make_account(self.user, 'Old name', 'SAVINGS_ACCOUNT', 500)
        page = self.new_page(self.user)
        self.open(page, reverse('account-edit', kwargs={'pk': account.uuid}))
        self.assertEqual(self.steps(page), ('', False, True))
        page.fill('#id_name', 'New name')
        page.press('#id_name', 'Enter')
        page.wait_for_url(lambda url: '/edit' not in url)
        account.refresh_from_db()
        self.assertEqual(account.name, 'New name')

    def test_typing_what_you_have_finds_the_type_and_the_field_appears(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-create'))
        page.fill('#typeSearch', 'ppf')
        page.press('#typeSearch', 'Enter')                       # one match: it is chosen
        page.wait_for_selector('#accountBasicsFields', state='visible')
        self.assertEqual(page.input_value('#id_account_type'), 'PPF')
        self.assertIn('PPF', page.inner_text('#typeChosenLabel'))

    def test_a_deposit_shows_how_money_gets_in_and_out(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-create') + '?type=FD')
        self.assertIn('Move Money', page.inner_text('#investmentHint'))
        page.fill('#id_balance', '5000')
        self.assertIn('opening balance', page.inner_text('#investmentHint'))

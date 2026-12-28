"""The Accounts page on a phone: everyday accounts first, one row for every other kind, and the actions on an account's own page."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Account

ROOM = 'document.documentElement.scrollWidth - innerWidth'


class AccountsPhoneTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('holder')
        self.bank = make_account(self.user, 'Everyday Bank', 'SAVINGS_ACCOUNT', 5000)
        make_account(self.user, 'Rainy day FD', 'FD', 2000)
        make_account(self.user, 'Old PPF', 'PPF', 3000)

    def phone(self, path=None):
        page = self.new_page(self.user, phone=True)
        self.open(page, path or reverse('account-list'))
        self.assertLessEqual(page.evaluate(ROOM), 0)
        return page

    def names(self, page):
        return page.locator('#accounts-phone .tx-row__title').all_inner_texts()

    def wait_for_names(self, page, expected):
        self.wait_until(lambda: [n.strip() for n in self.names(page)] == expected, f'{expected} is not what is listed')

    def test_a_kind_opens_and_is_searched_sorted_and_left(self):
        page = self.phone()
        self.wait_for_names(page, ['Everyday Bank', 'Fixed-Income'])
        page.click('#accounts-others .tx-row__hit')
        page.wait_for_url('**kind=FIXED_INCOME**')
        self.wait_for_names(page, ['Old PPF', 'Rainy day FD'])
        page.click('[data-tx-search]:visible')
        page.fill('.tmr-search-input', 'rainy')
        self.wait_for_names(page, ['Rainy day FD'])
        self.assertIn('kind=FIXED_INCOME', page.url)
        page.click('.tx-search-cancel')
        self.wait_for_names(page, ['Old PPF', 'Rainy day FD'])
        page.click('[aria-label="Back"]:visible')
        self.wait_for_names(page, ['Everyday Bank', 'Fixed-Income'])

    def test_search_finds_an_account_of_any_kind(self):
        page = self.phone()
        page.click('[data-tx-search]:visible')
        page.fill('.tmr-search-input', 'ppf')
        self.wait_for_names(page, ['Old PPF'])

    def test_an_account_is_pinned_deleted_and_restored(self):
        page = self.phone()
        page.click('#accounts-phone .tx-row__hit')
        page.wait_for_url('**' + reverse('account-detail', args=[self.bank.uuid]))
        page.click('#account-detail-shell .hero-action-btn')
        page.click('#account-detail-shell .dropdown-menu.show button:has-text("Pin")')
        self.wait_until(lambda: Account.objects.get(pk=self.bank.pk).is_pinned, 'the account was not pinned')
        page.wait_for_load_state('load')
        self.open(page, reverse('account-detail', args=[self.bank.uuid]))
        page.click('#account-detail-shell .hero-action-btn')
        page.click('#account-detail-shell .dropdown-menu.show button.text-danger')
        page.wait_for_selector('#deleteModal.show')
        page.locator('#deleteModal button[type="submit"]').click()
        self.wait_until(lambda: not Account.objects.get(pk=self.bank.pk).is_active, 'the account was not deleted')
        page.wait_for_load_state('load')
        self.open(page, reverse('account-list') + '?status=inactive')
        page.click('#accounts-phone .tx-row__hit')
        page.wait_for_url('**' + reverse('account-detail', args=[self.bank.uuid]))
        page.click('#account-detail-shell .hero-action-btn')
        page.click('#account-detail-shell .dropdown-menu.show button:has-text("Restore")')
        self.wait_until(lambda: Account.objects.get(pk=self.bank.pk).is_active, 'the account was not restored')

    def test_a_computer_keeps_its_own_page(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-list'))
        self.assertTrue(page.is_visible('.acx-tiles'))
        self.assertTrue(page.is_visible('.acx-list'))
        self.assertFalse(page.is_visible('#accounts-phone'))

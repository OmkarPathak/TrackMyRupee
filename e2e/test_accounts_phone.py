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

    def test_the_colour_bar_says_what_each_colour_holds_and_adds_up_to_the_net_worth(self):
        make_account(self.user, 'Everyday Card', 'CREDIT_CARD', -1500)
        page = self.phone()
        key = page.evaluate("[...document.querySelectorAll('.acx-key > div')].map(e => [e.querySelector('dt').innerText.trim(), e.querySelector('dd').innerText.trim()])")
        self.assertEqual(key, [['Cash & Bank', '₹5,000'], ['Fixed-Income', '₹5,000'], ['Owed', '−₹1,500']])
        self.assertEqual(page.inner_text('.acx-nw-amount').strip(), '₹8,500')
        dots = page.evaluate("[...document.querySelectorAll('.acx-key .acx-dot')].map(e => getComputedStyle(e).backgroundColor)")
        bar = page.evaluate("[...document.querySelectorAll('.acx-bar span')].map(e => getComputedStyle(e).backgroundColor)")
        self.assertEqual(dots, bar)
        wide = self.new_page(self.user)
        self.open(wide, reverse('account-list'))
        self.assertFalse(wide.locator('.acx-key').is_visible())         # (a computer has its own legend)

    def test_a_cards_ring_lines_up_with_the_icons_and_its_words_fit_inside(self):
        for name, owed in (('Hardly used', -60), ('Full', -12000)):
            card = make_account(self.user, name, 'CREDIT_CARD', owed)
            Account.objects.filter(pk=card.pk).update(credit_limit=10000, credit_card_billing_day=9)
        page = self.phone()
        icon = page.locator('.tx-row', has_text='Everyday Bank').locator('visible=true').locator('.tx-row__icon').bounding_box()
        self.assertEqual(page.locator('.tx-row__ring').count(), 2)
        for ring in page.locator('.tx-row__ring').all():
            box, words = ring.bounding_box(), ring.locator('> span').bounding_box()
            self.assertEqual((box['x'], box['width'], box['height']), (icon['x'], icon['width'], icon['height']))
            self.assertLessEqual(words['width'], 33)                # (the room inside the ring)
        page.locator('.tx-row', has_text='Full').locator('visible=true').locator('.tx-row__hit').click()
        page.wait_for_url('**/accounts/**')

    def test_there_is_room_between_a_filter_and_the_list(self):
        page = self.phone(reverse('account-list') + '?type=FIXED_INCOME&sort=balance_desc')
        page.wait_for_selector('.tmr-chip', state='visible')
        gap = page.evaluate("document.querySelector('.tx-group').getBoundingClientRect().top - document.querySelector('.tmr-chip').getBoundingClientRect().bottom")
        self.assertGreaterEqual(gap, 12)

    def test_search_finds_an_account_of_any_kind(self):
        page = self.phone()
        page.click('[data-tx-search]:visible')
        page.fill('.tmr-search-input', 'ppf')
        self.wait_for_names(page, ['Old PPF'])

    def test_an_account_is_pinned_closed_and_reopened(self):
        page = self.phone()
        page.click('#accounts-phone .tx-row__hit')
        page.wait_for_url('**' + reverse('account-detail', args=[self.bank.uuid]))
        page.click('#account-detail-shell .hero-action-btn')
        page.click('#account-detail-shell .dropdown-menu.show button:has-text("Pin")')
        self.wait_until(lambda: Account.objects.get(pk=self.bank.pk).is_pinned, 'the account was not pinned')
        page.wait_for_load_state('load')
        self.open(page, reverse('account-detail', args=[self.bank.uuid]))
        page.click('#account-detail-shell .hero-action-btn')
        page.click('#account-detail-shell .dropdown-menu.show a:has-text("Close account")')
        page.wait_for_selector('#accountSheet.show')
        page.click('label[for="money_gone"]')
        with page.expect_navigation():
            page.click('#accountSheet button[type="submit"]')
        self.wait_until(lambda: not Account.objects.get(pk=self.bank.pk).is_active, 'the account was not closed')
        page.wait_for_load_state('load')
        self.open(page, reverse('account-list') + '?status=inactive')
        page.click('#accounts-phone .tx-row__hit')
        page.wait_for_url('**' + reverse('account-detail', args=[self.bank.uuid]))
        page.click('[data-closed-note] button')
        page.wait_for_selector('#accountReopen.show')
        page.click('#accountReopen button[type="submit"]')
        self.wait_until(lambda: Account.objects.get(pk=self.bank.pk).is_active, 'the account was not reopened')

    def test_a_computer_keeps_its_own_page(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-list'))
        self.assertTrue(page.is_visible('.acx-tiles'))
        self.assertTrue(page.is_visible('.acx-list'))
        self.assertFalse(page.is_visible('#accounts-phone'))

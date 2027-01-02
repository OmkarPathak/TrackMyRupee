"""The pills of the chosen filters: the value alone, its field named only where the value does not say it, shaped like the inputs."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user


class FilterPillTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('piller')
        self.bank = make_account(self.user, 'Everyday Bank', 'SAVINGS_ACCOUNT', 90000)
        self.other = make_account(self.user, 'Rainy Day', 'SAVINGS_ACCOUNT', 5000)

    def pill(self, page, key):
        return page.locator(f'.tmr-chip[data-filter-key="{key}"]')

    def words(self, page, key):
        return ' '.join(self.pill(page, key).inner_text().split())

    def test_a_pill_shows_its_value_and_still_names_its_field_to_a_screen_reader(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('all-transactions') + '?type=ACCOUNT_TRANSFER')
        self.assertEqual(self.words(page, 'type'), 'Account transfers')
        self.assertEqual(self.pill(page, 'type').locator('.tmr-chip-value-btn').get_attribute('aria-label'), 'Transaction Type: Account transfers')
        self.assertEqual(self.pill(page, 'type').locator('.tmr-chip-remove-btn').get_attribute('aria-label'), 'Remove: Transaction Type')

    def test_a_value_that_does_not_say_what_it_filters_keeps_the_name(self):
        page = self.new_page(self.user)
        self.open(page, reverse('transfer-list') + f'?from_account={self.bank.id}&to_account={self.other.id}&amount_range=500 to 2,000')
        self.wait_until(lambda: self.words(page, 'from_account') == 'From Account Everyday Bank', 'the sending account is not named')
        self.wait_until(lambda: self.words(page, 'to_account') == 'To Account Rainy Day', 'the receiving account is not named')
        self.assertEqual(self.words(page, 'amount_range'), 'Amount 500 to 2,000')

    def test_a_pill_has_the_corners_of_the_search_box(self):
        page = self.new_page(self.user)
        self.open(page, reverse('expense-list') + '?payment_method=UPI')
        corner = 'e => getComputedStyle(e).borderTopLeftRadius'
        self.assertEqual(self.pill(page, 'payment_method').evaluate(corner), page.locator('.tmr-search-box input').first.evaluate(corner))

    def three(self):
        return reverse('transfer-list') + f'?from_account={self.bank.id}&to_account={self.other.id}&amount_range=500 to 2,000'

    def test_three_filters_are_one_line_on_a_phone_and_open_to_the_pills(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, self.three())
        summary, clear, less = page.locator('.tmr-chip-summary'), page.get_by_role('button', name='Clear all'), page.locator('.tmr-chips-less')
        self.wait_until(lambda: ' '.join(summary.inner_text().split()) == '3 filters Everyday Bank, Rainy Day, 500 to 2,000', 'the values are not named')
        self.assertEqual(summary.locator('button').get_attribute('aria-label'),
                         '3 filters. From Account: Everyday Bank, To Account: Rainy Day, Amount: 500 to 2,000')
        self.assertFalse(self.pill(page, 'to_account').is_visible())
        a, b = summary.bounding_box(), clear.bounding_box()
        self.assertLess(abs(a['y'] + a['height'] / 2 - b['y'] - b['height'] / 2), 4)           # one line, all of it on the screen
        self.assertLessEqual(b['x'] + b['width'], page.viewport_size['width'])

        summary.locator('button').tap()
        self.assertTrue(self.pill(page, 'to_account').is_visible())
        self.assertFalse(summary.is_visible())
        less.tap()
        self.assertTrue(summary.is_visible())
        self.assertFalse(less.is_visible())

    def test_opened_pills_stay_open_while_filters_are_taken_off(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, self.three())
        page.locator('.tmr-chip-summary button').tap()
        self.open(page, self.three())
        self.assertTrue(self.pill(page, 'to_account').is_visible())
        self.pill(page, 'amount_range').locator('.tmr-chip-remove-btn').tap()
        self.wait_until(lambda: 'amount_range' not in page.url and self.pill(page, 'amount_range').count() == 0, 'the filter was not taken off')
        self.assertTrue(self.pill(page, 'to_account').is_visible())
        self.assertEqual(page.locator('.tmr-chip-summary').count(), 0)                         # two filters: nothing to fold
        self.open(page, self.three())
        self.assertTrue(page.locator('.tmr-chip-summary').is_visible())

    def test_a_computer_shows_every_pill(self):
        page = self.new_page(self.user)
        self.open(page, self.three())
        for key in ('from_account', 'to_account', 'amount_range'):
            self.assertTrue(self.pill(page, key).is_visible(), key)
        self.assertFalse(page.locator('.tmr-chip-summary').is_visible())
        self.assertFalse(page.locator('.tmr-chips-less').is_visible())


class NamedFromTheStartTests(E2ETestCase):
    """A pill never shows the code a value is stored as (CASH_WALLET, an account's number) before its name."""
    WATCH = """(() => { window.__said = []; const look = () => document.querySelectorAll('.tmr-chip .tmr-chip-text, .tmr-chip-names')
        .forEach(t => { const w = t.textContent.trim(); if (w && !window.__said.includes(w)) window.__said.push(w); });
        new MutationObserver(look).observe(document, {childList: true, subtree: true, characterData: true}); })()"""

    def setUp(self):
        super().setUp()
        self.user = make_user('namer')
        self.bank = make_account(self.user, 'Everyday Bank', 'SAVINGS_ACCOUNT', 90000)
        self.cash = make_account(self.user, 'Purse', 'CASH_WALLET', 5000)
        make_account(self.user, 'Index Fund', 'MUTUAL_FUND', 5000)

    def watched(self, phone=False):
        page = self.new_page(self.user, phone=phone)
        page.add_init_script(self.WATCH)
        return page

    def said(self, page):
        page.wait_for_function("window.__said && window.__said.length")
        page.wait_for_timeout(700)                                            # (long enough for a late answer to change it)
        return page.evaluate('window.__said')

    def test_every_page_opens_with_the_name(self):
        bank = f'account={self.bank.id}'
        pages = [('account-list', 'type=CASH_WALLET', 'Cash Wallet'), ('holding-list', 'type=MUTUAL_FUND', 'Mutual Fund'),
                 ('all-transactions', bank, 'Everyday Bank'), ('expense-list', 'account=none', 'No account'), ('account-list', 'type=CREDIT_CARD', 'Account type'),
                 ('expense-list', bank, 'Everyday Bank'), ('income-list', bank, 'Everyday Bank'), ('recurring-list', bank, 'Everyday Bank'),
                 ('capital-event-list', bank, 'Everyday Bank'), ('home', bank, 'Everyday Bank'), ('analytics', bank, 'Everyday Bank'),
                 ('transfer-list', f'from_account={self.bank.id}', 'Everyday Bank')]
        for phone in (False, True):
            page = self.watched(phone)
            for name, query, label in pages:
                self.open(page, reverse(name) + '?' + query)
                if not page.locator('.tmr-chip').count():
                    self.fail(f'{name} shows no pill')
                words = self.said(page)
                self.assertEqual(len(words), 1, f'{name} phone={phone}: {words}')
                self.assertIn(label.lower(), words[0].lower(), name)
            page.close()

    def test_coming_back_without_the_filter_in_the_address_keeps_the_name(self):
        page = self.watched()
        self.open(page, reverse('account-list') + '?type=CASH_WALLET')
        first = self.said(page)
        self.open(page, reverse('account-list'))
        self.assertEqual(self.said(page), first)

    def test_choosing_a_value_shows_its_name(self):
        page = self.watched()
        self.open(page, reverse('account-list') + '?type=CASH_WALLET')
        name = self.said(page)[0]
        page.click('.tmr-chip[data-filter-key="type"] .tmr-chip-value-btn')
        page.locator('.tmr-popover-menu .tmr-popover-item:has-text("Savings")').last.click()
        page.click('.tmr-popover-footer-btn.done')
        page.wait_for_function("document.querySelector('.tmr-chip-text')?.textContent.includes('+1')")
        page.wait_for_timeout(700)
        self.assertEqual([w for w in page.evaluate('window.__said') if '_' in w], [])
        self.assertTrue(name)

    def test_the_values_of_a_filter_are_asked_for_once(self):
        page = self.new_page(self.user)
        asked = []
        page.on('request', lambda r: '/api/filters/options/' in r.url and asked.append(r.url))
        self.open(page, reverse('account-list') + '?type=CASH_WALLET')
        page.wait_for_timeout(500)
        self.assertEqual(asked, [])                                            # its name came with the page
        pill = '.tmr-chip[data-filter-key="type"] .tmr-chip-value-btn'
        page.hover(pill)
        page.wait_for_timeout(300)
        self.assertEqual(len(asked), 1)                                        # reaching for it asks
        page.click(pill)
        page.locator('.tmr-popover-menu .tmr-popover-item:has-text("Savings")').last.click()
        page.click('.tmr-popover-footer-btn.done')
        page.wait_for_function("document.querySelector('.tmr-chip-text')?.textContent.includes('+1')")
        page.wait_for_load_state('networkidle')
        page.click(pill)
        page.wait_for_selector('.tmr-popover-menu .tmr-popover-item')
        self.assertEqual(len(asked), 1)                                        # the filtered list does not ask again

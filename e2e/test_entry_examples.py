"""The example in the empty box fits it on every screen, and comes back after listening."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user
from e2e.test_voice_and_paste import FAKE_SPEECH, MONEY

FITS = """s => { const i = document.querySelector(s), c = getComputedStyle(i), p = document.createElement('canvas').getContext('2d');
  p.font = c.fontWeight + ' ' + c.fontSize + ' ' + c.fontFamily; return p.measureText(i.placeholder).width <= i.clientWidth; }"""


class EntryExampleTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('examples')
        make_account(self.user, 'ICICI Savings 2041', 'SAVINGS_ACCOUNT', 25000)
        make_account(self.user, 'Pocket Cash', 'CASH_WALLET', 500)

    def shown(self, page, box, words):
        page.wait_for_function('([s, w]) => (document.querySelector(s) || {}).placeholder?.includes(w)', arg=[box, words])
        self.assertTrue(page.evaluate(FITS, box), page.get_attribute(box, 'placeholder'))
        return page.get_attribute(box, 'placeholder')

    def test_it_fits_a_phone_of_any_width(self):
        page = self.new_page(self.user, phone=True)
        for width in (320, 360, 390):
            page.set_viewport_size({'width': width, 'height': 740})
            for kind, words in (('income', 'salary 85000'), ('move', 'to cash')):
                with self.subTest(width=width, kind=kind):
                    self.open(page, reverse('income-list'))
                    page.click('[data-bs-target="#addActionsSheet"]')
                    page.click(f'#addActionsSheet.show [data-money-sheet="{kind}"]')
                    page.wait_for_selector('#tmr-money-sheet.show:not(.showing)')
                    self.shown(page, MONEY + '[data-line]', words)
            with self.subTest(width=width, kind='expense'):
                self.open(page, reverse('expense-create'))
                self.shown(page, '#tmr-quick-input', 'petrol 500')

    def test_the_wide_page_asks_in_the_box_and_a_narrow_one_above_it(self):
        page = self.new_page(self.user)
        self.open(page, reverse('expense-create'))
        self.assertEqual(self.shown(page, '#tmr-quick-input', 'icici'), 'What did you spend on? e.g. petrol 500 icici')

    def test_it_comes_back_after_listening(self):
        page = self.new_page(self.user)
        page.add_init_script(FAKE_SPEECH)
        self.open(page, reverse('expense-create'))
        before = self.shown(page, '#tmr-quick-input', 'icici')
        page.click('#tmr-mic')
        self.assertIn('Listening', page.get_attribute('#tmr-quick-input', 'placeholder'))
        page.click('#tmr-mic')
        self.assertEqual(page.get_attribute('#tmr-quick-input', 'placeholder'), before)

    def test_a_long_account_name_stops_before_the_arrow(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('expense-create'))
        page.click('#tmr-manual')
        page.wait_for_function('document.querySelectorAll("#tmr-account option").length === 2')
        box = page.locator('[data-field="account"] .searchable-select-btn')
        self.assertEqual(box.evaluate('b => getComputedStyle(b).paddingRight'), '28px')
        empty = page.locator('[data-field="category"] .searchable-select-btn')
        self.assertTrue(empty.evaluate('b => b.scrollWidth <= b.clientWidth'), 'Select category is cut off')

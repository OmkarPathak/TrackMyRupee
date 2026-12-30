"""The small movements inside a phone's page (static/js/phone_feel.js): they play, they shift nothing, and they can be switched off."""
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Category, Expense

# every movement that starts, and every layout shift (also those a tap explains, which the browser's own figure leaves out)
WATCH = """
window.__moves = []; window.__shift = 0;
new PerformanceObserver(l => l.getEntries().forEach(e => { window.__shift += e.value; })).observe({type: 'layout-shift', buffered: true});
document.addEventListener('animationstart', e => window.__moves.push(e.animationName), true);
const own = Element.prototype.animate;
Element.prototype.animate = function (...a) { if (this.matches('.tx-row')) window.__moves.push('close-up'); return own.apply(this, a); };
"""


class PhoneFeelTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('feel')
        for name in ('Food', 'Travel'):
            Category.objects.get_or_create(user=self.user, name=name)
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 25000)
        self.today = timezone.localdate()
        for n in range(6):
            Expense.objects.create(user=self.user, amount=Decimal(100 + n), currency='₹', account=self.bank, description=f'Entry {n}', category='Food' if n % 2 else 'Travel',
                                   payment_method='UPI', date=self.today)

    def list(self, **options):
        page = self.new_page(self.user, phone=True)
        if options.get('calm'):
            page.emulate_media(reduced_motion='reduce')
        page.add_init_script(WATCH)
        self.open(page, reverse('expense-list'))
        return page

    def feel(self, page):
        return [m for m in page.evaluate('window.__moves') if m.startswith('feel') or m == 'close-up']

    def delete(self, page):
        page.locator('.tx-row', has_text='Entry 3').locator('[data-tx-open]').click()
        page.locator('#txSheet.show button:has-text("Delete")').click()
        page.locator('#deleteModal.show #deleteModalConfirmBtn').click()
        page.wait_for_function("!document.querySelector('.tx-panel').textContent.includes('Entry 3')")

    def test_nothing_moves_while_the_page_loads(self):
        page = self.list()
        page.wait_for_timeout(400)
        self.assertEqual(self.feel(page), [])

    def test_the_other_rows_close_up_after_a_delete(self):
        page = self.list()
        self.delete(page)
        page.wait_for_function("window.__moves.includes('close-up') && window.__moves.includes('feel-fade')")          # (the total changed too)
        page.wait_for_timeout(400)
        self.assertEqual(page.eval_on_selector_all('.tx-panel .tx-row', 'els => els.filter(e => getComputedStyle(e).transform !== "none").length'), 0)

    def test_nothing_moves_for_someone_who_asked_for_less(self):
        page = self.list(calm=True)
        self.delete(page)
        page.locator('#mobileSelectToggle').click()
        page.wait_for_timeout(300)
        self.assertEqual(self.feel(page), [])

    def test_an_added_entry_is_tinted_once(self):
        page = self.list()
        Expense.objects.create(user=self.user, amount=Decimal('55'), currency='₹', account=self.bank, description='Just added', category='Food', payment_method='UPI', date=self.today)
        page.reload()
        page.wait_for_selector('.feel-new')
        self.assertIn('Just added', page.locator('.feel-new').inner_text())
        self.assertEqual(page.locator('.feel-new').count(), 1)
        page.reload()
        page.wait_for_timeout(300)
        self.assertEqual(page.locator('.feel-new').count(), 0)

    def test_the_ticks_slide_in(self):
        page = self.list()
        page.locator('#mobileSelectToggle').click()
        page.wait_for_function("window.__moves.includes('feel-tick')")

    def test_the_calendars_switch_has_one_thumb_under_the_chosen_side(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('calendar'))
        thumb = "() => { const v = document.querySelector('.cal-view'); return new DOMMatrix(getComputedStyle(v, '::before').transform).e; }"
        self.assertEqual(page.evaluate(thumb), 0)
        page.locator('.cal-view button').last.click()
        page.wait_for_timeout(350)
        gap = page.evaluate("() => { const b = document.querySelectorAll('.cal-view button'); return b[1].offsetLeft - b[0].offsetLeft; }")
        self.assertAlmostEqual(page.evaluate(thumb), gap, delta=1)

    def test_a_message_leaves_an_open_sheets_buttons_free(self):
        page = self.list()
        self.delete(page)
        page.wait_for_selector('.tmr-toast.show')
        place = "() => { const r = document.querySelector('.tmr-toast.show').getBoundingClientRect(); return [r.top, r.bottom]; }"
        self.assertGreater(page.evaluate(place)[0], page.viewport_size['height'] / 2)      # above the bottom bar
        page.locator('.tx-row', has_text='Entry 4').locator('[data-tx-open]').click()
        page.wait_for_selector('#txSheet.show')
        page.wait_for_timeout(350)
        self.assertLess(page.evaluate(place)[1], page.locator('#txSheet').bounding_box()['y'])
        page.locator('#txSheet.show button:has-text("Delete")').click()        # (a covered button would not take the click)
        page.wait_for_selector('#deleteModal.show')

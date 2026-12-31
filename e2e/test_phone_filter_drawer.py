"""On a phone: the filter drawer opens at the tap, not once the server has answered, and the insight line keeps the same gap on every page."""
import uuid
from types import SimpleNamespace
from unittest import mock

from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Category, Expense, SavingsGoal

# The answers about a filter's values wait until the test lets them through. The hold is a gate the test opens
# and shuts (arm/release below), so it works whether applying a filter reloads the page or swaps it in place,
# and so a filter whose request the slower CI machine fires a moment late is still caught by the same gate.
HOLD = """
if (!window.__gate) {
    window.__gate = {hold: true, held: []};
    const real = window.fetch;
    window.fetch = (url, ...more) => (String(url).includes('/api/filters/options') && window.__gate.hold)
        ? new Promise(go => window.__gate.held.push(go)).then(() => real(url, ...more)) : real(url, ...more);
}
"""
GAPS = """above => {
    const strip = document.querySelector('.insight-strip').getBoundingClientRect(), box = document.querySelector(above).getBoundingClientRect();
    return Math.round(strip.top - box.bottom);
}"""


class PhoneFilterDrawerTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('drawer')
        self.bank = make_account(self.user, 'HDFC Bank', balance=9000)
        for what in ('Food', 'Travel'):
            Expense.objects.create(user=self.user, amount=100, base_amount=100, currency='₹', account=self.bank, description=what, category=what,
                                   date=timezone.localdate())
        self.page = self.new_page(self.user, phone=True)

    @staticmethod
    def _arm(page):
        """Hold the next request for a filter's values (and forget any still held from before)."""
        page.evaluate("if (window.__gate) { window.__gate.hold = true; window.__gate.held = []; }")

    @staticmethod
    def _release(page):
        """Let the held requests through, and any that start from here on."""
        page.evaluate("if (window.__gate) { window.__gate.hold = false; window.__gate.held.splice(0).forEach(go => go()); }")

    def test_it_opens_before_the_values_arrive_and_then_fills_in(self):
        page = self.page
        page.add_init_script(HOLD)
        self.open(page, reverse('expense-list'))
        page.locator('[data-tx-filter]:visible').first.click()
        category = page.locator('.tmr-sheet-group', has_text='Category')
        category.wait_for(timeout=3000)
        page.wait_for_function('window.__gate.held.length > 0')          # nothing has been answered yet
        category.locator('.tmr-sheet-head').click()
        self.assertIn('Loading options', category.inner_text())
        self._release(page)
        category.locator('.tmr-sheet-chip', has_text='Travel').click()
        self.assertEqual(category.locator('.tmr-sheet-chosen').inner_text(), 'Travel')
        page.click('.tmr-sheet-apply')
        page.wait_for_url('**category=Travel*')
        self.wait_until(lambda: page.locator('.tx-row:visible').count() == 1, 'the list was not narrowed to one entry')
        self.assertIn('Travel', page.locator('.tx-row:visible').inner_text())

        # opened again with a choice made: it is named, and its section is the open one, once its values are here
        self._arm(page)
        page.locator('[data-tx-filter]:visible').first.click()
        page.wait_for_function('window.__gate.held.length > 0')
        self._release(page)
        page.locator('.tmr-sheet-group', has_text='Category').locator('.tmr-sheet-head[aria-expanded="true"]').wait_for()
        self.assertEqual(page.locator('.tmr-sheet-chip[data-value="Travel"][aria-pressed="true"]').count(), 1)

    def test_closing_it_while_it_waits_leaves_nothing_behind(self):
        page = self.page
        page.add_init_script(HOLD)
        self.open(page, reverse('expense-list'))
        page.locator('[data-tx-filter]:visible').first.click()
        page.locator('.tmr-filter-sheet .btn-close-drawer').click()
        self._release(page)
        page.wait_for_timeout(300)
        self.assertEqual(page.locator('.tmr-popover-menu, .tmr-popover-backdrop').count(), 0)

    def test_the_insight_line_keeps_the_same_gap(self):
        Category.objects.update_or_create(user=self.user, name='Food', defaults={'limit': 5000})
        SavingsGoal.objects.create(user=self.user, name='Goa trip', target_amount=40000, currency='₹')

        def line(request, modules):
            insight = SimpleNamespace(icon='graph-up', tone='neutral', title='What moved', message='Up a little', cta_url='', key='x')
            return render_to_string('expenses/partials/_insight_strip.html', {'items': [SimpleNamespace(insight=insight, state_uuid=uuid.uuid4(), locked=True)]})
        with mock.patch('expenses.insights.context_processors.is_engine_on', return_value=True), \
                mock.patch('expenses.insights.views.strip_for_page', side_effect=line):
            for name, above in (('account-list', '.acx-nw'), ('budget', '.bdx-hero'), ('goal-list', '.alert[data-tmr-hint]')):
                self.open(self.page, reverse(name))
                self.assertEqual(self.page.evaluate(GAPS, above), 16, name)
            title, period = self.page_gap('budget', '.bdx-title', '.tx-period'), self.page_gap('expense-list', 'main h1', '.tx-figure__period')
            self.assertAlmostEqual(title, period, delta=3)

    def page_gap(self, name, title, line):
        """From the page's title to the words of the line under it."""
        self.open(self.page, reverse(name))
        return self.page.evaluate("""([title, line]) => {
            const words = document.createRange(), own = document.createRange();
            words.selectNodeContents([...document.querySelectorAll(line)].find(e => e.offsetParent));
            own.selectNodeContents([...document.querySelectorAll(title)].find(e => e.offsetParent));
            return words.getBoundingClientRect().top - own.getBoundingClientRect().bottom;
        }""", [title, line])

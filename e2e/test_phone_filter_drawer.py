"""On a phone: the filter drawer opens at the tap, not once the server has answered, and the insight line keeps the same gap on every page."""
import uuid
from types import SimpleNamespace
from unittest import mock

from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Category, Expense, SavingsGoal

# the answers about a filter's values wait until the test lets them through
HOLD = """
window.__held = [];
const real = window.fetch;
window.fetch = (url, ...more) => String(url).includes('/api/filters/options')
    ? new Promise(go => window.__held.push(go)).then(() => real(url, ...more)) : real(url, ...more);
"""
RELEASE = 'window.__held.splice(0).forEach(go => go())'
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

    def test_it_opens_before_the_values_arrive_and_then_fills_in(self):
        page = self.page
        page.add_init_script(HOLD)
        self.open(page, reverse('expense-list'))
        page.locator('[data-tx-filter]:visible').first.click()
        category = page.locator('.tmr-sheet-group', has_text='Category')
        category.wait_for(timeout=3000)
        page.wait_for_function('window.__held.length > 0')              # nothing has been answered yet
        category.locator('.tmr-sheet-head').click()
        self.assertIn('Loading options', category.inner_text())
        page.evaluate(RELEASE)
        category.locator('.tmr-sheet-chip', has_text='Travel').click()
        self.assertEqual(category.locator('.tmr-sheet-chosen').inner_text(), 'Travel')
        page.click('.tmr-sheet-apply')
        page.wait_for_url('**category=Travel*')
        self.wait_until(lambda: page.locator('.tx-row:visible').count() == 1, 'the list was not narrowed to one entry')
        self.assertIn('Travel', page.locator('.tx-row:visible').inner_text())

        # opened again with a choice made: it is named, and its section is the open one, once its values are here
        page.locator('[data-tx-filter]:visible').first.click()
        page.wait_for_function('window.__held.length > 0')
        page.evaluate(RELEASE)
        page.locator('.tmr-sheet-group', has_text='Category').locator('.tmr-sheet-head[aria-expanded="true"]').wait_for()
        self.assertEqual(page.locator('.tmr-sheet-chip[data-value="Travel"][aria-pressed="true"]').count(), 1)

    def test_closing_it_while_it_waits_leaves_nothing_behind(self):
        page = self.page
        page.add_init_script(HOLD)
        self.open(page, reverse('expense-list'))
        page.locator('[data-tx-filter]:visible').first.click()
        page.locator('.tmr-filter-sheet .btn-close-drawer').click()
        page.evaluate(RELEASE)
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

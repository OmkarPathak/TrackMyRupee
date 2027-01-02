"""A computer's detailed Home: the tabs beside what was always there, and the card someone new starts from."""
from datetime import timedelta
from decimal import Decimal as D

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Expense


class AdditionsTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('computer-home')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 200000)

    def home(self, user=None):
        page = self.new_page(user or self.user)
        self.open(page, reverse('home') + '?view=detailed')
        return page

    def spend(self, amount, when, name):
        Expense.objects.create(user=self.user, account=self.bank, amount=D(amount), date=when, category='Food', description=name)

    def test_day_by_day_opens_first_and_the_running_total_is_a_tap_away(self):
        today = timezone.localdate()
        self.spend(500, today, 'Lunch')
        self.spend(2500, today.replace(day=1), 'Rent share')
        self.spend(900, (today.replace(day=1) - timedelta(days=1)).replace(day=1), 'Dinner')
        page = self.home()
        self.assertTrue(page.locator('#trendChart').is_visible())
        self.assertFalse(page.locator('#trend-total-panel').is_visible())
        page.click('#trend-total-tab-btn')
        page.wait_for_selector('#trend-total-panel .pr-plot__line', state='attached')
        page.wait_for_function("() => getComputedStyle(document.querySelector('#trend-total-panel')).opacity === '1'")
        self.assertFalse(page.locator('#trendChart').is_visible())
        box = page.evaluate("""() => {const r = e => e.getBoundingClientRect(), card = r(document.querySelector('#trend-total-panel').closest('.card'));
            const svg = r(document.querySelector('#trend-total-panel .pr-plot svg'));
            const texts = [...document.querySelectorAll('#trend-total-panel .pr-plot__text, #trend-total-panel .pr-axis span')].map(r);
            return {height: svg.height, width: svg.width, stroke: getComputedStyle(document.querySelector('#trend-total-panel .pr-plot__line')).strokeWidth,
                    inside: texts.every(t => t.left >= card.left && t.right <= card.right && t.bottom <= card.bottom)}}""")
        self.assertGreater(box['height'], 150)
        self.assertGreater(box['width'], 300)
        self.assertEqual(box['stroke'], '2.5px')
        self.assertTrue(box['inside'], box)
        page.click('#trend-days-tab-btn')
        page.wait_for_function("() => document.querySelector('#trendChart').offsetHeight > 100")

    def test_the_biggest_expenses(self):
        today = timezone.localdate()
        for amount, name in ((500, 'Lunch'), (2500, 'Rent share')):
            self.spend(amount, today, name)
        page = self.home()
        self.assertFalse(page.locator('#biggest-panel').is_visible())
        page.click('#biggest-tab-btn')
        page.wait_for_selector('#biggest-panel a')
        rows = page.locator('#biggest-panel a').all_inner_texts()
        self.assertIn('Rent share', rows[0])
        self.assertIn('₹2,500', rows[0])

    def test_someone_new_adds_the_first_expense_from_the_one_card(self):
        page = self.home()
        self.assertEqual(page.locator('#starting-card').count(), 1)
        self.assertEqual(page.locator('#starting-card svg[data-scene="slices"]').count(), 1)
        page.click('#starting-card a')
        page.wait_for_selector('#tmr-day-drawer.show')

    @override_settings(INSIGHTS_ENGINE_MODE='on')
    def test_someone_new_reads_the_whole_insights_card_without_scrolling_it(self):
        page = self.home(make_user('brand-new'))
        page.wait_for_selector('#insights-panel .tmr-blank', state='visible')
        for width in (992, 1200, 1360, 1920):
            page.set_viewport_size({'width': width, 'height': 900})
            room, needed = page.evaluate("() => {const b = document.querySelector('.insights-card .card-body'); return [b.clientHeight, b.scrollHeight]}")
            self.assertLessEqual(needed, room, f'cut off at {width}')

    def test_a_phone_is_as_it_was(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('home') + '?view=detailed')
        self.assertFalse(page.locator('#starting-card').is_visible())
        self.assertTrue(page.locator('.pr-none').is_visible())

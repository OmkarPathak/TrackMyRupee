"""The phone's frame in a real browser: the title bar, the way back, full-screen forms, and how pages move."""
from django.urls import reverse
from django.utils import timezone

from .base import E2ETestCase, make_account, make_user
from expenses.models import Category, Expense, Notification, UserProfile


class PhoneShellTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user()
        self.account = make_account(self.user, 'Salary bank')
        Category.objects.get_or_create(user=self.user, name='Food')
        for n in range(25):
            self.expense = Expense.objects.create(user=self.user, date=timezone.localdate(), amount=100 + n, description=f'Lunch {n}', category='Food', account=self.account, currency='₹')

    def phone(self, name, *args, **kw):
        page = self.new_page(self.user, phone=True, **kw)
        self.open(page, reverse(name, args=args))
        return page

    def test_the_name_joins_the_bar_once_the_heading_has_scrolled_away(self):
        page = self.phone('all-transactions')
        self.assertFalse(page.locator('.phone-bar').is_visible())
        page.evaluate('window.scrollTo(0, 500)')
        page.wait_for_selector('.phone-bar.is-on')
        self.assertEqual(page.locator('.phone-bar__title').inner_text(), 'All Transactions')
        page.evaluate('window.scrollTo(0, 0)')
        page.wait_for_selector('.phone-bar:not(.is-on)', state='attached')

    def test_search_from_the_bar(self):
        page = self.phone('all-transactions')
        page.evaluate('window.scrollTo(0, 500)')
        page.locator('.phone-bar.is-on [data-tx-search]').click()
        box = page.locator('.tmr-search-input')
        page.wait_for_function("document.activeElement.classList.contains('tmr-search-input')")
        page.wait_for_timeout(300)
        self.assertGreaterEqual(box.bounding_box()['y'], 0)
        page.keyboard.type('Lunch 7')
        page.wait_for_function("document.querySelectorAll('#mobileGridView .tx-row').length === 1")

    def test_filter_from_the_bar(self):
        page = self.phone('all-transactions')
        page.evaluate('window.scrollTo(0, 500)')
        page.locator('.phone-bar.is-on [data-tx-filter]').click()
        page.wait_for_timeout(500)
        self.assertGreater(page.locator('.tmr-popover:visible, .tmr-filter-menu:visible, .offcanvas.show, [class*="tmr-"][class*="sheet"]:visible, .dropdown-menu.show').count(), 0)

    def test_the_way_back(self):
        page = self.phone('account-detail', self.account.uuid)
        page.locator('.phone-bar__back').click()
        page.wait_for_url('**' + reverse('account-list'))

    def test_a_form_fills_the_screen_and_its_button_stays_in_reach(self):
        page = self.phone('expense-edit', self.expense.uuid)
        self.assertFalse(page.locator('.mobile-bottom-nav').is_visible())
        for _ in range(2):
            box = page.locator('.phone-form-actions button[type=submit]').bounding_box()
            self.assertGreater(box['y'], 700)
            self.assertLessEqual(box['y'] + box['height'], 844)
            self.assertLess(page.locator('.phone-form-head').bounding_box()['y'], 1)
            page.evaluate('window.scrollTo(0, 9999)')
        # the last field is not underneath the button
        last = page.locator('#expense-refunds').bounding_box()
        self.assertLessEqual(last['y'] + last['height'], page.locator('.phone-form-actions').bounding_box()['y'])

    def test_closing_an_untouched_form_asks_nothing(self):
        page = self.phone('expense-edit', self.expense.uuid)
        page.locator('main [name=amount]').click()          # looked at, not changed
        page.locator('main [name=description]').click()
        page.locator('.phone-form-actions a.btn-action-cancel').click()
        page.wait_for_url('**' + reverse('expense-list'))

    def test_closing_a_changed_form_asks_first(self):
        page = self.phone('expense-edit', self.expense.uuid)
        page.locator('main [name=description]').fill('Dinner')
        close = page.locator('.phone-form-actions a.btn-action-cancel')
        close.click()
        page.wait_for_selector('#phoneDiscardModal.show')
        page.wait_for_timeout(700)        # the page loader appears a moment after a tapped link: not over the question
        self.assertEqual(page.locator('#skeleton-loader-overlay, #tmr-fallback-loader').count(), 0)
        self.assertFalse(page.evaluate("document.getElementById('global-progress-bar')?.classList.contains('active') || false"))
        page.get_by_role('button', name='Keep editing').click()
        page.wait_for_selector('#phoneDiscardModal', state='hidden')
        self.assertEqual(page.locator('main [name=description]').input_value(), 'Dinner')
        close.click()
        page.locator('#phoneDiscardModal.show [data-phone-discard]').click()
        page.wait_for_url('**' + reverse('expense-list'))
        self.expense.refresh_from_db()
        self.assertNotEqual(self.expense.description, 'Dinner')

    def test_saving_from_the_bar(self):
        page = self.phone('expense-edit', self.expense.uuid)
        page.locator('main [name=description]').fill('Dinner')
        page.locator('.phone-form-actions button[type=submit]').click()
        page.wait_for_url('**' + reverse('expense-list') + '**')
        self.expense.refresh_from_db()
        self.assertEqual(self.expense.description, 'Dinner')

    def test_a_large_amount_is_not_cut_off(self):
        page = self.phone('income-create')
        amount = page.locator('main [name=amount]')
        amount.fill('1500000.00')
        amount.blur()
        self.assertLessEqual(amount.evaluate('e => e.scrollWidth - e.clientWidth'), 1)

    def test_which_way_pages_move(self):
        page = self.new_page(self.user, phone=True)
        page.add_init_script("""
            new MutationObserver(() => { const m = document.documentElement && document.documentElement.dataset.phoneMotion;
                if (m) sessionStorage.setItem('seen', m); }).observe(document, {attributes: true, subtree: true, attributeFilter: ['data-phone-motion']});""")
        self.open(page, reverse('account-list'))

        def go(url):
            # (a busy machine can put the loading placeholder up; then the next page fades in, which the test below is about)
            page.evaluate("url => { window.showSkeletonLoader = () => {}; sessionStorage.removeItem('seen'); const a = document.createElement('a'); a.href = url; document.body.append(a); a.click(); }", url)
            page.wait_for_url('**' + url)
            page.wait_for_function("sessionStorage.getItem('seen')")
            return page.evaluate("sessionStorage.getItem('seen')")
        self.assertEqual(go(reverse('account-detail', args=[self.account.uuid])), 'forward')
        self.assertEqual(go(reverse('account-list')), 'back')
        self.assertEqual(go(reverse('income-create')), 'up')
        self.assertEqual(go(reverse('account-list')), 'down')
        self.assertEqual(go(reverse('all-transactions')), 'swap')

    def test_nothing_starts_to_move_on_the_way_out(self):
        """A page that does not move cannot finish a movement the last page began: the browser reports that as an error there."""
        for way, going in (('signed out', "document.querySelector('form[action$=\"/logout/\"]').requestSubmit()"),
                           ('signed out elsewhere', f"location.href = '{reverse('account-list')}'")):
            with self.subTest(way):
                page = self.new_page(self.user, phone=True)
                page.on('dialog', lambda d: d.accept())
                page.add_init_script("""addEventListener('pageswap', e => { if (!e.viewTransition) return;
                    const skip = e.viewTransition.skipTransition.bind(e.viewTransition);
                    sessionStorage.setItem('began', 'yes');
                    e.viewTransition.skipTransition = () => { sessionStorage.setItem('began', 'given up'); skip(); }; });""")
                self.open(page, reverse('profile-settings'))
                if 'elsewhere' in way:
                    page.context.clear_cookies()
                with page.expect_navigation():
                    page.evaluate(going)
                self.assertEqual(page.evaluate("sessionStorage.getItem('began')"), 'given up', page.url)

    def test_a_slow_page_fades_in_over_the_placeholder(self):
        page = self.new_page(self.user, phone=True)
        page.add_init_script("""
            new MutationObserver(() => { const m = document.documentElement && document.documentElement.dataset.phoneMotion;
                if (m) sessionStorage.setItem('seen', m); }).observe(document, {attributes: true, subtree: true, attributeFilter: ['data-phone-motion']});""")
        self.open(page, reverse('account-detail', args=[self.account.uuid]))
        page.evaluate("window.showSkeletonLoader(null)")
        page.evaluate("url => { location.href = url; }", reverse('account-list'))
        page.wait_for_url('**' + reverse('account-list'))
        page.wait_for_function("sessionStorage.getItem('seen')")
        self.assertEqual(page.evaluate("sessionStorage.getItem('seen')"), 'swap')

    def test_a_long_notifications_drawer_fits_the_screen_and_scrolls(self):
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        for n in range(9):
            Notification.objects.create(user=self.user, title=f'Payment number {n} is due', slug=f'due-{n}', notification_type='RECURRING', link='/',
                                        message='Your subscription is due tomorrow. Keep enough balance in the account.')
        page = self.phone('home')
        page.click('#simple-bell')
        page.wait_for_selector('#notificationsSheet.show')
        page.wait_for_timeout(500)
        self.assertGreater(page.locator('#notificationsSheet').bounding_box()['y'], 0)
        self.assertGreater(page.locator('#notificationsSheet .btn-close-drawer').bounding_box()['y'], 0)
        finger = page.context.new_cdp_session(page)
        for _ in range(5):
            finger.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': 195, 'y': 600}]})
            for y in range(580, 180, -20):
                finger.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [{'x': 195, 'y': y}]})
                page.wait_for_timeout(16)
            finger.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
            page.wait_for_timeout(200)
        page.wait_for_timeout(500)
        oldest = page.locator('#notificationsSheet .tmr-alert').last.bounding_box()
        buttons = page.locator('#notificationsSheet [data-notification-read-all]').bounding_box()
        self.assertLessEqual(oldest['y'] + oldest['height'], buttons['y'])
        self.assertLessEqual(buttons['y'] + buttons['height'], page.locator('.mobile-bottom-nav .mobile-nav-capsule').bounding_box()['y'])

    def test_choosing_rows_moves_nothing(self):
        for name, row, count in (('expense-list', '.expense-checkbox', '.tx-figure__count'), ('category-list', '.category-checkbox', '#categoryCount')):
            for width in (390, 320):
                with self.subTest(page=name, width=width):
                    page = self.new_page(self.user, phone=True)
                    page.set_viewport_size({'width': width, 'height': 700})
                    self.open(page, reverse(name))
                    # (once the button has sprung back from being pressed: that is drawn smaller, and takes no other room)
                    where = lambda: page.evaluate("""async () => {
                        await Promise.all(document.querySelector('#mobileSelectToggle').getAnimations().map(a => a.finished.catch(() => {})));
                        return [...document.querySelectorAll('#mobileSelectToggle, #mobileGridView .tx-row')].map(e => { const r = e.getBoundingClientRect(); return [r.top, r.height, r.width]; });
                    }""")
                    before = where()
                    self.assertFalse(page.locator('#selectAllMobile').is_visible())
                    page.click('#mobileSelectToggle')
                    self.assertEqual(where(), before)
                    self.assertTrue(page.locator(count).first.is_visible())
                    # Select All and Cancel are side by side at the right, clear of the count
                    choose, cancel = page.locator('#mobileSelectAllRow').bounding_box(), page.locator('.tmr-select-on').bounding_box()
                    self.assertLess(abs(choose['y'] + choose['height'] / 2 - cancel['y'] - cancel['height'] / 2), 2)
                    self.assertLessEqual(choose['x'] + choose['width'], cancel['x'])
                    shown = page.evaluate("s => { const e = document.querySelector(s), r = document.createRange(); r.selectNodeContents(e); const m = e.querySelector('.tx-figure__more'); if (m) r.setEndBefore(m); return Math.max(...[...r.getClientRects()].map(b => b.right)); }", count)
                    self.assertLess(shown, choose['x'])
                    self.assertIn('Cancel', page.locator('#mobileSelectToggle').inner_text())
                    page.click('#selectAllMobile')
                    self.assertTrue(page.locator('#mobileGridView ' + row).first.is_checked())
                    self.assertEqual(where(), before)
                    page.click('#mobileSelectToggle')
                    self.assertFalse(page.locator('#mobileGridView ' + row).first.is_checked())
                    page.close()

    def test_desktop_has_none_of_it(self):
        page = self.new_page(self.user)
        self.open(page, reverse('expense-edit', args=[self.expense.uuid]))
        page.locator('main [name=description]').fill('Dinner')
        self.assertEqual(page.locator('.phone-form-actions').evaluate('e => getComputedStyle(e).position'), 'static')
        page.get_by_role('link', name='Cancel').click()      # straight out, as before
        page.wait_for_url('**' + reverse('expense-list'))
        self.open(page, reverse('account-detail', args=[self.account.uuid]))
        self.assertFalse(page.locator('.phone-bar').is_visible())

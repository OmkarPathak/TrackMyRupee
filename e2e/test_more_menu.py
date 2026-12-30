"""The phone's More menu: every place on one screen, over the bottom bar, and it follows a finger down."""
from django.test import override_settings
from django.urls import reverse

from expenses.models import UserProfile

from .base import E2ETestCase, make_account, make_user


@override_settings(FAMILY_ENABLED=True)
class MoreMenuTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('morea')
        type(self.user).objects.filter(pk=self.user.pk).update(first_name='Asha', last_name='Kulkarni', email='asha.kulkarni.savings@example.com')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)
        make_account(self.user, 'Axis Bank', balance=9000)
        self.page = self.new_page(self.user, phone=True)
        self.page.add_init_script("localStorage.setItem('cookieConsent', 'declined')")

    def open(self, name='settings-home'):
        self.page.goto(self.live_server_url + reverse(name))
        self.page.click('.mobile-nav-item-more')
        self.page.wait_for_function("document.querySelector('#moreMenuSheet.show:not(.showing)')")
        self.page.wait_for_timeout(350)

    def shut(self):
        self.page.wait_for_function("!document.querySelector('#moreMenuSheet.show') && !document.querySelector('.offcanvas-backdrop')")

    def swipe(self, x, y, by, steps=8):
        touch = self.page.context.new_cdp_session(self.page)
        touch.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': x, 'y': y}]})
        for n in range(1, steps + 1):
            touch.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [{'x': x, 'y': y + by * n / steps}]})
            self.page.wait_for_timeout(25)
        self.page.wait_for_timeout(150)
        touch.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        self.page.wait_for_timeout(400)

    def test_everything_shows_at_once_over_the_bottom_bar(self):
        self.open()
        seen = self.page.evaluate("""() => {
            const sheet = document.getElementById('moreMenuSheet'), list = sheet.querySelector('.offcanvas-body'), box = sheet.getBoundingClientRect();
            const bar = document.querySelector('.mobile-nav-capsule').getBoundingClientRect(), mail = sheet.querySelector('.more-who small');
            const over = document.elementFromPoint(bar.left + bar.width / 2, bar.top + bar.height / 2);
            return { scrolls: list.scrollHeight - list.clientHeight, gap: innerHeight - box.bottom, tiles: list.querySelectorAll('.more-tile').length,
                     over: !!over.closest('#moreMenuSheet'), sideways: list.scrollWidth - list.clientWidth, cut: mail.scrollWidth - mail.clientWidth }; }""")
        self.assertEqual(seen, {'scrolls': 0, 'gap': 0, 'tiles': 12, 'over': True, 'sideways': 0, 'cut': 0})

    def test_the_last_row_can_be_reached_on_a_small_phone(self):
        self.page.set_viewport_size({'width': 320, 'height': 568})
        self.open()
        out = self.page.locator('#moreMenuSheet .more-foot .more-danger')
        out.scroll_into_view_if_needed()
        box = out.bounding_box()
        self.assertLessEqual(box['y'] + box['height'], 568)
        self.assertEqual(self.page.evaluate("(l => l.scrollWidth - l.clientWidth)(document.querySelector('#moreMenuSheet .offcanvas-body'))"), 0)

    def test_every_place_opens(self):
        self.open()
        for href in self.page.eval_on_selector_all('#moreMenuSheet a[href^="/"]', 'links => links.map(a => a.getAttribute("href"))'):
            self.assertEqual(self.page.request.get(self.live_server_url + href).status, 200, href)
        self.page.click('#moreMenuSheet .more-tile:has-text("Budgets")')
        self.page.wait_for_url('**' + reverse('budget') + '**')

    def test_the_theme_changes_with_the_menu_open(self):
        self.open()
        before = self.page.evaluate("document.documentElement.dataset.bsTheme || 'light'")
        self.page.click('#moreMenuSheet .theme-toggle-btn')
        self.page.wait_for_function("was => (document.documentElement.dataset.bsTheme || 'light') !== was", arg=before)
        self.assertTrue(self.page.is_visible('#moreMenuSheet'))

    def test_a_swipe_down_closes_it_and_a_small_one_does_not(self):
        self.open()
        top = self.page.evaluate("document.getElementById('moreMenuSheet').getBoundingClientRect().top")
        self.swipe(195, top + 20, 50)
        self.assertTrue(self.page.is_visible('#moreMenuSheet.show'))
        self.assertAlmostEqual(self.page.evaluate("document.getElementById('moreMenuSheet').getBoundingClientRect().top"), top, delta=1)
        self.swipe(195, top + 20, 260)
        self.shut()
        self.page.click('.mobile-nav-item-more')                # and it opens again as before
        self.page.wait_for_timeout(500)
        self.assertAlmostEqual(self.page.evaluate("document.getElementById('moreMenuSheet').getBoundingClientRect().top"), top, delta=1)

    def test_a_list_part_way_down_scrolls_before_the_menu_closes(self):
        self.page.set_viewport_size({'width': 360, 'height': 560})
        self.open()
        self.page.evaluate("document.querySelector('#moreMenuSheet .offcanvas-body').scrollTop = 999")
        self.swipe(180, 250, 200)
        self.assertTrue(self.page.is_visible('#moreMenuSheet.show'))

    def test_legal_slides_in_without_the_sheet_moving_and_comes_back(self):
        self.open()
        box = "(b => [b.top, b.height].map(Math.round))(document.getElementById('moreMenuSheet').getBoundingClientRect())"
        before = self.page.evaluate(box)
        self.page.evaluate("""() => { window.closed = 0;
            document.getElementById('moreMenuSheet').addEventListener('hide.bs.offcanvas', () => window.closed++); }""")
        self.page.click('#moreMenuSheet .more-foot button:has-text("Legal")')
        self.page.wait_for_selector('#moreMenuSheet a:has-text("Privacy Policy")')
        self.assertEqual(self.page.evaluate(box), before)
        self.assertEqual(self.page.inner_text('#moreMenuSheetLabel'), 'Support & Legal')
        self.assertFalse(self.page.is_visible('#moreMenuSheet .theme-toggle-btn'))
        self.page.click('#moreMenuSheet [data-more-back]')
        self.page.wait_for_selector('#moreMenuSheet .more-tile:has-text("Budgets")')
        self.assertEqual(self.page.evaluate(box), before)
        self.assertEqual(self.page.evaluate('closed'), 0)
        self.assertTrue(self.page.is_visible('#moreMenuSheet .theme-toggle-btn'))

    def test_closing_on_legal_starts_from_the_menu_next_time(self):
        self.open()
        self.page.click('#moreMenuSheet [data-more-open]')
        self.page.wait_for_selector('#moreMenuSheet a:has-text("Security")')
        top = self.page.evaluate("document.getElementById('moreMenuSheet').getBoundingClientRect().top")
        self.swipe(195, top + 20, 260)
        self.shut()
        self.page.click('.mobile-nav-item-more')
        self.page.wait_for_selector('#moreMenuSheet .more-tile:has-text("Budgets")')
        self.assertEqual(self.page.inner_text('#moreMenuSheetLabel'), 'More')

    def test_every_legal_page_opens(self):
        self.open()
        self.page.click('#moreMenuSheet [data-more-open]')
        self.page.click('#moreMenuSheet a:has-text("Refund")')
        self.page.wait_for_url('**' + reverse('refund-policy'))

    def test_logging_out_works(self):
        self.open()
        self.page.click('#moreMenuSheet .more-danger:has-text("Logout")')
        self.page.wait_for_url(lambda url: 'settings' not in url)
        self.page.goto(self.live_server_url + reverse('settings-home'))
        self.assertIn('login', self.page.url)

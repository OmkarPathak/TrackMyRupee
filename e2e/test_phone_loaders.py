"""The placeholder a phone shows while the next page loads: it waits a moment, has that page's shape and leaves the bottom bar."""
from django.urls import reverse

from .base import E2ETestCase, make_user

UUID = '088ace73-b26e-4a70-8051-b2a04b000000'
SHAPES = {
    '/dashboard/': 'home', '/transactions/': 'list', '/expenses/': 'list', '/income/list/': 'list', '/recurring/': 'list',
    f'/accounts/{UUID}/': 'detail', f'/goals/{UUID}/': 'detail', f'/loans/{UUID}/': 'detail', '/loans/12/': 'detail',
    '/goals/': 'list', '/loans/': 'list', '/income/add/': 'form', f'/accounts/{UUID}/edit/': 'form', '/flows/loan/': 'form',
    '/settings/': 'menu', '/settings/currency/': 'menu', '/settings/language/': 'menu', '/settings/profile/': 'form', '/upload/': 'form',
    f'/accounts/{UUID}/reconcile/': 'form', '/analytics/': 'analytics', '/analytics/net-worth/': 'analytics',
    '/accounts/list/': 'plain', '/budget/': 'plain', '/family/': 'plain', '/dashboard/?mode=full': 'plain',
}
SHOW = """path => { window.showSkeletonLoader(location.origin + path);
  const shape = document.getElementById('skeleton-loader-overlay').dataset.shape; window.hideSkeletonLoader(); return shape; }"""
OVERLAY = "!!document.getElementById('skeleton-loader-overlay')"


class PhoneLoaderTests(E2ETestCase):
    def page_on(self, phone):
        page = self.new_page(make_user('loader'), phone=phone)
        self.open(page, reverse('account-list'))
        page.wait_for_function("document.readyState === 'complete' && typeof window.showSkeletonLoader === 'function'")
        return page

    def test_each_page_gets_its_shape(self):
        page = self.page_on(phone=True)
        self.assertEqual({path: page.evaluate(SHOW, path) for path in SHAPES}, SHAPES)

    def test_it_waits_and_leaves_the_bottom_bar_on_top(self):
        page = self.page_on(phone=True)
        self.assertFalse(page.evaluate("() => { window.showLoader(location.origin + '/transactions/'); return %s; }" % OVERLAY))
        page.wait_for_function(OVERLAY)
        self.assertTrue(page.evaluate("""() => { const tab = document.querySelector('.mobile-bottom-nav a.mobile-nav-item');
            const box = tab.getBoundingClientRect();
            return tab.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)); }"""))
        page.evaluate('window.hideLoader()')
        self.assertFalse(page.evaluate(OVERLAY))

    def test_a_page_that_is_quick_shows_no_placeholder(self):
        page = self.page_on(phone=True)
        page.evaluate("() => { window.showLoader(location.origin + '/transactions/'); window.hideLoader(); }")
        page.wait_for_timeout(500)
        self.assertFalse(page.evaluate(OVERLAY))

    def test_desktop_is_as_before(self):
        page = self.page_on(phone=False)
        self.assertTrue(page.evaluate("() => { window.showLoader(location.origin + '/transactions/'); return %s; }" % OVERLAY))
        self.assertTrue(page.evaluate("!document.querySelector('.skeleton-overlay.sk-phone')"))

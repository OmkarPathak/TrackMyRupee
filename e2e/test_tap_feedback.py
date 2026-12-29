"""On a phone with a slow connection every tap answers at once, and stays answered until the next page (or part of one) is there."""
import time

from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from expenses.models import UserProfile

from .base import E2ETestCase, make_account, make_user

STATE = """(() => { const bar = document.getElementById('global-progress-bar'), look = getComputedStyle(bar);
  return JSON.stringify([!!document.querySelector('.tmr-held'), look.display !== 'none' && look.opacity === '1',
    !!document.getElementById('skeleton-loader-overlay')]); })()"""


class Server:
    slow = False


def slow_middleware(get_response):
    def middleware(request):
        until = time.time() + 20
        while Server.slow and not request.path.startswith('/static/') and time.time() < until:
            time.sleep(0.02)
        return get_response(request)
    return middleware


@override_settings(MIDDLEWARE=[f'{__name__}.slow_middleware', *settings.MIDDLEWARE])
class TapFeedbackTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, Server, 'slow', False)
        self.user = make_user('tapper')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)
        make_account(self.user, 'Axis Bank')
        self.page = self.new_page(self.user, phone=True)

    def tap(self, selector, path=None):
        """Playwright waits for a page that is on its way, so the tap and the look go through the browser's own protocol."""
        if path:
            self.open(self.page, path)
        self.browser_says = self.page.context.new_cdp_session(self.page)
        place = self.page.locator(selector).first.bounding_box()
        Server.slow = True
        point = {'x': place['x'] + min(place['width'] / 2, 100), 'y': place['y'] + place['height'] / 2}
        self.browser_says.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [point]})
        self.browser_says.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        time.sleep(0.15)

    def state(self):
        return self.browser_says.send('Runtime.evaluate', {'expression': STATE})['result'].get('value')

    def test_a_link_stays_dimmed_under_a_running_bar_then_the_placeholder_comes(self):
        self.open(self.page, reverse('account-list'))
        # (while a page is on its way the browser cannot be asked: the old page writes down what it shows)
        self.page.evaluate("state => { const seen = []; setInterval(() => { seen.push(eval(state)); sessionStorage.setItem('seen', JSON.stringify(seen)); }, 50); }", STATE)
        self.tap('.tx-row__hit')
        time.sleep(0.8)
        Server.slow = False
        self.page.wait_for_url('**/accounts/*-*/')
        self.page.wait_for_function("!document.querySelector('.tmr-held, #skeleton-loader-overlay')")
        seen = [s for s in self.page.evaluate("JSON.parse(sessionStorage.getItem('seen'))") if s != '[false,false,false]']
        self.assertEqual(seen[0], '[true,true,false]')
        self.assertEqual(seen[-1], '[true,true,true]')

    def test_a_sheet_that_is_still_loading_says_so(self):
        self.open(self.page, reverse('account-list'))
        Server.slow = True
        self.page.click('[data-bs-target="#addActionsSheet"]')
        self.page.wait_for_selector('#addActionsSheet.show:not(.showing)')
        self.tap('#addActionsSheet [data-day-drawer]')
        self.assertEqual(self.state(), '[true,true,false]')
        Server.slow = False
        self.page.wait_for_selector('#tmr-day-drawer.show')
        self.page.wait_for_function("!document.querySelector('.tmr-held')")
        self.assertEqual(self.state(), '[false,false,false]')

    def test_a_tab_that_loads_a_part_of_the_page_says_so(self):
        self.tap('a[hx-target="#analytics-shell"][href*="cashflow"]', reverse('analytics'))
        self.assertEqual(self.state(), '[true,true,false]')
        Server.slow = False
        self.page.wait_for_url('**/cashflow/**')
        self.page.wait_for_function("!document.querySelector('.tmr-held')")

    def test_a_long_wait_offers_a_way_out(self):
        self.open(self.page, reverse('account-list'))
        self.page.clock.install()
        self.page.evaluate("window.showLoader(location.origin + '/transactions/')")
        self.page.clock.run_for(9000)
        self.assertIn('Your connection looks slow', self.page.inner_text('.tmr-slow'))
        self.page.clock.run_for(20000)                                         # (it used to be taken away after ten seconds)
        self.assertTrue(self.page.is_visible('#skeleton-loader-overlay'))
        self.page.click('.tmr-slow button')
        self.assertEqual(self.page.locator('.tmr-held, #skeleton-loader-overlay').count(), 0)

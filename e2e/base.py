"""Foundations for the browser tests.

These drive a real Chromium against Django's live test server (its own throwaway database), so they catch what
unit tests cannot: a script that throws, a button that does nothing, a page that renders but cannot be used.

They are slow compared with the unit tests, so they only run when asked (RUN_E2E=1): see e2e/README.md.
"""
import atexit
import os
import sys
import time
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

# Playwright's sync API runs an event loop on this thread; Django then refuses ORM calls made from it
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')

from django.conf import settings  # noqa: E402
from finance_tracker.test_clock import browser_time  # noqa: E402
from django.contrib.auth.models import User  # noqa: E402
from django.contrib.staticfiles.testing import StaticLiveServerTestCase  # noqa: E402
from django.test import Client  # noqa: E402
from django.utils import timezone  # noqa: E402

ENABLED = os.environ.get('RUN_E2E') == '1'
ARTIFACTS = Path(__file__).resolve().parent / 'artifacts'

# Uncaught script errors that come from the sandbox or a third party, not from the app (blocked CDNs and so on)
IGNORED_ERRORS = ('driver is not defined', 'Driver is not defined', 'confetti is not defined', "Can't find variable: confetti")   # (libraries loaded from a CDN)

PHONE = {'viewport': {'width': 390, 'height': 844}, 'device_scale_factor': 2, 'is_mobile': True, 'has_touch': True}
DESKTOP = {'viewport': {'width': 1280, 'height': 800}}


def make_user(name='e2e-user', *, currency='₹', language='en', tour_pending=False):
    """A signed-in-able Pro user who has finished the tutorial and the consent step, on the Detailed dashboard (new accounts start on Simple)."""
    from expenses.models import UserProfile
    user = User.objects.create_user(name, f'{name}@example.com', 'pass12345!')
    UserProfile.objects.filter(user=user).update(
        tier='PRO', subscription_end_date=timezone.now() + timedelta(days=30), currency=currency, language=language,
        has_seen_tutorial=True, consent_granted=True, app_tour_pending=tour_pending, dashboard_view='DETAILED')
    return User.objects.get(pk=user.pk)       # (a fresh copy: a stale cached profile would be saved back on sign-in)


def make_account(user, name, kind='SAVINGS_ACCOUNT', balance=100000, **extra):
    from expenses.models import Account
    return Account.objects.create(user=user, name=name, account_type=kind, balance=Decimal(balance), currency='₹', **extra)


_SHARED = {}


def shared_browser():
    """One Chromium for the whole run of this process, not one per test class: starting Playwright's driver and a browser
    took a couple of seconds for each of about a hundred classes, and failed now and then when several processes did it at
    once. Each test still gets its own context (cookies, storage), so nothing leaks between tests."""
    browser = _SHARED.get('browser')
    if browser is not None and browser.is_connected():
        return browser
    from playwright.sync_api import sync_playwright
    if 'playwright' not in _SHARED:
        _SHARED['playwright'] = sync_playwright().start()
        atexit.register(_close_shared_browser)
    if os.environ.get('E2E_BROWSER') == 'webkit':               # Safari's engine, which every browser on an iPhone uses
        _SHARED['browser'] = _SHARED['playwright'].webkit.launch()
        return _SHARED['browser']
    launch = {'args': ['--no-sandbox'] if os.geteuid() == 0 else []}      # (containers run as root)
    if os.environ.get('E2E_CHROMIUM_PATH'):
        launch['executable_path'] = os.environ['E2E_CHROMIUM_PATH']
    else:
        launch['channel'] = 'chromium'      # the whole browser: the smaller one Playwright starts by default cannot show notifications
    _SHARED['browser'] = _SHARED['playwright'].chromium.launch(**launch)
    return _SHARED['browser']


def _close_shared_browser():
    try:
        if _SHARED.get('browser') is not None:
            _SHARED['browser'].close()
        if _SHARED.get('playwright') is not None:
            _SHARED['playwright'].stop()
    except Exception:
        pass
    _SHARED.clear()


HELD_CLIPBOARD = """(() => {
    let held = '';
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (t) => { held = t; }, readText: async () => held } });
})()"""


@unittest.skipUnless(ENABLED, 'browser tests: set RUN_E2E=1 (see e2e/README.md)')
class E2ETestCase(StaticLiveServerTestCase):
    host = '127.0.0.1'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.browser = shared_browser()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()           # (the browser stays up for the next class: see shared_browser)

    def setUp(self):
        super().setUp()
        self._started = time.monotonic()
        self._contexts = []
        self.js_errors = []
        self.server_errors = []
        self.page_loads = []

    def _note_timing(self):
        """With E2E_TIMINGS=<file>, add "<module> <seconds>" for this test (scripts/run_e2e.py shares the files out by it)."""
        path = os.environ.get('E2E_TIMINGS')
        if path:
            try:
                with open(path, 'a') as handle:
                    handle.write(f'{type(self).__module__.rsplit(".", 1)[-1]} {time.monotonic() - self._started:.2f}\n')
            except OSError:
                pass

    def tearDown(self):
        self._note_timing()
        if self._test_failed():
            self._save_screenshots()
            print('Its last page loads:', *self.page_loads[-8:], 'Script errors:', self.js_errors, 'Server errors:', self.server_errors, sep='\n  ', file=sys.stderr)
        for context in self._contexts:
            context.close()
        super().tearDown()
        # an uncaught script error, or a request the app answered with a server error, is a bug even when the page
        # looked right
        errors = [e for e in self.js_errors if not any(ignored in e for ignored in IGNORED_ERRORS)]
        if os.environ.get('E2E_BROWSER') == 'webkit':       # (htmx gives up a request without a reason when the page is left; Safari reports that)
            errors = [e for e in errors if e != 'undefined']
        if errors and not self._test_failed():
            self.fail('The page threw script errors:\n' + '\n'.join(errors))
        if self.server_errors and not self._test_failed():
            self.fail('The app answered with a server error:\n' + '\n'.join(self.server_errors))

    def _test_failed(self):
        outcome = getattr(self, '_outcome', None)
        result = getattr(outcome, 'result', None)
        if result is None:
            return False
        for failed, _traceback in list(result.failures) + list(result.errors):
            if failed is self:
                return True
        return False

    def _save_screenshots(self):
        ARTIFACTS.mkdir(exist_ok=True)
        for number, context in enumerate(self._contexts):
            for page_number, page in enumerate(context.pages):
                try:
                    # (in the log too: what the page was and how it got there, for a failure that does not come back)
                    print(f'{self.id()} failed at {page.url}, showing: {" | ".join(page.inner_text("body").split(chr(10)))[:600]}', file=sys.stderr)
                    page.screenshot(path=str(ARTIFACTS / f'{self.id()}-{number}-{page_number}.png'), full_page=True)
                except Exception:       # a page that has already closed
                    pass

    # ── helpers ────────────────────────────────────────────────────────────

    figures_roll = False          # True for the tests of the movement itself (test_moments)

    def new_page(self, user=None, *, phone=False):
        """A page in its own browser context, signed in as `user` (without going through the sign-in form)."""
        options = dict(PHONE if phone else DESKTOP)
        if os.environ.get('E2E_BROWSER') == 'webkit':       # (there Playwright cannot see, or stand in for, what passes through the service worker)
            options['service_workers'] = 'block'
        context = self.browser.new_context(**options)
        context.set_default_timeout(30000)        # (a limit, not a delay: pages that load fast are not waited for; this is for a busy machine)
        # no cookie banner over the page
        context.add_init_script("try { localStorage.setItem('cookieConsent', 'declined'); } catch (e) {}")
        if not self.figures_roll:
            # (static/js/moments.js finds itself already there and does nothing: a test reads the page's figure, not one on its way to it)
            context.add_init_script("window.TMRMoments = {finished: () => false, tick() {}};")
        pinned = browser_time()
        if pinned:                                  # TMR_TEST_TODAY: the browser's clock agrees with the server's (it keeps ticking)
            context.clock.install(time=pinned)
        self._contexts.append(context)
        self._block_outside_requests(context)
        self._serve_cdn_files(context)
        if user is not None:
            client = Client()
            client.force_login(user)
            cookie = client.cookies[settings.SESSION_COOKIE_NAME]
            context.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': cookie.value, 'url': self.live_server_url}])
        page = context.new_page()
        page.on('pageerror', lambda error: self.js_errors.append(str(error)))
        page.on('response', self._note_server_error)
        page.on('request', lambda request: self._note_page_load('asked for', request))
        page.on('requestfailed', lambda request: self._note_page_load(f'failed ({request.failure})', request))
        page.on('framenavigated', lambda frame: self.page_loads.append(f'now at {frame.url}'))
        return page

    def _note_page_load(self, what, request):
        if request.resource_type == 'document':
            self.page_loads.append(f'{what} {request.url}')

    def _note_server_error(self, response):
        if response.status >= 500 and response.url.startswith(self.live_server_url):
            self.server_errors.append(f'{response.status} {response.request.method} {response.url}')

    def _block_outside_requests(self, context):
        """Optional (E2E_BLOCK_NETWORK=1): keep the pages on the test server, with no fonts, analytics or CDN files fetched
        from the internet. It made no measurable difference to the run time, and the public pages need Google's reCAPTCHA
        script (they throw "grecaptcha is not defined" without it), so it is off by default."""
        if not os.environ.get('E2E_BLOCK_NETWORK'):
            return
        local = ('http://127.0.0.1', 'http://localhost', 'data:', 'blob:', 'about:')

        def gate(route):
            if route.request.url.startswith(local):
                route.continue_()
            else:
                route.abort()
        context.route('**/*', gate)

    def _serve_cdn_files(self, context):
        """Where the network is blocked, serve the CDN files some pages need (the tour) from a folder instead.

        Set E2E_CDN_DIR to a folder holding them (for driver.js: driver.js.iife.js and driver.css). Without it the
        pages use the real CDN, as in CI.
        """
        folder = os.environ.get('E2E_CDN_DIR')
        if not folder:
            return

        def serve(route):
            name = route.request.url.split('?')[0].rsplit('/', 1)[-1]
            local = Path(folder) / name
            if local.exists():
                route.fulfill(path=str(local))
            else:
                route.continue_()
        context.route('https://cdn.jsdelivr.net/**', serve)

    def open(self, page, path):
        """Go to a path on the live server; the status must be a success."""
        # (not "wait for the network to go quiet": a page may hold requests open, so tests wait for what they need)
        # (the page's own HTML is what the tests need: the "load" event also waits for fonts, analytics and CDN files from other
        # hosts, and one stalled there timed out a run in CI. So the page is taken as soon as its HTML is parsed, and the load
        # event is given a short while, no longer)
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError      # (only the browser tests have Playwright installed)
        response = page.goto(self.live_server_url + path, wait_until='domcontentloaded')
        try:
            page.wait_for_load_state('load', timeout=8000)
        except PlaywrightTimeoutError:
            pass
        self.assertIsNotNone(response, path)
        self.assertLess(response.status, 400, f'{path} answered {response.status}')
        return response

    def set_select(self, page, selector, value):
        """Choose an option of a dropdown the app has restyled (the real <select> is hidden)."""
        page.evaluate(
            """([selector, value]) => { const s = document.querySelector(selector); s.value = value;
               s.dispatchEvent(new Event('change', { bubbles: true })); }""", [selector, value])

    def review_text(self, page, key, *expected):
        """The text of a Guided Setup's review, once it shows everything in `expected`.

        The review box is visible the moment the last step is left, but it still holds the previous answer from the
        server until the new one arrives: on a slow machine a test that read it straight away saw the older one."""
        selector = f'#tmr-review-{key}'
        page.wait_for_function(
            """([selector, expected]) => {
                 const el = document.querySelector(selector);
                 const text = el ? el.innerText.toUpperCase() : '';
                 return expected.every(part => text.includes(part.toUpperCase()));
               }""", arg=[selector, list(expected)])
        return page.inner_text(selector)

    def allow_clipboard(self, page):
        """Let the page read and write what is copied. (Safari asks each time, and its engine here cannot be told: the test keeps the copy.)"""
        if os.environ.get('E2E_BROWSER') != 'webkit':
            return page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
        page.context.add_init_script(HELD_CLIPBOARD)
        page.evaluate(HELD_CLIPBOARD)

    def wait_until(self, check, message='the condition was never met', seconds=10):
        """Poll `check()` (it may read the database) until it is true: the app saves a moment after a click."""
        import time
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if check():
                return
            self._pause(0.2)
        self.fail(message)

    def assert_shows(self, page, text, seconds=20):
        """The page shows `text`, now or once it has finished loading (a fixed wait is too short on a busy machine)."""
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        try:
            page.wait_for_function('text => document.body && document.body.innerText.includes(text)', arg=text, timeout=seconds * 1000)
        except PlaywrightTimeoutError:
            pass
        self.assertIn(text, page.inner_text('body'))

    def _pause(self, seconds):
        """Wait while the browser goes on working. A plain sleep stops Playwright as well, and with E2E_BLOCK_NETWORK every request
        goes through it: the save a test was waiting for could sit there until the wait ran out."""
        for context in reversed(self._contexts):
            for page in reversed(context.pages):
                if not page.is_closed():
                    page.wait_for_timeout(seconds * 1000)
                    return
        time.sleep(seconds)

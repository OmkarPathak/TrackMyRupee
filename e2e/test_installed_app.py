"""TrackMyRupee added to the home screen: under the phone's clock and the bar at the top, nothing of the page is hidden."""
from django.test import override_settings
from django.urls import reverse

from .base import E2ETestCase, make_account, make_user

NOTCH = 47
BAR = 52
# what the app looks at to know that it is installed (templates/base.html)
INSTALLED = """Object.defineProperty(navigator, 'standalone', {get: () => true});
Object.defineProperty(navigator, 'userAgent', {get: () => 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148'});"""
# the highest thing on the page that is not part of a bar
FIRST = """() => { const bars = '.phone-form-head, .phone-form-actions, .phone-form-close, .modal, .offcanvas, .visually-hidden';
    const tops = [...document.querySelectorAll('main :is(h1, h2, p, a, button, input, label)')]
        .filter(e => e.getClientRects().length && !e.closest(bars)).map(e => e.getBoundingClientRect()).filter(r => r.height > 1).map(r => r.top);
    return Math.min(...tops); }"""


@override_settings(FAMILY_ENABLED=True)
class InstalledAppTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.family import households
        from expenses.models import UserProfile
        self.user = make_user('home-screen')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)
        self.user = type(self.user).objects.get(pk=self.user.pk)
        households.create_household(self.user)
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 5000)

    def installed(self, notch):
        page = self.new_page(self.user, phone=True)
        page.add_init_script(INSTALLED)
        page.context.new_cdp_session(page).send('Emulation.setSafeAreaInsetsOverride', {'insets': {'top': notch}})
        return page

    def test_the_title_is_below_the_bar_on_pages_inside_another_one_and_on_forms(self):
        names = ('family-networth', 'family-inventory', 'family-share', 'family-emergency', 'profile-settings', 'currency-settings',
                 'language-settings', 'payment-history', 'export-data', 'category-list', 'account_change_password', 'withdraw-consent',
                 'user-delete', 'income-create', 'transfer-create', 'goal-create', 'loan-create')
        paths = [reverse(n) for n in names] + [reverse('account-detail', args=[self.bank.uuid])]
        for notch in (NOTCH, 0):                # an iPhone, and a phone without a notch
            page = self.installed(notch)
            for path in paths:
                with self.subTest(path=path, notch=notch):
                    self.open(page, path)
                    self.assertTrue(page.evaluate("document.documentElement.matches('.is-mobile-app')"))
                    self.assertGreaterEqual(page.evaluate(FIRST), notch + BAR - 1)

    def test_a_page_of_its_own_starts_below_the_clock(self):
        page = self.installed(NOTCH)
        for name in ('family-home', 'settings-home', 'account-list', 'calendar'):
            with self.subTest(page=name):
                self.open(page, reverse(name))
                self.assertGreaterEqual(page.evaluate(FIRST), NOTCH)

    def test_settings_pages_lead_back(self):
        page = self.installed(NOTCH)
        for name, back in (('user-delete', 'settings-home'), ('withdraw-consent', 'settings-home'), ('account_change_password', 'profile-settings')):
            with self.subTest(page=name):
                self.open(page, reverse(name))
                page.tap('.phone-bar__back')
                page.wait_for_url(f'**{reverse(back)}')

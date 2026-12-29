"""A button whose function does not exist does nothing, silently: the page loads fine and only the click throws.

The pricing page's "Start 7-Day Free Trial" was broken that way for weeks after it moved to another base template.
"""
from django.test import override_settings
from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user

# Every function an inline handler calls by name (`foo()` or `window.foo()`) that the page does not define.
# Method calls (`this.closest()`, `document.getElementById()`) are not looked at, nor is a handler that checks first
# (`if (window.foo) window.foo()`): it has said what happens when the function is not there.
MISSING = """() => {
  const words = new Set(['if', 'for', 'while', 'switch', 'catch', 'function', 'return', 'typeof']);
  const missing = [];
  let looked = 0;
  for (const el of document.querySelectorAll('*')) {
    for (const attr of ['onclick', 'onchange', 'oninput', 'onsubmit', 'onkeydown', 'onkeyup']) {
      const code = el.getAttribute(attr);
      if (!code) continue;
      const bare = code.replace(/'(\\\\.|[^'\\\\])*'|"(\\\\.|[^"\\\\])*"|`(\\\\.|[^`\\\\])*`/g, "''");
      for (const match of bare.matchAll(/(?<![\\w$.])(?:window\\.)?([A-Za-z_$][\\w$]*)\\s*\\(/g)) {
        const name = match[1];
        if (words.has(name)) continue;
        if (bare.includes('if (window.' + name + ')')) continue;
        looked += 1;
        if (typeof window[name] !== 'function') missing.push(name + '() in ' + attr + ' of <' + el.tagName.toLowerCase() + '>');
      }
    }
  }
  return {looked, missing};
}"""

PUBLIC = ('landing', 'features', 'pricing', 'loan-emi-calculator', 'contact', 'about', 'security', 'privacy-policy',
          'terms-of-service', 'refund-policy', 'alternatives', 'account_login', 'account_signup', 'account_reset_password')

SIGNED_IN = ('home', 'account-list', 'account-create', 'all-transactions', 'expense-list', 'expense-create', 'income-list',
             'income-create', 'transfer-list', 'transfer-create', 'budget', 'analytics', 'analytics-cashflow',
             'analytics-networth', 'analytics-heatmap', 'category-list', 'category-create', 'recurring-list',
             'recurring-create', 'goal-list', 'goal-create', 'holding-list', 'calendar', 'family-home', 'upload',
             'import-history', 'settings-home', 'profile-settings', 'currency-settings', 'language-settings', 'flow-landing',
             'pricing')


def make_free_user(name):
    """A user who can still start the free trial."""
    from expenses.models import UserProfile
    user = make_user(name)
    UserProfile.objects.filter(user=user).update(tier='FREE', subscription_end_date=None, has_used_trial=False)
    return type(user).objects.get(pk=user.pk)


@override_settings(FAMILY_ENABLED=True)      # off by default, and /family/ is a 404 then
class InlineHandlerTests(E2ETestCase):
    def check(self, user, names):
        page = self.new_page(user)
        missing, looked = [], 0
        for name in names:
            path = reverse(name)
            self.open(page, path)
            # the page's deferred scripts have run once it is complete
            page.wait_for_function("document.readyState === 'complete'")
            found = page.evaluate(MISSING)
            looked += found['looked']
            missing += [f'{path}: {entry}' for entry in found['missing']]
        self.assertGreater(looked, 0, 'no inline handlers were found: the check is not looking at anything')
        self.assertEqual(missing, [], '\n'.join(missing))

    def test_public_pages(self):
        self.check(None, PUBLIC)

    def test_free_user_pages(self):
        user = make_free_user('handlers-free')
        make_account(user, 'Savings')
        self.check(user, SIGNED_IN)

    def test_pro_user_pages(self):
        user = make_user('handlers-pro')
        make_account(user, 'Savings')
        self.check(user, SIGNED_IN)


class PricingSidebarTests(E2ETestCase):
    """Pricing sits on the public layout but shows the app's sidebar to someone signed in."""

    def test_find_a_page_and_collapse_work(self):
        page = self.new_page(make_user('pricing-sidebar'))
        self.open(page, reverse('pricing'))
        page.wait_for_function("document.readyState === 'complete'")
        page.click('#sidebarSearchTrigger')
        page.wait_for_selector('#pageSearchModal.show')
        page.wait_for_function("document.activeElement && document.activeElement.id === 'pageSearchInput'")
        page.keyboard.press('Escape')
        page.wait_for_selector('#pageSearchModal', state='hidden')
        page.click('#sidebarCollapse')
        page.wait_for_selector('#sidebar.collapsed')


@override_settings(FAMILY_ENABLED=True)      # off by default, and /family/ is a 404 then
class StartTrialButtonTests(E2ETestCase):
    def start_trial_from(self, path, phone=False):
        from expenses.models import UserProfile
        user = make_free_user('trial-clicker')
        page = self.new_page(user, phone=phone)
        messages = []

        def accept(dialog):
            messages.append(dialog.message)
            dialog.accept()

        page.on('dialog', accept)
        self.open(page, path)
        page.click('button[onclick="startTrial()"]:visible')
        self.wait_until(lambda: UserProfile.objects.get(user=user).has_used_trial, 'the trial never started')
        self.assertEqual(UserProfile.objects.get(user=user).active_tier, 'PRO')
        page.wait_for_selector('button[onclick="startTrial()"]', state='detached')      # the page reloads without it
        self.assertEqual(len(messages), 2, messages)      # the question, then the confirmation

    def test_from_the_pricing_page(self):
        self.start_trial_from(reverse('pricing'))

    def test_from_the_family_page(self):
        self.start_trial_from(reverse('family-home'))

    def test_from_the_family_page_on_a_phone(self):
        self.start_trial_from(reverse('family-home'), phone=True)

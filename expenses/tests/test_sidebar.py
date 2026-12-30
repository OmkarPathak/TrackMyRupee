"""The desktop sidebar: which item is lit, and what "Find a page" can find."""
import re

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from expenses.models import UserProfile


class SidebarTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('sidebar_user', password='pw')
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True, tier='PRO', is_lifetime=True)
        self.client.force_login(self.user)

    def lit(self, name):
        html = self.client.get(reverse(name)).content.decode()
        return re.search(r'id="tour-nav-settings" class="([^"]*)"', html).group(1).split()[-1] == 'active'

    def found(self):
        html = self.client.get(reverse('settings-home')).content.decode()
        return html[html.index('id="pageSearchList"'):html.index('id="pageSearchSettingsList"')]

    def test_settings_is_lit_on_every_page_under_it(self):
        for name in ('settings-home', 'profile-settings', 'currency-settings', 'language-settings', 'upload', 'import-history',
                     'export-data', 'category-list', 'category-create', 'payment-history'):
            self.assertTrue(self.lit(name), name)

    def test_settings_is_not_lit_elsewhere(self):
        for name in ('budget', 'expense-list', 'calendar', 'account-list'):
            self.assertFalse(self.lit(name), name)

    @override_settings(FAMILY_ENABLED=True)
    def test_loans_and_family_can_be_found(self):
        found = self.found()
        self.assertIn(f'href="{reverse("loan-list")}"', found)
        self.assertIn(f'href="{reverse("family-home")}"', found)

    @override_settings(FAMILY_ENABLED=False)
    def test_what_the_sidebar_does_not_offer_is_not_found(self):
        UserProfile.objects.filter(user=self.user).update(tier='FREE', is_lifetime=False)
        found = self.found()
        self.assertNotIn(f'href="{reverse("loan-list")}"', found)
        self.assertNotIn(f'href="{reverse("family-home")}"', found)

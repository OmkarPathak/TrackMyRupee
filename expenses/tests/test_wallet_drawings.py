"""The wallet drawings (templates/illustrations/wallet_*.svg) go into the page itself, so each has to stay small and safe to repeat."""
import gzip
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation

from expenses.models import Account

TEMPLATES = Path(settings.BASE_DIR) / 'templates'
DRAWINGS = sorted((TEMPLATES / 'illustrations').glob('wallet_*.svg'))
ENGLISH = ('We looked everywhere', 'Nothing spent yet. Suspicious.', 'Rent day comes every month', 'All quiet. Even your wallet is asleep.', 'Gather your cards',
           'This pig is hungry', 'Plant the first one', 'One umbrella for everyone', 'We took a wrong turn', 'Somebody pulled the plug')


class DrawingFileTests(SimpleTestCase):
    def test_each_is_small(self):
        self.assertTrue(DRAWINGS)
        for path in DRAWINGS:
            self.assertLess(len(gzip.compress(path.read_bytes())), 1100, path.name)
            self.assertLess(path.stat().st_size, 4000, path.name)

    def test_each_can_be_on_a_page_twice_and_takes_its_colours_from_the_theme(self):
        for path in DRAWINGS:
            text = path.read_text()
            self.assertNotRegex(text, r'\sid=|url\(|<script|<style|#[0-9a-fA-F]{3,6}', path.name)
            self.assertIn('aria-hidden="true"', text)
            self.assertIn(f'data-scene="{path.stem.removeprefix("wallet_")}"', text)

    def test_every_drawing_a_page_asks_for_exists_and_none_is_left_over(self):
        asked = {name for page in TEMPLATES.rglob('*.html') for name in re.findall(r"illustrations/(\w+\.svg)", page.read_text())}
        here = {path.name for path in (TEMPLATES / 'illustrations').glob('*.svg')}
        self.assertEqual(asked - here, set())
        self.assertEqual({path.name for path in DRAWINGS} - asked, set())

    def test_the_words_are_translated(self):
        for language in ('hi', 'mr'):
            with translation.override(language):
                for words in ENGLISH:
                    self.assertNotEqual(translation.gettext(words), words, (language, words))


class PageTests(TestCase):
    def test_the_lost_page_and_the_offline_page(self):
        lost = self.client.get('/no-such-page/')
        self.assertContains(lost, 'data-scene="map"', status_code=404)
        offline = self.client.get('/offline/')
        self.assertContains(offline, 'data-scene="unplugged"')
        self.assertContains(offline, '--ill-paper: #e4e0d6')         # (it does not load style.css, so it carries the rules itself)

    def test_an_expense_filter_that_finds_nothing_does_not_say_nothing_was_spent(self):
        user = User.objects.create_user('asha', 'asha@example.com', 'pass12345!')
        self.client.force_login(user)
        self.assertContains(self.client.get(reverse('expense-list'), follow=True), 'data-scene="receipt"')
        found = self.client.get(reverse('expense-list'), {'search': 'zebra'}, follow=True)
        self.assertContains(found, 'data-scene="lens"')
        self.assertNotContains(found, 'Suspicious')

    def test_the_dashboard_and_analytics_of_someone_new(self):
        user = User.objects.create_user('asha', 'asha@example.com', 'pass12345!')
        user.profile.dashboard_view = 'DETAILED'
        user.profile.has_seen_tutorial = True
        user.profile.save()
        Account.objects.create(user=user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=100)
        self.client.force_login(user)
        self.assertContains(self.client.get(reverse('home'), follow=True), 'data-scene="slices"')
        self.assertContains(self.client.get(reverse('analytics'), follow=True), 'data-scene="chart"')

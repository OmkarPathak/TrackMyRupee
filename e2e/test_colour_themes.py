"""Choosing the app's colours in Settings > Profile: at once, on every page, on every device, on a phone and on a computer."""
from django.urls import reverse

from expenses.models import UserProfile

from .base import *

BUTTON = "() => getComputedStyle(document.documentElement).getPropertyValue('--brand').trim()"
KEY = "() => document.documentElement.getAttribute('data-colours') || 'forest'"


class ColourThemesTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('asha')

    def saved(self):
        return UserProfile.objects.get(user=self.user).colour_theme

    def choose(self, page, key):
        with page.expect_response(lambda r: r.url.endswith(reverse('colours'))):
            page.locator(f'label[for=colours-{key}]').click()

    def test_a_tap_colours_the_whole_app_on_every_device(self):
        for phone, key in ((True, 'ocean'), (False, 'berry')):
            page, other = self.new_page(self.user, phone=phone), self.new_page(self.user, phone=not phone)
            self.open(page, reverse('profile-settings') + '#appearance')
            self.choose(page, key)
            self.wait_until(lambda: page.evaluate(KEY) == key)
            self.assertEqual(self.saved(), key)
            bar = page.locator('meta[name=theme-color]').get_attribute('content')
            self.assertEqual(page.locator(f'#colours-{key}').get_attribute('data-day'), bar)
            for where in (page, other):
                self.open(where, reverse('all-transactions'))
                self.assertEqual(where.evaluate(KEY), key)
                self.assertNotEqual(where.evaluate(BUTTON), '')
            self.assertEqual(self.js_errors, [])

    def test_light_and_dark_stay_a_separate_choice(self):
        page = self.new_page(self.user)
        page.add_init_script("if (!localStorage.getItem('theme')) localStorage.setItem('theme', 'dark')")
        self.open(page, reverse('profile-settings') + '#appearance')
        self.choose(page, 'violet')
        self.wait_until(lambda: page.evaluate(KEY) == 'violet')
        self.assertEqual(page.evaluate("() => document.documentElement.getAttribute('data-bs-theme')"), 'dark')
        self.assertEqual(page.evaluate(BUTTON), '#7560bf')

    def test_quick_taps_end_on_the_last_one(self):
        page = self.new_page(self.user)
        self.open(page, reverse('profile-settings') + '#appearance')
        page.evaluate("() => ['ocean', 'coffee', 'graphite', 'violet'].forEach(k => document.getElementById('colours-' + k).click())")
        self.wait_until(lambda: self.saved() == 'violet' and page.evaluate(KEY) == 'violet')
        self.assertTrue(page.is_checked('#colours-violet'))

    def test_the_arrow_keys_choose_too_and_forest_is_the_app_as_it_was(self):
        page = self.new_page(self.user, phone=False)
        self.open(page, reverse('profile-settings') + '#appearance')
        page.locator('#colours-forest').focus()
        page.keyboard.press('ArrowRight')
        self.wait_until(lambda: self.saved() == 'ocean')
        page.keyboard.press('ArrowLeft')
        self.wait_until(lambda: self.saved() == 'forest' and page.evaluate(KEY) == 'forest')
        self.assertEqual(page.evaluate(BUTTON), '')

    def test_without_a_connection_the_old_colours_come_back_and_say_so(self):
        page = self.new_page(self.user)
        self.open(page, reverse('profile-settings') + '#appearance')
        page.route('**' + reverse('colours'), lambda route: route.abort())
        page.locator('label[for=colours-coffee]').click()
        page.get_by_text('Your colours could not be saved').wait_for()
        self.wait_until(lambda: page.evaluate(KEY) == 'forest')
        self.assertTrue(page.is_checked('#colours-forest'))
        self.assertEqual(self.saved(), 'forest')

    def test_going_back_shows_the_new_colours(self):
        page = self.new_page(self.user)
        self.open(page, reverse('all-transactions'))
        self.open(page, reverse('profile-settings') + '#appearance')
        self.choose(page, 'coffee')
        page.go_back()
        self.wait_until(lambda: page.evaluate(KEY) == 'coffee')

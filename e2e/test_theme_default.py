"""Light is the default look, on every page, whatever the device's own dark-mode setting says. A person who has chosen
a look (the toggle) keeps it."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_user


class ThemeDefaultTests(E2ETestCase):
    def theme(self, page):
        return page.evaluate("document.documentElement.getAttribute('data-bs-theme')")

    def dark_device(self, user=None):
        page = self.new_page(user)
        page.emulate_media(color_scheme='dark')
        return page

    def test_a_public_page_is_light_on_a_device_set_to_dark(self):
        page = self.dark_device()
        self.open(page, reverse('axio-alternative'))
        self.assertEqual(self.theme(page), 'light')

    def test_the_app_is_light_on_a_device_set_to_dark(self):
        page = self.dark_device(make_user('lighter'))
        self.open(page, reverse('expense-list'))
        self.assertEqual(self.theme(page), 'light')

    def test_a_saved_choice_of_dark_is_kept(self):
        page = self.dark_device()
        page.add_init_script("try { localStorage.setItem('theme', 'dark'); } catch (e) {}")
        self.open(page, reverse('axio-alternative'))
        self.assertEqual(self.theme(page), 'dark')

    def test_a_saved_choice_of_light_is_kept_on_a_device_set_to_dark(self):
        page = self.dark_device()
        page.add_init_script("try { localStorage.setItem('theme', 'light'); } catch (e) {}")
        self.open(page, reverse('axio-alternative'))
        self.assertEqual(self.theme(page), 'light')

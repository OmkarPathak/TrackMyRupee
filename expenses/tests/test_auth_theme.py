from django.test import TestCase
from django.urls import reverse


class PublicThemeTests(TestCase):
    """Every public page follows the theme the person chose, and is light until they choose."""

    def test_pages_with_their_own_styles_set_the_theme_before_anything_is_drawn(self):
        for name in ('account_login', 'account_signup', 'landing', 'features', 'loan-emi-calculator', 'offline'):
            with self.subTest(name):
                page = self.client.get(reverse(name)).content.decode()
                self.assertIn("localStorage.getItem('theme')", page)
                self.assertIn("setAttribute('data-bs-theme'", page)
                self.assertLess(page.index("setAttribute('data-bs-theme'"), page.index('<style'))
                self.assertNotIn('Plus Jakarta', page)

    def test_the_verification_page_shows_no_template_code(self):
        page = self.client.get(reverse('account_email_verification_sent'))
        self.assertContains(page, 'The link will expire in 3 days.')
        self.assertNotContains(page, '{%')

    def test_every_public_page_shows_the_same_number_of_people(self):
        from django.contrib.auth.models import User
        from django.core.cache import cache
        cache.clear()
        for n in range(3):
            User.objects.create_user(f'person{n}', password='pw')
        self.assertContains(self.client.get(reverse('landing')), 'Used by 3 professionals')
        self.assertContains(self.client.get(reverse('account_login')), 'Used by 3 professionals')
        self.assertContains(self.client.get(reverse('about')), '<div class="stat-value">3</div>', html=True)

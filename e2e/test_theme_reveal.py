"""The theme button: night opens from it and day closes into it, and the page is itself again afterwards."""
from django.urls import reverse

from .base import E2ETestCase, make_account, make_user

NOW = "document.documentElement.dataset.bsTheme || 'light'"
IDLE = "!document.documentElement.classList.contains('theme-reveal') && !document.querySelector('.theme-sparks')"


class ThemeRevealTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('themea')
        make_account(self.user, 'Axis Bank', balance=9000)

    def menu(self, **options):
        page = self.new_page(self.user, phone=True)
        page.add_init_script("localStorage.setItem('cookieConsent', 'declined')")
        if options:
            page.emulate_media(**options)
        self.errors = []
        page.on('pageerror', lambda e: self.errors.append(str(e)))
        page.goto(self.live_server_url + reverse('settings-home'))
        page.click('.mobile-nav-item-more')
        page.wait_for_timeout(500)
        return page

    def test_it_opens_from_the_button_and_leaves_nothing_behind(self):
        page = self.menu()
        button = page.locator('#moreMenuSheet .theme-toggle-btn')
        for theme, picture, other in (('dark', 'new', 'old'), ('light', 'old', 'new')):
            button.click()
            page.wait_for_function("document.getAnimations().some(a => a.effect.pseudoElement?.endsWith('(root)'))")
            moving = page.evaluate("document.getAnimations().map(a => a.effect.pseudoElement).filter(p => p?.endsWith('(root)') && !p.includes('group') && !p.includes('pair'))")
            self.assertIn(f'::view-transition-{picture}(root)', moving)
            self.assertNotIn(f'::view-transition-{other}(root)', moving)
            page.wait_for_function(IDLE)
            self.assertEqual(page.evaluate("document.getAnimations().filter(a => a.effect.pseudoElement?.includes('view-transition')).length"), 0)
            self.assertEqual(page.evaluate(NOW), theme)
            self.assertEqual(page.evaluate("localStorage.getItem('theme')"), theme)
        self.assertTrue(page.is_visible('#moreMenuSheet.show'))
        self.assertEqual(self.errors, [])

    def test_tapping_again_and_again_ends_on_the_last_choice(self):
        page = self.menu()
        page.evaluate("(b => { for (let n = 0; n < 5; n++) setTimeout(() => b.click(), n * 90); })(document.querySelector('#moreMenuSheet .theme-toggle-btn'))")
        page.wait_for_timeout(600)
        page.wait_for_function(IDLE)
        self.assertEqual(page.evaluate(NOW), 'dark')
        self.assertEqual(page.evaluate("localStorage.getItem('theme')"), 'dark')
        self.assertEqual(self.errors, [])

    def test_someone_who_asked_for_less_movement_gets_none(self):
        page = self.menu(reduced_motion='reduce')
        page.click('#moreMenuSheet .theme-toggle-btn')
        self.assertEqual(page.evaluate(NOW), 'dark')
        self.assertTrue(page.evaluate(IDLE))

    def test_a_browser_without_it_still_changes_the_theme(self):
        page = self.menu()
        page.evaluate('document.startViewTransition = undefined')
        page.click('#moreMenuSheet .theme-toggle-btn')
        self.assertEqual(page.evaluate(NOW), 'dark')
        self.assertTrue(page.evaluate(IDLE))

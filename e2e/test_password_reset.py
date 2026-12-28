"""Forgotten password, in full: ask for the link, open it from the mail, choose a new password, and sign in with it."""
import re

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache

from .base import E2ETestCase, make_user

NEW = 'Mango-river-2041!'


class PasswordResetTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        cache.clear()                                   # (the number of requests an hour is limited)
        self.user = make_user('forgetful')
        mail.outbox.clear()

    def ask(self, page, address):
        self.open(page, '/accounts/login/')
        page.locator('a[href*="password/reset"]').first.click()
        page.wait_for_url('**/accounts/password/reset/')
        page.fill('input[name="email"]', address)
        page.click('form.password_reset button[type="submit"]')
        page.wait_for_url('**/password/reset/done/')

    def link(self):
        self.wait_until(lambda: mail.outbox, 'no mail was sent')
        message = mail.outbox[-1]
        self.assertEqual(message.to, [self.user.email])
        path = re.search(r'https?://[^/\s]+(/accounts/password/reset/key/\S+)', message.body).group(1)
        return path

    def choose(self, page, first, second):
        page.fill('input[name="password1"]', first)
        page.fill('input[name="password2"]', second)
        page.click('form.password_reset button[type="submit"]')

    def sign_in(self, page, password):
        self.open(page, '/accounts/login/')
        page.fill('input[name="login"]', 'forgetful')
        page.fill('input[name="password"]', password)
        page.click('button[type="submit"]')

    def test_the_whole_way(self):
        page = self.new_page(phone=True)
        self.ask(page, self.user.email)
        path = self.link()
        self.open(page, path)
        self.choose(page, NEW, 'something-else-9')       # two that differ, and one that is too easy, are refused
        page.wait_for_selector('.invalid-feedback, .alert-danger')
        self.choose(page, '12345678', '12345678')
        page.wait_for_selector('.invalid-feedback, .alert-danger')
        self.choose(page, NEW, NEW)
        page.wait_for_url('**/password/reset/key/done/')
        self.assertTrue(User.objects.get(pk=self.user.pk).check_password(NEW))

        other = self.new_page()                          # the old one no longer works, the new one does, the link only once
        self.sign_in(other, 'pass12345!')
        other.wait_for_selector('text=not correct')
        self.sign_in(other, NEW)
        other.wait_for_url(lambda url: '/accounts/login' not in url)
        third = self.new_page()
        self.open(third, path)
        third.wait_for_selector('a:has-text("New Password Reset")')

    def test_an_address_nobody_has_gets_the_same_answer(self):
        page = self.new_page()
        self.ask(page, 'nobody-here@example.com')
        self.assertFalse([m for m in mail.outbox if '/password/reset/key/' in m.body])

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from expenses.models import Account


class HeroMenuTests(TestCase):
    """The account page's actions sit in one three-dot menu, so a phone never pushes one off the card."""

    def setUp(self):
        self.user = User.objects.create_user('menu', 'menu@example.com', 'pw')
        self.account = Account.objects.create(user=self.user, name='Wallet', account_type='BANK', balance=Decimal('500'))
        self.client.force_login(self.user)

    def html(self):
        return self.client.get(reverse('account-detail', args=[self.account.uuid])).content.decode()

    def test_edit_and_transfer_are_in_the_menu(self):
        html = self.html()
        menu = html[html.index('aria-label="Account actions"'):]
        menu = menu[:menu.index('</ul>')]
        self.assertIn(reverse('account-edit', args=[self.account.uuid]), menu)
        self.assertIn(reverse('transfer-create'), menu)
        self.assertNotIn('hero-action-btn" data-bs-toggle="tooltip"', html)     # no loose round buttons any more

    def test_an_inactive_account_shows_edit_and_transfer_as_unavailable(self):
        Account.objects.filter(pk=self.account.pk).update(is_active=False)
        html = self.html()
        menu = html[html.index('aria-label="Account actions"'):]
        menu = menu[:menu.index('</ul>')]
        self.assertNotIn(reverse('account-edit', args=[self.account.uuid]), menu)
        self.assertIn('Restore account to edit', menu)

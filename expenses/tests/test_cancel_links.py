import glob
import re

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse


class CancelLinkTests(TestCase):
    """A page's Cancel goes back where the person came from."""

    def setUp(self):
        self.user = User.objects.create_user('cancel', password='test-pass-123')
        self.client.force_login(self.user)

    def cancel(self, response):
        link = re.search(r'<a href="([^"]*)"[^>]*>\s*Cancel\b', response.content.decode())
        return link.group(1) if link else ''        # (some pages close with a button, which goes nowhere)

    def test_back_to_next_then_the_referrer_then_the_list(self):
        url = reverse('account-create')
        self.assertEqual(self.cancel(self.client.get(url)), reverse('account-list'))
        self.assertEqual(self.cancel(self.client.get(url, HTTP_REFERER='http://testserver/holdings/?q=1')),
                         'http://testserver/holdings/?q=1')
        self.assertEqual(self.cancel(self.client.get(url + '?next=/calendar/', HTTP_REFERER='http://testserver/holdings/')),
                         '/calendar/')

    def test_only_addresses_on_this_site(self):
        for url in (reverse('account-create'), reverse('expense-create'), reverse('transfer-create')):
            for bad in ('https://evil.example/', 'javascript:alert(1)', '//evil.example/'):
                response = self.client.get(url, {'next': bad}, HTTP_REFERER=bad)
                if response.status_code == 200 and 'Cancel' in response.content.decode():
                    self.assertNotIn('evil.example', self.cancel(response), url)
                    self.assertNotIn('javascript', self.cancel(response), url)

    def test_it_survives_a_refused_save_without_changing_where_saving_goes(self):
        url = reverse('account-create')
        here = 'http://testserver' + url
        refused = self.client.post(url, {'name': '', 'cancel_to': 'http://testserver/holdings/'}, HTTP_REFERER=here)
        self.assertEqual(self.cancel(refused), 'http://testserver/holdings/')
        saved = self.client.post(url, {'name': 'Cash', 'account_type': 'SAVINGS_ACCOUNT', 'currency': '₹',
                                       'balance': '10', 'cancel_to': 'http://testserver/holdings/'})
        self.assertRedirects(saved, reverse('account-list'), fetch_redirect_response=False)

    def test_every_cancel_link_on_a_page_uses_it(self):
        fixed = []
        for path in glob.glob(str(settings.BASE_DIR / 'templates' / '**' / '*.html'), recursive=True):
            with open(path) as handle:
                for href in re.findall(r'<a href="([^\n]*?)"[^>]*>\s*\{% trans "Cancel" %\}', handle.read()):
                    if href != '{{ back.url }}':
                        fixed.append((path, href))
        self.assertEqual(fixed, [])

"""Money in an investment account that no units account for: two lists, each with what to do about it."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses import holdings_service as hs
from expenses.models import Account, UserProfile


class CashGroupTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('cash-groups', password='pw')
        UserProfile.objects.get_or_create(user=self.user)
        UserProfile.objects.filter(user=self.user).update(
            tier='PRO', has_seen_tutorial=True, consent_granted=True, currency='₹',
            subscription_end_date=timezone.now() + timedelta(days=30))
        self.client.force_login(User.objects.get(pk=self.user.pk))

    def account(self, name, balance):
        return Account.objects.create(user=self.user, name=name, account_type='MUTUAL_FUND', balance=Decimal(balance), currency='₹')

    def page(self):
        return self.client.get(reverse('holding-list'))

    def test_each_account_is_in_the_list_that_fits(self):
        empty, held = self.account('Nifty 50', 90000), self.account('HSBC Midcap', 64294)
        hs.create_holding(held, name='HSBC Midcap Fund', units='100', price='600', scheme_code='151036')
        response = self.page()
        unlinked, leftover = response.context['unlinked_cash'], response.context['leftover_cash']
        self.assertEqual([r['account'] for r in unlinked['rows']], [empty])
        self.assertEqual([r['account'] for r in leftover['rows']], [held])
        self.assertEqual((unlinked['total'], leftover['total']), (Decimal('90000'), Decimal('4294')))
        self.assertContains(response, f'data-account="{empty.pk}"')
        self.assertContains(response, reverse('account-edit', args=[held.uuid]) + '#accountFunds')
        self.assertContains(response, 'Paid for units: ₹60,000')
        self.assertNotContains(response, f'data-account="{held.pk}"')

    def test_a_long_list_keeps_the_rest_behind_show_all(self):
        for n in range(7):
            self.account(f'Fund {n}', 1000 + n)
        response = self.page()
        self.assertContains(response, 'id="cashMore-unlinked"')
        self.assertContains(response, 'Show all (7)')
        self.assertNotContains(response, 'id="cashMore-leftover"')

    def test_nothing_to_say_shows_nothing(self):
        self.account('Empty', 0)
        self.assertNotContains(self.page(), 'id="uninvestedCash"')

    def test_fix_balance_leads_to_a_screen_that_clears_the_row(self):
        held = self.account('HSBC Midcap', 64294)
        hs.create_holding(held, name='HSBC Midcap Fund', units='100', price='600', scheme_code='151036')
        screen = self.client.get(reverse('account-edit', args=[held.uuid]))
        self.assertEqual(screen.status_code, 200)                  # (the reconcile screen refuses fund accounts)
        self.assertIn('balance', screen.context['form'].fields)

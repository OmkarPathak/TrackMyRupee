"""The asset-class colours and the Top categories card on the Detailed Home."""
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.asset_colors import asset_class, asset_color
from expenses.models import Account, Expense, UserProfile


class AssetClassTests(SimpleTestCase):
    def test_each_group_takes_its_kind_of_colour(self):
        for key, expected in (('CASH_BANK', 'cash'), ('FIXED_INCOME', 'deposit'), ('INVESTMENTS', 'invest'), ('PHYSICAL_ASSETS', 'property'),
                              ('INSURANCE', 'property'), ('SHORT_TERM_CREDIT', 'debt'), ('LONG_TERM_LOANS', 'debt'), ('SOMETHING', 'other'), ('', 'other'), (None, 'other')):
            self.assertEqual(asset_class(key), expected, key)

    def test_a_credit_group_is_debt_even_when_it_also_names_cash(self):
        self.assertEqual(asset_class('CASH_CREDIT'), 'debt')

    def test_the_colour_is_a_theme_variable(self):
        self.assertEqual(asset_color('CASH_BANK'), 'var(--asset-cash)')

    def test_every_class_has_a_light_and_a_dark_colour(self):
        css = (Path(__file__).resolve().parents[2] / 'static' / 'style.css').read_text()
        dark = css[css.index('[data-bs-theme="dark"] { --asset-cash'):]
        for name in ('cash', 'invest', 'deposit', 'property', 'debt', 'other'):
            self.assertIn(f'--asset-{name}:', css[:css.index('[data-bs-theme="dark"] { --asset-cash')])
            self.assertIn(f'--asset-{name}:', dark.split('}')[0])


class TopCategoriesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('top', 'top@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(
            has_seen_tutorial=True, consent_granted=True, app_tour_pending=False, tier='PRO', dashboard_view='DETAILED', currency='₹')
        self.client.force_login(User.objects.get(pk=self.user.pk))
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')
        today = timezone.localdate()
        for category, amount in (('Rent', 600), ('Food', 300), ('Fun', 100)):
            Expense.objects.create(user=self.user, account=self.bank, date=today, amount=D(amount), base_amount=D(amount), currency='₹',
                                   description=category, category=category)

    def page(self):
        return self.client.get(reverse('home'), {'view': 'detailed'})

    def test_each_category_has_its_share_of_all_spending_and_they_make_a_whole(self):
        rows = self.page().context['category_limits']
        self.assertEqual({r['name']: r['share_percent'] for r in rows}, {'Rent': 60.0, 'Food': 30.0, 'Fun': 10.0})
        self.assertAlmostEqual(sum(r['share_percent'] for r in rows), 100.0, places=0)

    def test_the_card_has_both_views_and_starts_on_the_share(self):
        html = self.page().content.decode()
        card = html[html.index('id="topCategoriesCard"'):]
        card = card[:card.index('Charts Row 3')]
        self.assertIn('data-mode="share"', card)
        self.assertIn('data-set="share"', card)
        self.assertIn('data-set="budget"', card)
        self.assertIn('· 60%', card)                     # the share view
        self.assertIn('No budget set', card)             # the budget view, nothing budgeted here
        self.assertIn('spending-pace-tab-btn', card)     # the same tabs as Category Distribution

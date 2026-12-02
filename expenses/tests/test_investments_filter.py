"""The Investments page's "Investment type" filter (the shared filter toolbar): only the kinds held are offered, and choosing some
narrows the whole page (figures, allocation, tabs, cash) to them; a filter reload returns just the page's content."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.filters.definitions import INVESTMENT_FILTERS, get_user_investment_types
from expenses.models import Account, Holding, UserProfile, Valuation

D = Decimal


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('investor', 'investor@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True, consent_granted=True, tier='PRO', currency='₹')
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        today = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='HDFC Savings', account_type='SAVINGS_ACCOUNT', balance=D('100000'), currency='₹')
        self.funds = Account.objects.create(user=self.user, name='My Mutual Funds', account_type='MUTUAL_FUND', balance=D('0'), currency='₹')
        holding = Holding.objects.create(account=self.funds, instrument_name='Winner Fund', units=D('100'), avg_cost=D('100'),
                                         instrument_type='MF', currency='₹')
        Valuation.objects.create(holding=holding, value=D('12000'), unit_nav=D('120'), as_of_date=today)
        self.fd = Account.objects.create(user=self.user, name='Bank FD', account_type='FD', balance=D('100000'), currency='₹',
                                         deposit_principal=D('100000'), deposit_rate=D('7'), deposit_start_date=today - timedelta(days=100),
                                         deposit_maturity_date=today + timedelta(days=265))
        self.rd = Account.objects.create(user=self.user, name='Monthly RD', account_type='RD', balance=D('20000'), currency='₹',
                                         deposit_rate=D('6'), deposit_start_date=today - timedelta(days=60),
                                         deposit_maturity_date=today + timedelta(days=300))

    def page(self, **params):
        return self.client.get(reverse('holding-list'), params)

    def html(self, **params):
        return self.page(**params).content.decode()


class OptionsTests(Base):
    def test_only_the_kinds_the_person_holds_are_offered(self):
        values = {o['value'] for o in get_user_investment_types(self.user)}
        self.assertEqual(values, {'MUTUAL_FUND', 'FD', 'RD'})

    def test_a_bank_account_is_not_an_investment_kind(self):
        self.assertNotIn('SAVINGS_ACCOUNT', {o['value'] for o in get_user_investment_types(self.user)})

    def test_labels_are_readable_and_sorted(self):
        labels = [o['label'] for o in get_user_investment_types(self.user)]
        self.assertEqual(labels, sorted(labels, key=str.lower))
        self.assertNotIn('MUTUAL_FUND', labels)

    def test_a_closed_account_is_not_offered(self):
        Account.objects.filter(pk=self.rd.pk).update(is_active=False)
        self.assertNotIn('RD', {o['value'] for o in get_user_investment_types(self.user)})

    def test_search_narrows_the_options(self):
        self.assertEqual({o['value'] for o in get_user_investment_types(self.user, q='mutual')}, {'MUTUAL_FUND'})

    def test_the_options_come_from_the_filter_api(self):
        response = self.client.get(reverse('filter-options-api'), {'page': 'investments', 'filter': 'type'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual({o['value'] for o in response.json()['options']}, {'MUTUAL_FUND', 'FD', 'RD'})

    def test_another_persons_accounts_are_never_offered(self):
        other = User.objects.create_user('other', 'other@example.com', 'pw')
        Account.objects.create(user=other, name='Their PPF', account_type='PPF', balance=D('5'), currency='₹')
        self.assertNotIn('PPF', {o['value'] for o in get_user_investment_types(self.user)})


class ConfigTests(TestCase):
    def test_it_is_a_filter_without_dates_search_or_sorting(self):
        self.assertEqual(INVESTMENT_FILTERS.page_key, 'investments')
        self.assertFalse(INVESTMENT_FILTERS.supports_time_period)
        self.assertFalse(INVESTMENT_FILTERS.supports_search)
        self.assertFalse(INVESTMENT_FILTERS.supports_sort)
        self.assertEqual([f.key for f in INVESTMENT_FILTERS.filters], ['type'])


class PageTests(Base):
    def test_the_toolbar_is_on_the_page_with_only_the_type_filter(self):
        html = self.html()
        self.assertIn('id="tmr-toolbar-investments"', html)
        self.assertIn('css/tmr_filter.css', html)
        self.assertNotIn('tmr-search-input', html)
        self.assertNotIn('tmr-time-dropdown-btn', html)

    def test_without_a_filter_everything_is_listed(self):
        html = self.html()
        for name in ('Winner Fund', 'Bank FD', 'Monthly RD'):
            self.assertIn(name, html, name)

    def test_one_kind_narrows_the_tabs(self):
        html = self.html(type='FD')
        self.assertIn('Bank FD', html)
        self.assertNotIn('Winner Fund', html)
        self.assertNotIn('Monthly RD', html)

    def test_several_kinds_are_all_kept(self):
        html = self.html(type=['MUTUAL_FUND', 'RD'])
        self.assertIn('Winner Fund', html)
        self.assertIn('Monthly RD', html)
        self.assertNotIn('Bank FD', html)

    def test_the_figures_follow_the_filter(self):
        everything = self.page().context['overview']['investments_value']
        only_fd = self.page(type='FD').context['overview']['investments_value']
        self.assertGreater(everything, only_fd)
        self.assertEqual(self.page(type='MUTUAL_FUND').context['investment_count'], 1)
        self.assertEqual(self.page(type='RD').context['investment_count'], 1)

    def test_the_allocation_is_only_of_the_chosen_kinds(self):
        labels = {row['label'] for row in self.page(type='FD').context['overview']['allocation']}
        self.assertEqual(len(labels), 1)

    def test_the_cash_section_follows_the_filter(self):
        # (the fund holdings cost more than the account holds, so the section is there; the account's name also sits in the
        # Add investment form, so the section's own title is what is looked for)
        self.assertIn('Cash in your investment accounts', self.html())
        self.assertNotIn('Cash in your investment accounts', self.html(type='FD'))
        self.assertIn('Cash in your investment accounts', self.html(type='MUTUAL_FUND'))

    def test_an_unknown_kind_shows_nothing_rather_than_everything(self):
        html = self.html(type='NOT_A_KIND')
        for name in ('Winner Fund', 'Bank FD', 'Monthly RD'):
            self.assertNotIn(name, html, name)

    def test_the_chosen_kind_is_in_the_applied_state(self):
        self.assertEqual(self.page(type='FD').context['applied_state']['filters'], {'type': ['FD']})

    def test_the_whole_page_is_inside_the_shell_the_filter_reloads(self):
        html = self.html()
        self.assertIn('id="investments-shell"', html)
        self.assertLess(html.index('id="investments-shell"'), html.index('id="investments-overview"'))
        self.assertLess(html.index('id="investments-shell"'), html.index('id="investmentTabs"'))


class HtmxTests(Base):
    def test_a_filter_reload_gets_only_the_content_with_its_toolbar(self):
        response = self.client.get(reverse('holding-list'), {'type': 'FD'}, HTTP_HX_REQUEST='true')
        html = response.content.decode()
        self.assertTrue(html.lstrip().startswith('<div id="investments-shell">'))
        self.assertNotIn('<html', html)
        self.assertIn('tmr-toolbar-investments', html)
        self.assertIn('Bank FD', html)
        self.assertNotIn('Winner Fund', html)
        self.assertIn('HX-Request', response['Vary'])

    def test_the_page_header_and_modals_stay_out_of_the_reload(self):
        html = self.client.get(reverse('holding-list'), HTTP_HX_REQUEST='true').content.decode()
        self.assertNotIn('id="addHoldingModal"', html)
        self.assertNotIn('Print report', html)

"""The Sort menu of the Investments page: every tab sorts, each tab keeps its own choice, and the default is the old order."""
import json
import re
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from expenses import holdings_service as hs
from expenses import investments_sort as sorting
from expenses.models import Account, Holding, UserProfile, Valuation


class Row:
    """Stands in for a holding in the pure tests."""
    def __init__(self, pk, name, cost, value, currency='₹'):
        self.pk, self.instrument_name, self.cost_basis, self.current_value, self.currency = pk, name, D(cost), D(value), currency
        self.has_gain = value is not None and cost is not None
        self.gain = D(value) - D(cost)


class ChoiceTests(SimpleTestCase):
    def test_every_tab_has_choices_and_the_first_is_its_default(self):
        groups = sorting.sort_groups()
        self.assertEqual(set(groups), set(sorting.TABS))
        self.assertEqual(groups['market'][0]['key'], 'gain_desc')
        self.assertEqual(groups['deposits'][0]['key'], 'value_desc')
        self.assertEqual(groups['sips'][0]['key'], 'next_asc')
        self.assertEqual(groups['sold'][0]['key'], 'last_desc')
        for tab, options in groups.items():
            self.assertEqual(len({o['key'] for o in options}), len(options), tab)
            self.assertTrue(all(o['label'] for o in options), tab)

    def test_the_address_value_is_read_per_tab_and_junk_is_ignored(self):
        self.assertEqual(sorting.parse('market.gain_desc,sold.name_asc'), {'market': 'gain_desc', 'sold': 'name_asc'})
        self.assertEqual(sorting.parse('date_desc'), {})                              # the toolbar's own default word
        self.assertEqual(sorting.parse('market.nope,nothing.name_asc,,x'), {})
        self.assertEqual(sorting.parse(None), {})

    def test_market_sorts_by_gain_invested_value_and_name(self):
        rows = [Row(1, 'Beta', 1000, 1500), Row(2, 'alpha', 3000, 3200), Row(3, 'Gamma', 500, 400)]
        names = lambda raw: [r.instrument_name for r in sorting.apply(rows, 'market', raw)]
        self.assertEqual(names(''), ['Beta', 'alpha', 'Gamma'])                       # the default: gain, highest
        self.assertEqual(names('market.added'), ['Beta', 'alpha', 'Gamma'])
        self.assertEqual(names('market.gain_desc'), ['Beta', 'alpha', 'Gamma'])      # +500, +200, -100
        self.assertEqual(names('market.gain_asc'), ['Gamma', 'alpha', 'Beta'])
        self.assertEqual(names('market.invested_desc'), ['alpha', 'Beta', 'Gamma'])
        self.assertEqual(names('market.value_asc'), ['Gamma', 'Beta', 'alpha'])
        self.assertEqual(names('market.name_asc'), ['alpha', 'Beta', 'Gamma'])         # not case-sensitive
        self.assertEqual(names('market.name_desc'), ['Gamma', 'Beta', 'alpha'])

    def test_a_holding_with_no_gain_yet_goes_last_both_ways(self):
        unknown = Row(4, 'No value yet', 100, 100)
        unknown.has_gain = False
        rows = [unknown, Row(1, 'A', 100, 150), Row(2, 'B', 100, 50)]
        for raw in ('market.gain_desc', 'market.gain_asc'):
            self.assertEqual(sorting.apply(rows, 'market', raw)[-1].instrument_name, 'No value yet', raw)

    def test_amounts_in_another_currency_are_compared_in_the_persons_currency(self):
        rows = [Row(1, 'Rupee fund', 50000, 50000), Row(2, 'Dollar fund', 1000, 1000, currency='$')]
        money = lambda amount, currency: amount * 80 if currency == '$' else amount
        first = sorting.apply(rows, 'market', 'market.invested_desc', money)[0]
        self.assertEqual(first.instrument_name, 'Dollar fund')                         # $1,000 is ₹80,000

    def test_deposit_rows_sort_and_unknown_values_go_last(self):
        rows = [{'name': 'B FD', 'value': D(200), 'invested': D(100), 'gain': D(100), 'rate': D('7'), 'maturity': None},
                {'name': 'A FD', 'value': D(100), 'invested': None, 'gain': None, 'rate': D('8'), 'maturity': timezone.localdate()},
                {'name': 'C FD', 'value': D(300), 'invested': D(250), 'gain': D(50), 'rate': None, 'maturity': timezone.localdate() + timedelta(days=9)}]
        names = lambda raw, tab='deposits': [r['name'] for r in sorting.apply(rows, tab, raw)]
        self.assertEqual(names(''), ['C FD', 'B FD', 'A FD'])                          # value, highest
        self.assertEqual(names('deposits.invested_desc'), ['C FD', 'B FD', 'A FD'])
        self.assertEqual(names('deposits.invested_asc'), ['B FD', 'C FD', 'A FD'])     # no invested figure: last
        self.assertEqual(names('deposits.rate_desc'), ['A FD', 'B FD', 'C FD'])
        self.assertEqual(names('deposits.maturity_asc'), ['A FD', 'C FD', 'B FD'])
        self.assertEqual(names('schemes.name_desc', 'schemes'), ['C FD', 'B FD', 'A FD'])
        self.assertEqual(names('deposits.name_desc'), ['C FD', 'B FD', 'A FD'])

    def test_each_tab_reads_only_its_own_choice(self):
        rows = [{'name': 'B', 'value': D(1), 'invested': None, 'gain': None, 'rate': None, 'maturity': None},
                {'name': 'A', 'value': D(2), 'invested': None, 'gain': None, 'rate': None, 'maturity': None}]
        raw = 'market.name_desc,deposits.name_asc'
        self.assertEqual([r['name'] for r in sorting.apply(rows, 'deposits', raw)], ['A', 'B'])
        self.assertEqual([r['name'] for r in sorting.apply(rows, 'schemes', raw)], ['A', 'B'])      # its default: value, highest


class PageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='sorter', password='password')
        UserProfile.objects.get_or_create(user=self.user, defaults={'currency': '₹'})
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.mf = Account.objects.create(user=self.user, name='Funds', account_type='MUTUAL_FUND', balance=D('0'), currency='₹')
        # (name, units, price, today's NAV): gains +500, +400, -2,000
        for name, units, price, nav in (('Beta Fund', '10', '100', '150'), ('Alpha Fund', '100', '50', '54'),
                                        ('Gamma Fund', '20', '500', '400')):
            h = hs.create_holding(self.mf, name=name, units=units, price=price, date=self.today - timedelta(days=60))
            Valuation.objects.create(holding=h, value=D(units) * D(nav), as_of_date=self.today, unit_nav=D(nav))
        mk = lambda name, kind, bal, **kw: Account.objects.create(user=self.user, name=name, account_type=kind, balance=D(bal), currency='₹', **kw)
        self.fd_small = mk('Small FD', 'FD', 0, deposit_principal=D(10000), deposit_rate=D('6'),
                           deposit_start_date=self.today - timedelta(days=30), deposit_maturity_date=self.today + timedelta(days=300))
        self.fd_big = mk('Big FD', 'FD', 0, deposit_principal=D(90000), deposit_rate=D('7'),
                         deposit_start_date=self.today - timedelta(days=30), deposit_maturity_date=self.today + timedelta(days=100))

    def names(self, response, key):
        return [getattr(h, 'instrument_name', None) or h['name'] for h in (response.context['overview'][key] if key != 'holdings' else response.context['holdings'])]

    def test_the_market_tab_follows_the_sort_in_the_address(self):
        page = lambda sort='': self.client.get(reverse('holding-list'), {'sort': sort} if sort else {})
        self.assertEqual(self.names(page(), 'holdings'), ['Beta Fund', 'Alpha Fund', 'Gamma Fund'])          # gain, highest (the default)
        self.assertEqual(self.names(page('market.gain_desc'), 'holdings'), ['Beta Fund', 'Alpha Fund', 'Gamma Fund'])
        self.assertEqual(self.names(page('market.added'), 'holdings'), ['Beta Fund', 'Alpha Fund', 'Gamma Fund'])
        self.assertEqual(self.names(page('market.gain_asc'), 'holdings'), ['Gamma Fund', 'Alpha Fund', 'Beta Fund'])
        self.assertEqual(self.names(page('market.invested_desc'), 'holdings'), ['Gamma Fund', 'Alpha Fund', 'Beta Fund'])
        self.assertEqual(self.names(page('market.name_asc'), 'holdings'), ['Alpha Fund', 'Beta Fund', 'Gamma Fund'])

    def test_another_tab_is_sorted_by_its_own_choice_at_the_same_time(self):
        response = self.client.get(reverse('holding-list'), {'sort': 'market.name_desc,deposits.name_asc'})
        self.assertEqual(self.names(response, 'holdings'), ['Gamma Fund', 'Beta Fund', 'Alpha Fund'])
        self.assertEqual(self.names(response, 'deposits'), ['Big FD', 'Small FD'])
        response = self.client.get(reverse('holding-list'), {'sort': 'market.name_desc,deposits.invested_asc'})
        self.assertEqual(self.names(response, 'deposits'), ['Small FD', 'Big FD'])
        response = self.client.get(reverse('holding-list'))
        self.assertEqual(self.names(response, 'deposits'), ['Big FD', 'Small FD'])                          # value, highest

    def test_a_stale_or_unknown_sort_never_breaks_the_page(self):
        for raw in ('market.sideways', 'x.y,z', 'date_desc', ',,,', 'name_asc'):
            response = self.client.get(reverse('holding-list'), {'sort': raw})
            self.assertEqual(response.status_code, 200, raw)
            self.assertEqual(self.names(response, 'holdings'), ['Beta Fund', 'Alpha Fund', 'Gamma Fund'], raw)

    def test_the_toolbar_carries_the_choices_of_every_tab(self):
        html = self.client.get(reverse('holding-list')).content.decode()
        self.assertIn('id="tmr-sort-dropdown-btn"', html)
        config = json.loads(re.search(r'id="tmr-filter-config-investments" type="application/json">\s*(.*?)\s*</script>', html, re.S).group(1))
        self.assertEqual(set(config['sort_groups']), set(sorting.TABS))
        self.assertEqual(config['sort_groups']['market'][0], {'key': 'gain_desc', 'label': 'Gain, highest'})

    def test_the_phone_cards_follow_the_same_order_as_the_table(self):
        html = self.client.get(reverse('holding-list'), {'sort': 'market.gain_asc'}).content.decode()
        pane = html.split('id="iv-pane-market"')[1].split('id="iv-pane-deposits"')[0]
        table, cards = pane.split('hld-cards"', 1)[0], pane.split('hld-cards"', 1)[1]
        first_seen = lambda part: sorted(('Gamma Fund', 'Alpha Fund', 'Beta Fund'), key=part.index)
        self.assertEqual(first_seen(table), ['Gamma Fund', 'Alpha Fund', 'Beta Fund'])
        self.assertEqual(first_seen(cards), first_seen(table))

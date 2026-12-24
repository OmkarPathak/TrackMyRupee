"""Which cards the Simple dashboard shows and in what order: the saved layout is checked on the way out, the cards are arranged
into rows of fixed sizes, and the page draws exactly those rows and works out only the cards that are on."""
from unittest.mock import patch

from django.urls import reverse

from expenses import dashboard_simple, simple_layout
from expenses.models import UserProfile
from expenses.simple_layout import arrange, resolve
from expenses.tests.test_simple_dashboard import Base

STANDARD = ['stats', 'insight', 'coming_up', 'recent', 'net_worth', 'available_cash', 'goals', 'cards', 'shortcuts']


def ids(layout):
    return [b.id for b in layout.blocks]


def rows_of(layout, **kwargs):
    return [[b.id for b in row['blocks']] for row in arrange(layout, **kwargs)]


def saved(*entries, **extra):
    return dict(blocks=[dict(id=e) if isinstance(e, str) else e for e in entries], **extra)


class ResolveTests(Base):
    def test_nothing_saved_is_the_standard_layout_with_everything_on(self):
        layout = resolve({})
        self.assertEqual(ids(layout), STANDARD)
        self.assertEqual([b.id for b in layout.blocks if not b.on], ['available_cash', 'cards'])       # a card added later starts off
        self.assertFalse(layout.hide_empty)

    def test_anything_that_is_not_a_layout_is_the_standard_one(self):
        for junk in (None, [], 'x', 5, {'blocks': 'nope'}, {'blocks': [1, None, 'a']}):
            self.assertEqual(ids(resolve(junk)), STANDARD, junk)

    def test_a_saved_order_and_switches_are_kept(self):
        layout = resolve(saved('goals', dict(id='recent', on=False), 'stats'))
        self.assertEqual(ids(layout)[:3], ['goals', 'recent', 'stats'])
        self.assertEqual([b.on for b in layout.blocks[:3]], [True, False, True])

    def test_cards_left_out_come_after_the_others_and_unknown_or_repeated_ones_are_dropped(self):
        layout = resolve(saved('goals', 'ghost', 'goals', 'stats'))
        self.assertEqual(ids(layout), ['goals', 'stats', 'insight', 'coming_up', 'recent', 'net_worth', 'available_cash', 'cards', 'shortcuts'])

    def test_a_switch_that_is_not_true_or_false_falls_back_to_the_cards_default(self):
        layout = resolve(saved(dict(id='goals', on='no'), dict(id='recent', on=0)))
        self.assertEqual([b.on for b in layout.blocks[:2]], [True, True])

    def test_an_option_must_be_one_of_the_allowed_values(self):
        layout = resolve(saved(dict(id='coming_up', opts={'days': 14, 'limit': 99}), dict(id='recent', opts={'limit': True}),
                               dict(id='goals', opts='x')))
        self.assertEqual(layout.opts('coming_up'), {'days': 14, 'limit': 4, 'sort': 'date', 'income': True, 'transfers': True})
        self.assertEqual(layout.opts('recent'), {'limit': 4, 'transfers': True})
        self.assertEqual(layout.opts('goals'), {'limit': 2, 'order': 'progress'})

    def test_the_standard_options_are_what_the_page_has_always_used(self):
        layout = resolve({})
        self.assertEqual((layout.opts('coming_up'), layout.opts('recent'), layout.opts('goals')),
                         ({'days': 7, 'limit': 4, 'sort': 'date', 'income': True, 'transfers': True},
                          {'limit': 4, 'transfers': True}, {'limit': 2, 'order': 'progress'}))

    def test_hide_empty_is_only_ever_true_or_false(self):
        self.assertTrue(resolve({'hide_empty': True}).hide_empty)
        self.assertFalse(resolve({'hide_empty': 'yes'}).hide_empty)

    def test_every_card_has_a_template(self):
        import pathlib
        for b in resolve({}).blocks:
            self.assertTrue(pathlib.Path('templates', b.template).exists(), b.template)


class ArrangeTests(Base):
    def test_the_standard_rows(self):
        self.assertEqual(rows_of(resolve({})), [['stats'], ['insight'], ['coming_up', 'recent'], ['net_worth', 'goals'], ['shortcuts']])

    def test_half_cards_pair_in_order_whatever_the_order(self):
        layout = resolve(saved('goals', 'recent', 'net_worth', 'coming_up'))
        self.assertEqual(rows_of(layout)[:2], [['goals', 'recent'], ['net_worth', 'coming_up']])

    def test_a_half_card_alone_fills_its_row(self):
        rows = arrange(resolve(saved(dict(id='goals', on=False))))
        self.assertEqual([r['kind'] for r in rows], ['full', 'full', 'pair', 'single', 'full'])
        self.assertEqual(rows[3]['blocks'][0].id, 'net_worth')

    def test_a_full_card_between_half_cards_breaks_the_pairing(self):
        rows = arrange(resolve(saved('coming_up', 'stats', 'recent', 'net_worth')))
        self.assertEqual([[b.id for b in r['blocks']] for r in rows[:3]], [['coming_up'], ['stats'], ['recent', 'net_worth']])
        self.assertEqual([r['kind'] for r in rows[:3]], ['single', 'full', 'pair'])

    def test_a_card_switched_off_is_not_in_any_row(self):
        flat = [i for row in rows_of(resolve(saved(dict(id='shortcuts', on=False)))) for i in row]
        self.assertNotIn('shortcuts', flat)

    def test_the_insight_is_left_out_while_insights_are_off(self):
        flat = [i for row in rows_of(resolve({}), insights_on=False) for i in row]
        self.assertNotIn('insight', flat)

    def test_empty_cards_are_hidden_only_when_asked(self):
        empty = {'goals', 'recent', 'stats'}
        kept = [i for row in rows_of(resolve({}), empty=empty) for i in row]
        self.assertIn('goals', kept)
        hidden = [i for row in rows_of(resolve({'hide_empty': True}), empty=empty) for i in row]
        self.assertNotIn('goals', hidden)
        self.assertNotIn('recent', hidden)
        self.assertIn('stats', hidden)             # the figures are never "empty"


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.schedule('Rent', 100, 3)          # Coming up only appears while something is scheduled

    def set_layout(self, layout):
        UserProfile.objects.filter(user=self.user).update(simple_layout=layout)

    def html(self):
        return self.page().content.decode()

    def positions(self, html, *card_ids):
        return [html.index(f'id="{c}"') for c in card_ids]

    def test_coming_up_is_left_out_while_nothing_is_scheduled(self):
        from expenses.models import RecurringTransaction
        RecurringTransaction.objects.filter(user=self.user).delete()
        self.assertNotIn('id="simple-coming-up"', self.html())
        self.schedule('Rent', 100, 3)
        self.assertIn('id="simple-coming-up"', self.html())

    def test_a_new_account_has_the_standard_layout_saved_as_nothing(self):
        self.assertEqual(UserProfile.objects.get(user=self.user).simple_layout, {})

    def test_the_page_has_the_same_cards_in_the_same_order_as_before(self):
        html = self.html()
        order = self.positions(html, 'tour-hero-card', 'simple-coming-up', 'simple-recent', 'bento-card-networth', 'simple-goals',
                               'simple-switch-nudge')
        self.assertEqual(order, sorted(order))
        self.assertIn('class="sdx-stats"', html)
        self.assertIn('sdx-links-wrap', html)
        self.assertNotIn('sdx-cols-one', html)

    def test_a_saved_order_is_the_order_on_the_page(self):
        self.set_layout(saved('goals', 'recent', 'coming_up', 'net_worth'))
        html = self.html()
        order = self.positions(html, 'simple-goals', 'simple-recent', 'simple-coming-up', 'bento-card-networth')
        self.assertEqual(order, sorted(order))

    def test_a_card_switched_off_is_not_on_the_page(self):
        self.set_layout(saved(dict(id='goals', on=False)))
        html = self.html()
        self.assertNotIn('id="simple-goals"', html)
        self.assertIn('sdx-cols-one', html)        # the net worth card takes the row
        self.assertIn('id="bento-card-networth"', html)

    def test_the_top_card_and_the_foot_are_always_there(self):
        self.set_layout(saved(*[dict(id=i, on=False) for i in STANDARD]))
        html = self.html()
        self.assertIn('id="tour-hero-card"', html)
        self.assertIn('id="simple-switch-nudge"', html)
        for gone in ('sdx-stats', 'simple-coming-up', 'simple-recent', 'simple-goals', 'sdx-links-wrap'):
            self.assertNotIn(gone, html)

    def test_hiding_empty_cards_drops_the_empty_goals_card(self):
        self.set_layout({'hide_empty': True})
        self.assertNotIn('id="simple-goals"', self.html())
        self.set_layout({'hide_empty': False})
        self.assertIn('id="simple-goals"', self.html())

    def test_hiding_empty_cards_keeps_the_ones_with_something_in_them(self):
        self.spend(100)
        self.set_layout({'hide_empty': True})
        self.assertIn('id="simple-recent"', self.html())

    def test_a_broken_saved_layout_still_draws_the_standard_page(self):
        self.set_layout({'blocks': [{'id': 'goals', 'on': 'maybe', 'opts': 5}, 'junk', None], 'hide_empty': 'x'})
        html = self.html()
        for card in ('simple-coming-up', 'simple-recent', 'bento-card-networth', 'simple-goals'):
            self.assertIn(f'id="{card}"', html)


class OnlyWhatIsOnTests(Base):
    def test_a_card_that_is_off_is_not_worked_out(self):
        layout = resolve(saved(dict(id='coming_up', on=False), dict(id='recent', on=False), dict(id='goals', on=False)))
        with patch.object(dashboard_simple, 'coming_up') as up, patch.object(dashboard_simple, 'recent_transactions') as rec, \
                patch.object(dashboard_simple, 'top_goals') as goals:
            context = dashboard_simple.build(self.user, dashboard_simple.date.today(), layout)
        for fn in (up, rec, goals):
            fn.assert_not_called()
        self.assertEqual((context['coming_up'], context['recent'], context['goals']), ([], [], []))

    def test_the_options_reach_the_queries(self):
        layout = resolve(saved(dict(id='coming_up', opts={'days': 30, 'limit': 8}), dict(id='recent', opts={'limit': 6}),
                               dict(id='goals', opts={'limit': 5})))
        with patch.object(dashboard_simple, 'coming_up', return_value=[]) as up, \
                patch.object(dashboard_simple, 'recent_transactions', return_value=[]) as rec, \
                patch.object(dashboard_simple, 'top_goals', return_value=[]) as goals:
            dashboard_simple.build(self.user, dashboard_simple.date.today(), layout)
        self.assertEqual(up.call_args.args[2:], (8, 30))
        self.assertEqual(rec.call_args.args[1], 6)
        self.assertEqual(goals.call_args.args[1], 5)

    def test_more_recent_rows_are_shown_when_chosen(self):
        for n in range(8):
            self.spend(10 + n, description=f'Item {n}')
        UserProfile.objects.filter(user=self.user).update(simple_layout=saved(dict(id='recent', opts={'limit': 6})))
        self.assertEqual(self.page().content.decode().count('Item '), 6)

    def test_without_a_layout_the_build_is_what_it_was(self):
        with patch.object(dashboard_simple, 'coming_up', return_value=[]) as up, \
                patch.object(dashboard_simple, 'recent_transactions', return_value=[]) as rec:
            dashboard_simple.build(self.user, dashboard_simple.date.today())
        self.assertEqual(up.call_args.args[2:], (4, 7))
        self.assertEqual(rec.call_args.args[1], 4)


class FixedPartsTests(Base):
    def test_the_standard_order_and_sizes_are_what_the_module_says(self):
        self.assertEqual(list(simple_layout.DEFAULT_ORDER), STANDARD)
        self.assertEqual({b.id: b.size for b in simple_layout.BLOCKS.values()},
                         {'stats': 'full', 'coming_up': 'half', 'recent': 'half', 'net_worth': 'half', 'goals': 'half', 'cards': 'half', 'available_cash': 'half',
                          'insight': 'full', 'shortcuts': 'full'})

    def test_the_url_for_the_page_is_unchanged(self):
        self.assertEqual(reverse('home'), '/dashboard/')

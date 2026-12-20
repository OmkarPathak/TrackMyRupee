"""Which links the Shortcuts card shows on the Simple dashboard, and in what order."""
import re

from django.urls import NoReverseMatch, reverse

from expenses import simple_layout
from expenses.models import UserProfile
from expenses.simple_layout import describe, from_form, resolve
from expenses.tests.test_simple_dashboard import Base
from expenses.tests.test_simple_layout_settings import post


class ShortcutsTests(Base):
    def lay(self, links, on=True):
        UserProfile.objects.filter(user=self.user).update(simple_layout={'blocks': [{'id': 'shortcuts', 'on': on, 'opts': {'links': links}}]})

    def shown(self):
        html = self.page().content.decode()
        nav = html[html.index('sdx-links-wrap'):]
        nav = nav[:nav.index('</nav>')]
        return re.findall(r'<i class="bi bi-([a-z0-9-]+)"', nav)

    def test_every_link_points_at_a_real_page(self):
        for key, (label, icon, url_name, query, needs) in simple_layout.SHORTCUTS.items():
            try:
                reverse(url_name)
            except NoReverseMatch:
                self.fail(key)

    def test_the_standard_links_are_five_tiles_and_an_all_pages_tile(self):
        icons = self.shown()
        self.assertEqual(icons, ['list-columns-reverse', 'wallet2', 'bank', 'pie-chart', 'bullseye', 'grid'])
        html = self.page().content.decode()
        self.assertIn('id="simple-all-pages"', html)
        self.assertIn('data-bs-target="#moreMenuSheet"', html)
        self.assertIn('d-lg-none', html[html.index('id="simple-all-pages"') - 120:html.index('id="simple-all-pages"')])   # phone only

    def test_only_the_chosen_links_in_the_chosen_order(self):
        self.lay(['goals', 'accounts', 'settings'])
        self.assertEqual(self.shown(), ['bullseye', 'bank', 'gear', 'grid'])      # the last is the All pages tile

    def test_the_detailed_link_keeps_its_id_and_address(self):
        self.lay(['detailed'])
        html = self.page().content.decode()
        self.assertIn('id="simple-detailed-link" href="/dashboard/?view=detailed"', html)

    def test_a_link_for_a_feature_the_person_does_not_have_stays_out(self):
        self.lay(['loans', 'family', 'goals'])
        icons = self.shown()
        self.assertIn('bullseye', icons)
        self.assertEqual(icons.count('bullseye'), 1)
        self.assertEqual('shield-lock' in icons, bool(self.user.profile.can_track_loans))

    def test_a_link_that_does_not_exist_is_dropped_and_none_means_the_standard_five(self):
        self.assertEqual(resolve({'blocks': [{'id': 'shortcuts', 'opts': {'links': ['ghost', 'goals', 'goals']}}]}).opts('shortcuts')['links'], ['goals'])
        self.assertEqual(resolve({'blocks': [{'id': 'shortcuts', 'opts': {'links': ['ghost']}}]}).opts('shortcuts')['links'], list(simple_layout.DEFAULT_SHORTCUTS))

    def test_the_card_off_shows_no_links(self):
        self.lay(['goals'], on=False)
        self.assertNotIn('sdx-links-wrap', self.page().content.decode())

    def test_the_settings_offer_every_link_in_the_chosen_order(self):
        raw = from_form(post(('order', 'shortcuts'), ('on__shortcuts', 'on'), ('opt__shortcuts__links', 'settings'), ('opt__shortcuts__links', 'goals')))
        layout = resolve(raw)
        field = describe(layout)[0]['fields'][0]
        self.assertEqual([i['value'] for i in field['items']][:2], ['settings', 'goals'])
        self.assertEqual(len(field['items']), len(simple_layout.SHORTCUTS))
        self.assertEqual([i['on'] for i in field['items']][:3], [True, True, False])

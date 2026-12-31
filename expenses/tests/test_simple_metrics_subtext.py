"""The Income, Spent and Saved tiles on the Simple dashboard each carry a short second line, at every width, so the
three are the same height. The saving rate is that line's text, not a second figure beside the amount."""
import pathlib
import re

from django.test import SimpleTestCase
from django.urls import reverse

from expenses.tests.test_simple_dashboard import Base

CSS = pathlib.Path('static/css/dashboard_simple.css')


class TileTextTests(Base):
    def tiles(self):
        html = self.client.get(reverse('home')).content.decode()
        block = html[html.index('class="sdx-stats"'):]
        return re.findall(r'<a class="sdx-stat".*?</a>', block, re.S)[:3]

    def sub(self, tile):
        return re.sub(r'\s+', ' ', re.search(r'<span class="sdx-sub[^"]*"[^>]*>(.*?)</span>', tile, re.S).group(1)).strip()

    def test_every_tile_has_a_second_line(self):
        self.earn(100000)
        self.assertEqual(len(self.tiles()), 3)
        for tile in self.tiles():
            self.assertIn('sdx-sub', tile)

    def test_income_says_it_is_for_the_cycle(self):
        self.earn(100000)
        self.assertEqual(self.sub(self.tiles()[0]), 'this cycle')

    def test_spent_names_the_budget_when_there_is_one(self):
        self.budget(88000)
        self.earn(100000)
        self.assertEqual(self.sub(self.tiles()[1]), 'of ₹88,000 budget')

    def test_spent_says_so_when_there_is_no_budget(self):
        self.earn(100000)
        self.assertEqual(self.sub(self.tiles()[1]), 'no budget set')

    def test_saved_gives_the_rate_as_a_share_of_income(self):
        self.earn(100000)
        self.spend(25000)
        tile = self.tiles()[2]
        self.assertEqual(self.sub(tile), '75% of income')
        self.assertIn('sdx-sub-good', tile)

    def test_saved_falls_back_to_the_cycle_without_income(self):
        self.assertEqual(self.sub(self.tiles()[2]), 'this cycle')

    def test_the_rate_is_said_once(self):
        self.earn(100000)
        self.assertEqual(self.tiles()[2].count('100%'), 1)


class StyleTests(SimpleTestCase):
    def test_the_second_line_shows_at_every_width(self):
        css = CSS.read_text()
        self.assertIn('.sdx-sub { display: block;', css)
        self.assertNotIn('.sdx-sub { display: none', css)

    def test_it_uses_theme_colours(self):
        css = CSS.read_text()
        self.assertIn('color: var(--bs-secondary-color)', css.split('.sdx-sub { display: block;')[1].split('}')[0])
        self.assertIn('.sdx-sub-good { color: var(--sdx-green); }', css)

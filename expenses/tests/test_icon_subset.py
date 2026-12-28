from django.test import SimpleTestCase

from finance_tracker import icon_subset


class IconSubsetTests(SimpleTestCase):
    def test_every_icon_the_app_uses_is_in_the_small_font(self):
        missing = icon_subset.used_codes() - icon_subset.small_font_codes()
        names = sorted(name for name, code in icon_subset.all_icons().items() if code in missing)
        self.assertEqual(names, [], 'the small icon font is out of date: run `python manage.py subset_icons` and commit the result.')

    def test_every_other_icon_still_has_a_font(self):
        css = icon_subset.CSS.read_text(encoding='utf-8')
        full = css[css.index(icon_subset.FULL_FONT.name):].split('}')[0]
        rest = set(icon_subset.all_icons().values()) - icon_subset.small_font_codes()
        self.assertIn(icon_subset.ranges(rest), full)

    def test_the_small_font_claims_the_space_so_icons_sit_level(self):
        self.assertIn(0x20, icon_subset.small_font_codes(), 'without it browsers draw every icon too high')

    def test_it_is_worth_having(self):
        self.assertLess(icon_subset.SMALL_FONT.stat().st_size, icon_subset.FULL_FONT.stat().st_size * 0.4)

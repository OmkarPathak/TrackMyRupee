"""The colour themes: free for everyone, saved to the account, readable, and never a change to what the app looks like without one."""
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from expenses.colours import FOREST, THEMES
from expenses.models import UserProfile

CSS = (Path(settings.BASE_DIR) / 'static' / 'style.css').read_text()


def tokens(selector):
    """The colours set by the rule whose selector is exactly this."""
    found = re.search(r'^' + re.escape(selector) + r' \{(.*?)\}', CSS, re.S | re.M)
    return dict(re.findall(r'(--[\w-]+): ([^;]+);', found.group(1))) if found else {}


def contrast(one, two):
    def light(colour):
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        parts = [p / 12.92 if p <= .03928 else ((p + .055) / 1.055) ** 2.4 for p in parts]
        return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]
    low, high = sorted((light(one), light(two)))
    return (high + .05) / (low + .05)


class StylesTests(TestCase):
    themes = [t for t in THEMES if t.key != FOREST]

    def day_and_night(self, theme):
        day = tokens(f'[data-colours="{theme.key}"]')
        return day, {**day, **tokens(f'[data-bs-theme="dark"][data-colours="{theme.key}"]')}

    def test_six_themes_and_forest_has_no_styles_of_its_own(self):
        self.assertEqual([t.key for t in THEMES], ['forest', 'ocean', 'violet', 'berry', 'coffee', 'graphite'])
        self.assertNotIn('data-colours="forest"', CSS)

    def test_the_drawings_show_the_colours_the_styles_use(self):
        for theme in self.themes:
            day, night = self.day_and_night(theme)
            with self.subTest(theme.key):
                self.assertEqual((day['--brand'], day['--page'], day['--page-3']), (theme.day.button, theme.day.page, theme.day.line))
                self.assertEqual((night['--brand'], night['--night'], night['--night-card'], night['--night-line']), tuple(theme.night))

    def test_words_and_edges_can_be_read_in_every_theme(self):
        for theme in self.themes:
            day, night = self.day_and_night(theme)
            with self.subTest(theme.key):
                for look in (day, night):
                    self.assertGreaterEqual(contrast('#ffffff', look['--brand']), 4.5)             # words on a button
                for page in ('--page', '--page-2'):
                    self.assertGreaterEqual(contrast(day['--brand-text'], day[page]), 4.5)
                    self.assertGreaterEqual(contrast('#0f7657', day[page]), 4.5)                   # money in
                for card in ('--night', '--night-card', '--night-2', '--night-3'):
                    self.assertGreaterEqual(contrast(night['--brand-text'], night[card]), 4.5)
                self.assertGreaterEqual(contrast(night['--night-edge'], night['--night-card']), 3)     # the edge of a box to type in
                self.assertGreaterEqual(contrast(night['--brand'], night['--night-card']), 3)

    def test_the_numbers_for_see_through_colours_match(self):
        for theme in self.themes:
            for look in self.day_and_night(theme):
                for name in ('--brand', '--brand-text'):
                    hexed = look[name]
                    self.assertEqual(look[name + '-rgb'], ', '.join(str(int(hexed[i:i + 2], 16)) for i in (1, 3, 5)), theme.key)

    def test_money_keeps_its_colours(self):
        for theme in self.themes:
            for look in self.day_and_night(theme):
                self.assertFalse([name for name in look if 'success' in name or 'danger' in name])


class ChoosingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('viewer', 'viewer@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True, consent_granted=True, app_tour_pending=False)
        self.client.force_login(self.user)

    def html_tag(self, url='all-transactions'):
        page = self.client.get(reverse(url)).content.decode()
        return re.search(r'<html[^>]*>', page).group(0), page

    def choose(self, key):
        return self.client.post(reverse('colours'), {'colour_theme': key})

    def test_everyone_starts_on_forest_and_the_page_says_nothing_about_it(self):
        tag, page = self.html_tag()
        self.assertNotIn('data-colours', tag)
        self.assertIn('<meta name="theme-color" content="#0F7657">', page)

    def test_every_theme_is_free_and_follows_the_account(self):
        self.assertEqual(self.user.profile.active_tier, 'FREE')
        for theme in THEMES[1:]:
            self.assertEqual(self.choose(theme.key).json(), {'success': True, 'colour_theme': theme.key})
            self.client.force_login(self.user)                                                # (another phone)
            tag, page = self.html_tag()
            self.assertIn(f'data-colours="{theme.key}"', tag)
            self.assertIn(f'<meta name="theme-color" content="{theme.day.button}">', page)
        self.choose('forest')
        self.assertNotIn('data-colours', self.html_tag()[0])

    def test_the_picker_shows_all_six_with_the_chosen_one_ticked(self):
        self.choose('berry')
        page = self.html_tag('profile-settings')[1]
        for theme in THEMES:
            self.assertIn(f'id="colours-{theme.key}"', page)
        self.assertEqual(re.findall(r'name="colour_theme" id="colours-(\w+)"[^>]* checked', page), ['berry'])

    def test_saving_the_profile_leaves_the_colours_alone(self):
        self.choose('coffee')
        self.client.post(reverse('profile-settings'), {'auth_email': 'viewer@example.com', 'salary_date': '5'})
        self.assertEqual(UserProfile.objects.get(user=self.user).colour_theme, 'coffee')

    def test_an_unknown_theme_is_refused_and_changes_nothing(self):
        for bad in ('', 'neon', '"><script>'):
            self.assertEqual(self.choose(bad).status_code, 400)
        self.assertEqual(UserProfile.objects.get(user=self.user).colour_theme, 'forest')

    def test_it_needs_a_signed_in_person_and_a_post(self):
        self.assertEqual(self.client.get(reverse('colours')).status_code, 405)
        self.client.logout()
        self.assertEqual(self.choose('ocean').status_code, 302)

    def test_the_shared_demo_account_is_not_changed_for_everyone(self):
        demo, _ = User.objects.get_or_create(username='demo')
        self.client.force_login(demo)
        self.assertIn('data-save=""', self.html_tag('profile-settings')[1])
        self.choose('ocean')
        self.assertEqual(UserProfile.objects.get(user=demo).colour_theme, 'forest')

    def test_public_pages_keep_the_apps_own_colours(self):
        self.choose('ocean')
        self.assertNotIn('data-colours="', self.html_tag('pricing')[0])
        self.client.logout()
        for name in ('pricing', 'account_login', 'privacy-policy'):
            self.assertNotIn('data-colours="', self.html_tag(name)[0], name)

    def test_a_theme_costs_no_extra_query(self):
        def queries():
            self.client.get(reverse('all-transactions'))
            with CaptureQueriesContext(connection) as seen:
                self.client.get(reverse('all-transactions'))
            return len(seen)
        plain = queries()
        self.choose('violet')
        self.assertEqual(queries(), plain)

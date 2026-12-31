"""Which dashboard a person sees is a setting: new accounts start on the simple one, Profile settings and a small
endpoint change it, and both choices are shown as small drawings that follow the theme."""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from expenses.models import UserProfile


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('viewer', 'viewer@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(dashboard_view='DETAILED', has_seen_tutorial=True, consent_granted=True, app_tour_pending=False)
        self.user.refresh_from_db()
        self.client.force_login(self.user)

    def view(self):
        return UserProfile.objects.get(user=self.user).dashboard_view

    def profile_post(self, **extra):
        data = {'auth_email': 'viewer@example.com', 'salary_date': '5', 'daily_reminder': 'on'}
        data.update(extra)
        return self.client.post(reverse('profile-settings'), data)


class DefaultTests(Base):
    def test_an_account_starts_on_the_simple_dashboard(self):
        self.assertEqual(User.objects.create_user('fresh').profile.dashboard_view, 'SIMPLE')

    def test_the_choices_are_simple_and_detailed(self):
        self.assertEqual(dict(UserProfile.DASHBOARD_VIEW_CHOICES), {'SIMPLE': 'Simple', 'DETAILED': 'Detailed'})


class ProfileSettingsTests(Base):
    def test_the_page_offers_both_with_the_current_one_selected(self):
        html = self.client.get(reverse('profile-settings')).content.decode()
        self.assertIn('id="dashboard-view-setting"', html)
        self.assertIn('id="dashboard-view-simple"', html)
        self.assertIn('id="dashboard-view-detailed"', html)
        self.assertRegex(html, r'id="dashboard-view-detailed"[^>]*checked')
        self.assertNotRegex(html, r'id="dashboard-view-simple"[^>]*checked')

    def test_the_page_shows_a_drawing_of_each(self):
        html = self.client.get(reverse('profile-settings')).content.decode()
        self.assertEqual(html.count('class="dv-thumb"'), 2)
        self.assertIn('css/dashboard_view.css', html)

    def test_the_selected_card_follows_the_setting(self):
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        html = self.client.get(reverse('profile-settings')).content.decode()
        self.assertRegex(html, r'id="dashboard-view-simple"[^>]*checked')
        self.assertNotRegex(html, r'id="dashboard-view-detailed"[^>]*checked')

    def test_saving_the_form_changes_the_dashboard(self):
        self.profile_post(dashboard_view='SIMPLE')
        self.assertEqual(self.view(), 'SIMPLE')
        self.profile_post(dashboard_view='DETAILED')
        self.assertEqual(self.view(), 'DETAILED')

    def test_a_post_without_the_field_leaves_it_alone(self):
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        self.profile_post()
        self.assertEqual(self.view(), 'SIMPLE')

    def test_an_unknown_value_is_refused_and_nothing_changes(self):
        response = self.profile_post(dashboard_view='FANCY')
        self.assertEqual(response.status_code, 200)          # the form is shown again with its error
        self.assertEqual(self.view(), 'DETAILED')

    def test_saving_the_rest_of_the_profile_still_works(self):
        self.profile_post(dashboard_view='SIMPLE', salary_date='12')
        profile = UserProfile.objects.get(user=self.user)
        self.assertEqual((profile.salary_date, profile.dashboard_view), (12, 'SIMPLE'))


class EndpointTests(Base):
    url = None

    def setUp(self):
        super().setUp()
        self.url = reverse('dashboard-view')

    def test_it_switches_and_returns_to_the_dashboard(self):
        response = self.client.post(self.url, {'dashboard_view': 'SIMPLE'})
        self.assertRedirects(response, reverse('home'), fetch_redirect_response=False)
        self.assertEqual(self.view(), 'SIMPLE')

    def test_it_goes_back_to_a_path_on_this_site(self):
        response = self.client.post(self.url, {'dashboard_view': 'SIMPLE', 'next': reverse('profile-settings')})
        self.assertRedirects(response, reverse('profile-settings'), fetch_redirect_response=False)

    def test_it_never_sends_the_person_to_another_site(self):
        for target in ('https://evil.example.com/', '//evil.example.com/path', 'javascript:alert(1)'):
            response = self.client.post(self.url, {'dashboard_view': 'SIMPLE', 'next': target})
            self.assertRedirects(response, reverse('home'), fetch_redirect_response=False)

    def test_it_answers_json_to_a_script(self):
        response = self.client.post(self.url, {'dashboard_view': 'SIMPLE'}, headers={'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual((response.status_code, response.json()), (200, {'success': True, 'dashboard_view': 'SIMPLE'}))

    def test_the_value_is_case_insensitive_and_trimmed(self):
        self.client.post(self.url, {'dashboard_view': ' simple '})
        self.assertEqual(self.view(), 'SIMPLE')

    def test_an_unknown_value_changes_nothing(self):
        response = self.client.post(self.url, {'dashboard_view': 'nope'}, headers={'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.view(), 'DETAILED')
        page = self.client.post(self.url, {'dashboard_view': ''})
        self.assertRedirects(page, reverse('profile-settings'), fetch_redirect_response=False)
        self.assertEqual(self.view(), 'DETAILED')

    def test_only_post_is_allowed(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_it_needs_a_signed_in_person(self):
        self.client.logout()
        response = self.client.post(self.url, {'dashboard_view': 'SIMPLE'})
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response['Location'])

    def test_switching_clears_the_cached_dashboard(self):
        cache.set(f'home_default_data_{self.user.pk}', {'stale': True}, 600)
        self.client.post(self.url, {'dashboard_view': 'SIMPLE'})
        self.assertIsNone(cache.get(f'home_default_data_{self.user.pk}'))

    def test_choosing_what_is_already_chosen_is_fine(self):
        self.client.post(self.url, {'dashboard_view': 'DETAILED'})
        self.assertEqual(self.view(), 'DETAILED')


class DrawingTests(TestCase):
    def draw(self, kind):
        return render_to_string('components/dashboard_view_preview.html', {'kind': kind})

    def test_each_choice_has_its_own_drawing_with_a_description_for_screen_readers(self):
        simple, detailed = self.draw('simple'), self.draw('detailed')
        self.assertIn('Drawing of the Simple dashboard', simple)
        self.assertIn('Drawing of the Detailed dashboard', detailed)
        self.assertNotEqual(simple, detailed)

    def test_the_drawings_take_their_colours_from_the_theme_not_from_fixed_values(self):
        for kind in ('simple', 'detailed'):
            svg = self.draw(kind)
            self.assertNotRegex(svg, r'#[0-9a-fA-F]{3,8}')
            self.assertNotIn('fill="', svg.replace('fill="none"', ''))

    def test_the_stylesheet_uses_only_theme_variables_and_the_apps_green(self):
        import pathlib
        css = pathlib.Path('static/css/dashboard_view.css').read_text()
        hexes = set(__import__('re').findall(r'#[0-9a-fA-F]{3,8}', css))
        self.assertEqual(hexes, {'#0F7657'})          # the app's own green, as the fallback of --color-secondary

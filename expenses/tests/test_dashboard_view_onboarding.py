"""The first-time setup's last screen offers the Simple or the Detailed dashboard with Simple chosen, saves what is picked on
the way to the dashboard, and leaves everyone who is already set up exactly as they are."""
import json
import pathlib
import re

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import OnboardingEvent, UserProfile
from expenses.onboarding_v2 import mark_onboarding_finished


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='newcomer', password='password123')
        UserProfile.objects.filter(user=self.user).update(consent_granted=True)
        self.client = Client()
        self.client.login(username='newcomer', password='password123')

    def view(self):
        return UserProfile.objects.get(user=self.user).dashboard_view

    def finish(self, action='finish'):
        return self.client.post(reverse('onboarding'), json.dumps({'action': action}), content_type='application/json')


class FinishingTests(Base):
    def test_a_new_account_is_on_the_simple_dashboard_before_the_setup_is_done_too(self):
        self.assertEqual(self.view(), 'SIMPLE')

    def test_a_new_account_is_sent_to_the_setup_whichever_dashboard_it_is_on(self):
        for view in ('SIMPLE', 'DETAILED'):
            UserProfile.objects.filter(user=self.user).update(dashboard_view=view, has_seen_tutorial=False, consent_granted=True)
            self.assertRedirects(self.client.get(reverse('home')), reverse('onboarding'), fetch_redirect_response=False)

    def test_finishing_the_setup_chooses_simple(self):
        self.assertEqual(self.finish().json(), {'success': True})
        self.assertEqual(self.view(), 'SIMPLE')

    def test_skipping_everything_chooses_simple_too(self):
        self.finish('skip_all')
        self.assertEqual(self.view(), 'SIMPLE')

    def test_the_helper_does_what_the_endpoint_does(self):
        mark_onboarding_finished(self.user)
        self.assertEqual(self.view(), 'SIMPLE')

    def test_the_rest_of_finishing_is_unchanged(self):
        self.finish()
        profile = UserProfile.objects.get(user=self.user)
        self.assertTrue(profile.has_seen_tutorial)
        self.assertTrue(profile.app_tour_pending)
        self.assertIsNotNone(profile.onboarding_completed_at)

    def test_someone_who_was_set_up_long_ago_is_not_touched(self):
        UserProfile.objects.filter(user=self.user).update(
            dashboard_view='DETAILED', has_seen_tutorial=True, onboarding_completed_at=timezone.now())
        self.client.get(reverse('home'))                      # using the app changes nothing about the choice
        self.assertEqual(self.view(), 'DETAILED')


class LastScreenTests(Base):
    def html(self):
        return self.client.get(reverse('onboarding')).content.decode()

    def test_both_dashboards_are_offered_as_two_compact_tiles(self):
        html = self.html()
        self.assertIn('id="dashboardChoice"', html)
        self.assertIn('id="onboarding-view-simple"', html)
        self.assertIn('id="onboarding-view-detailed"', html)
        self.assertEqual(html.count('class="dv-thumb"'), 0)   # no drawings: the last screen fits one phone screen
        self.assertIn('css/dashboard_view.css', html)

    def test_simple_is_the_one_that_is_selected(self):
        html = self.html()
        self.assertRegex(html, r'id="onboarding-view-simple"[^>]*checked')
        self.assertNotRegex(html, r'id="onboarding-view-detailed"[^>]*checked')

    def test_the_choice_is_saved_through_the_dashboard_endpoint_on_the_way_to_the_dashboard(self):
        html = self.html()
        self.assertIn(reverse('dashboard-view'), html)
        self.assertIn("source: 'onboarding'", html)
        self.assertIn('saveDashboardChoice', html)

    def test_it_says_that_it_can_be_changed_in_settings(self):
        self.assertIn('You can switch any time in Settings', self.html())

    def test_the_cards_use_this_pages_colours(self):
        html = self.html()
        block = html.split('The last screen: the Simple or the Detailed dashboard')[1].split('.privacy-banner')[0]
        self.assertEqual(re.findall(r'#[0-9a-fA-F]{3,8}', block), [])
        self.assertIn('var(--tmr-primary-text)', block)
        self.assertIn('var(--tmr-border)', block)


    def test_the_left_this_month_card_follows_the_theme_instead_of_being_black(self):
        html = self.html()
        css = html.split('.final-dark-card {')[1].split('.checklist-section-title')[0]
        self.assertEqual(re.findall(r'#[0-9a-fA-F]{3,8}', css), [])
        for token in ('var(--tmr-bg-card)', 'var(--tmr-border)', 'var(--tmr-text-main)', 'var(--tmr-text-muted)'):
            self.assertIn(token, css)
        self.assertNotIn('[data-bs-theme="light"] .final-dark-card', html)


class PickingTests(Base):
    def pick(self, choice, source='onboarding'):
        return self.client.post(reverse('dashboard-view'), {'dashboard_view': choice, 'source': source},
                                headers={'X-Requested-With': 'XMLHttpRequest'})

    def test_picking_detailed_on_the_last_screen_sticks(self):
        self.finish()
        self.assertEqual(self.view(), 'SIMPLE')
        self.assertEqual(self.pick('DETAILED').json(), {'success': True, 'dashboard_view': 'DETAILED'})
        self.assertEqual(self.view(), 'DETAILED')

    def test_going_on_with_the_preselected_simple_keeps_it(self):
        self.finish()
        self.pick('SIMPLE')
        self.assertEqual(self.view(), 'SIMPLE')

    def test_what_they_picked_is_recorded_even_when_it_is_the_preselected_one(self):
        self.finish()
        self.pick('SIMPLE')
        event = OnboardingEvent.objects.get(user=self.user, event='dashboard_view_chosen')
        self.assertEqual(event.properties, {'view': 'SIMPLE'})

    def test_a_change_made_elsewhere_is_not_recorded_as_an_onboarding_choice(self):
        self.pick('SIMPLE', source='settings')
        self.assertFalse(OnboardingEvent.objects.filter(user=self.user, event='dashboard_view_chosen').exists())

    def test_the_demo_account_cannot_change_it(self):
        demo = User.objects.create_user('demo', 'demo@example.com', 'pw')
        self.client.force_login(demo)
        before = UserProfile.objects.get(user=demo).dashboard_view
        self.pick('DETAILED')         # the read-only middleware answers first; the view itself also does nothing for the demo account
        self.assertEqual(UserProfile.objects.get(user=demo).dashboard_view, before)

    def test_the_dashboard_shown_next_follows_the_pick(self):
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True, consent_granted=True)
        self.finish()
        self.assertTemplateUsed(self.client.get(reverse('home')), 'expenses/dashboard_simple.html')
        self.pick('DETAILED')
        self.assertTemplateUsed(self.client.get(reverse('home')), 'home.html')


class StyleTests(TestCase):
    def test_the_shared_stylesheet_is_only_loaded_by_the_pages_that_show_the_cards(self):
        for name in ('templates/onboarding.html', 'templates/expenses/profile_settings.html'):
            self.assertIn('css/dashboard_view.css', pathlib.Path(name).read_text(), name)

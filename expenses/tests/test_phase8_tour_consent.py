import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from expenses.models import UserProfile

User = get_user_model()


def _user(name, seen):
    """seen=False is someone who has just finished onboarding: the tour is pending (has_seen_tutorial also means
    "this account was set up", so it stays True)."""
    from expenses.tests.family_base import make_user
    user = make_user(name)
    user.profile.has_seen_tutorial = True
    user.profile.app_tour_pending = not seen
    user.profile.save()
    return user


class TourIsOptInTests(TestCase):
    def test_a_new_account_is_offered_the_tour_but_it_does_not_start(self):
        self.client.force_login(_user('tour-new', seen=False))
        for view in ('simple', 'detailed'):
            response = self.client.get(reverse('home') + f'?view={view}')
            self.assertContains(response, 'id="tour-offer"')
            self.assertNotContains(response, 'js/tutorial.js')      # nothing opens by itself
            self.assertNotContains(response, 'startTour(')

    def test_someone_who_has_seen_it_is_not_offered_it(self):
        self.client.force_login(_user('tour-seen', seen=True))
        self.assertNotContains(self.client.get(reverse('home')), 'id="tour-offer"')

    def test_asking_for_the_tour_starts_it_and_hides_the_offer(self):
        self.client.force_login(_user('tour-ask', seen=False))
        response = self.client.get(reverse('home') + '?tour=true')
        self.assertContains(response, 'js/tutorial.js')
        self.assertNotContains(response, 'id="tour-offer"')

    def test_closing_the_offer_marks_it_seen_for_good(self):
        user = _user('tour-close', seen=False)
        self.client.force_login(user)
        self.assertEqual(self.client.post(reverse('complete-tutorial')).status_code, 200)
        self.assertNotContains(self.client.get(reverse('home')), 'id="tour-offer"')

    def test_the_settings_link_to_the_tour_is_still_there(self):
        self.client.force_login(_user('tour-settings', seen=True))
        self.assertContains(self.client.get(reverse('settings-home')), '?tour=true')


class ConsentStartsOffTests(TestCase):
    def _unconsented(self, name):
        user = User.objects.create_user(name, password='x')
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.consent_granted = False
        profile.has_seen_tutorial = True      # no onboarding redirect
        profile.save()
        return user

    def _switches(self, html):
        return re.findall(r'<input[^>]*name="(?:consent_transactions|consent_device|confirm_age)"[^>]*>', html)

    def test_the_consent_screen_has_nothing_pre_ticked(self):
        self._unconsented('consent-off')
        self.client.login(username='consent-off', password='x')
        tags = self._switches(self.client.get(reverse('dpdp_consent')).content.decode())
        self.assertEqual(len(tags), 3)
        for tag in tags:
            self.assertNotRegex(tag, r'\schecked\b')
            self.assertIn('required', tag)

    def test_the_signup_page_has_nothing_pre_ticked(self):
        tags = self._switches(self.client.get(reverse('account_signup')).content.decode())
        self.assertEqual(len(tags), 3)
        for tag in tags:
            self.assertNotRegex(tag, r'\schecked\b')

    def test_submitting_without_ticking_gives_no_consent(self):
        user = self._unconsented('consent-none')
        self.client.login(username='consent-none', password='x')
        self.client.post(reverse('dpdp_consent'), {'consent_email': 'on'})
        self.assertFalse(UserProfile.objects.get(user=user).consent_granted)

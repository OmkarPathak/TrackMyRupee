"""The card that suggests installing the app: phones only, after a few filled days, and not once it is installed."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses import onboarding_v2, prompts
from expenses.models import Expense, NothingSpentDay, UserProfile

IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1'
DESKTOP = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15'


class InstallPromptTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('installer', 'installer@example.com', 'x-pass-123')
        self.today = timezone.localdate()
        UserProfile.objects.get_or_create(user=self.user)

    def fill(self, days):
        for n in range(days):
            Expense.objects.create(user=self.user, category='Food', amount=Decimal('10'), date=self.today - timedelta(days=n),
                                   description='tea')

    def test_it_waits_for_three_filled_days_and_a_day_with_nothing_spent_counts(self):
        self.fill(2)
        self.assertFalse(prompts.filled_enough(self.user))
        NothingSpentDay.objects.create(user=self.user, date=self.today - timedelta(days=5))
        self.assertTrue(prompts.filled_enough(self.user))

    def test_not_now_backs_off_and_installing_ends_it(self):
        state = prompts.apply({}, 'install', 'dismiss')
        self.assertFalse(prompts.install_due(state))
        self.assertTrue(prompts.install_due(state, timezone.now() + timedelta(days=4)))
        state = prompts.apply(state, 'install', 'accept')
        self.assertFalse(prompts.install_due(state, timezone.now() + timedelta(days=400)))

    def test_the_card_is_for_phones(self):
        self.fill(3)
        UserProfile.objects.filter(user=self.user).update(
            dashboard_view=UserProfile.SIMPLE_DASHBOARD, consent_granted=True, has_seen_tutorial=True, app_tour_pending=False,
            prompt_state={'cookie': {'choice': 'declined'}, 'reminder': {'accepted': True}})
        self.client.force_login(User.objects.get(pk=self.user.pk))
        self.assertNotContains(self.client.get(reverse('home'), HTTP_USER_AGENT=DESKTOP), 'data-install-card hidden')
        self.assertContains(self.client.get(reverse('home'), HTTP_USER_AGENT=IPHONE), 'data-install-card hidden')
        self.client.post(reverse('prompt-state'), json.dumps({'key': 'install', 'action': 'accept'}), content_type='application/json')
        self.assertNotContains(self.client.get(reverse('home'), HTTP_USER_AGENT=IPHONE), 'data-install-card hidden')

    def test_after_not_now_the_iphone_reminder_does_not_repeat_the_advice(self):
        self.fill(1)
        UserProfile.objects.filter(user=self.user).update(
            consent_granted=True, has_seen_tutorial=True, app_tour_pending=False,
            prompt_state={'cookie': {'choice': 'declined'}, 'install': {'n': 1, 'until': '2999-01-01T00:00:00+00:00'}})
        self.client.force_login(User.objects.get(pk=self.user.pk))
        card = 'data-reminder-optin data-variant="card"'
        self.assertNotContains(self.client.get(reverse('home'), HTTP_USER_AGENT=IPHONE), card)
        self.assertContains(self.client.get(reverse('home'), HTTP_USER_AGENT=DESKTOP), card)

    def test_no_reminder_card_once_the_daily_reminder_is_off(self):
        self.fill(1)
        UserProfile.objects.filter(user=self.user).update(
            consent_granted=True, has_seen_tutorial=True, app_tour_pending=False, daily_reminder=False,
            prompt_state={'cookie': {'choice': 'declined'}})
        self.client.force_login(User.objects.get(pk=self.user.pk))
        self.assertNotContains(self.client.get(reverse('home'), HTTP_USER_AGENT=DESKTOP), 'data-reminder-optin data-variant="card"')


class SetupAndTourCardTests(TestCase):
    """"Finish setting up", "You've set up the basics" and the tour offer are cards of the same stack, on both dashboards."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('stack-setup', password='pw')
        UserProfile.objects.get_or_create(user=self.user)
        UserProfile.objects.filter(user=self.user).update(
            consent_granted=True, has_seen_tutorial=False, app_tour_pending=True, onboarding_completed_at=timezone.now(),
            prompt_state={'cookie': {'choice': 'declined'}})
        Expense.objects.create(user=self.user, category='Food', amount=Decimal('10'), date=timezone.localdate(),
                               description='tea')                              # no data at all would mean onboarding
        self.client.force_login(User.objects.get(pk=self.user.pk))

    def page(self, view):
        return self.client.get(reverse('home') + f'?view={view}')

    def test_setup_and_tour_are_in_the_stack(self):
        for view in ('simple', 'detailed'):
            response = self.page(view)
            for part in ('data-nudge-stack', 'data-nudge="setup"', 'data-nudge="tour"', 'data-setup-dismiss'):
                self.assertContains(response, part)
            setup = response.context['setup']
            self.assertEqual(setup['total'], len(onboarding_v2.get_checklist_items(User.objects.get(pk=self.user.pk))[0]))
            self.assertTrue(setup['title'])
            self.assertContains(response, f"{setup['done']} of {setup['total']} done")

    def test_a_dismissed_setup_leaves_the_stack(self):
        self.client.post(reverse('onboarding'), data='{"step": "dismiss_checklist"}', content_type='application/json')
        for view in ('simple', 'detailed'):
            self.assertNotContains(self.page(view), 'data-nudge="setup"')

    def test_a_finished_setup_says_so_once_on_the_detailed_dashboard(self):
        finished = [{'id': str(n), 'title': 'x', 'flow_url': '', 'done': True} for n in range(7)]
        with patch('expenses.onboarding_v2.get_checklist_items', return_value=(finished, 7, 7)):
            self.assertContains(self.page('detailed'), 'data-nudge="setup-done"')
            UserProfile.objects.filter(user=self.user).update(dismissed_onboarding_checklist=True)
            cache.clear()
            self.assertNotContains(self.page('detailed'), 'data-nudge="setup-done"')

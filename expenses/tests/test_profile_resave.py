"""Saving the user account leaves the profile alone: a copy held by one request must not undo another's changes."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import UserProfile


class ProfileResaveTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('held', password='pw')
        UserProfile.objects.get_or_create(user=self.user)

    def test_saving_the_user_does_not_write_back_an_older_profile(self):
        held = User.objects.get(pk=self.user.pk)
        held.profile                                                  # a request reads the profile ...
        UserProfile.objects.filter(user=self.user).update(            # ... and another one changes it
            prompt_state={'cookie': {'choice': 'declined'}}, reminder_amounts=False, currency='$')
        held.last_login = timezone.now()
        held.save(update_fields=['last_login'])
        profile = UserProfile.objects.get(user=self.user)
        self.assertEqual((profile.prompt_state, profile.reminder_amounts, profile.currency),
                         ({'cookie': {'choice': 'declined'}}, False, '$'))

    def test_the_last_seen_ping_keeps_the_saved_choices(self):
        self.client.force_login(User.objects.get(pk=self.user.pk))
        UserProfile.objects.filter(user=self.user).update(consent_granted=True, currency='$')
        self.assertEqual(self.client.post(reverse('update-pwa-login')).status_code, 200)
        self.assertEqual(UserProfile.objects.get(user=self.user).currency, '$')

    def test_an_account_without_a_profile_still_gets_one(self):
        UserProfile.objects.filter(user=self.user).delete()
        User.objects.get(pk=self.user.pk).save()
        self.assertTrue(UserProfile.objects.filter(user=self.user).exists())

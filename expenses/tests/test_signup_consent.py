"""Consent given on the sign-up form is asked for once, not again on the consent page."""
import sys
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from expenses.models import ConsentEvent


class SignUpConsentTests(TestCase):
    def test_consent_given_at_sign_up_is_still_there_once_signed_in(self):
        cache.clear()
        address = 'once@' + 'example.test'
        fields = {'email': address, 'password1': 'Sup3r-secret-pw!', 'password2': 'Sup3r-secret-pw!', 'confirm_age': 'on',
                  'consent_email': 'on', 'consent_transactions': 'on', 'consent_device': 'on'}
        # Under `manage.py test` a new profile is given consent automatically (signals.py), which hid this: sign up as the
        # running site does
        with patch.object(sys, 'argv', ['manage.py', 'runserver']):
            response = self.client.post(reverse('account_signup'), fields)
        self.assertEqual(response.status_code, 302)
        profile = User.objects.get(email=address).profile
        self.assertTrue(profile.consent_granted)
        self.assertIsNotNone(profile.consent_timestamp)
        self.assertEqual(ConsentEvent.objects.filter(user=profile.user, action='GRANTED').count(), 1)
        landed = self.client.get(response['Location'], follow=True)
        self.assertNotIn(reverse('dpdp_consent'), [url for url, _status in landed.redirect_chain])

"""The profile arrives with the person (no second query on every page), and people signed in before this change stay so."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from expenses.auth_backends import ProfileAllauthBackend, ProfileModelBackend

User = get_user_model()


class ProfileWithUserTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('ab', password='x')

    def test_reading_the_profile_after_loading_the_person_costs_no_query(self):
        for backend in (ProfileModelBackend(), ProfileAllauthBackend()):
            user = backend.get_user(self.user.pk)
            with self.assertNumQueries(0):
                self.assertEqual(user.profile.user_id, self.user.pk)

    def test_an_unknown_or_inactive_person_is_not_loaded(self):
        backend = ProfileModelBackend()
        self.assertIsNone(backend.get_user(999999))
        self.user.is_active = False
        self.user.save()
        self.assertIsNone(backend.get_user(self.user.pk))

    def test_a_person_without_a_profile_behaves_as_before(self):
        self.user.profile.delete()
        user = ProfileModelBackend().get_user(self.user.pk)
        self.assertFalse(hasattr(user, 'profile'))

    def test_a_session_signed_in_through_a_stock_backend_still_works(self):
        for path in ('django.contrib.auth.backends.ModelBackend', 'allauth.account.auth_backends.AuthenticationBackend'):
            self.client.force_login(self.user, backend=path)
            self.assertEqual(self.client.get(reverse('profile-settings')).status_code, 200)

    def test_signing_in_uses_the_new_backend(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.session['_auth_user_backend'], 'expenses.auth_backends.ProfileModelBackend')

"""Login backends that load the person's profile together with the person.

Every page reads the profile (language, currency, plan, time zone), and it used to cost a second query on each request.
These are the stock backends with ``get_user`` fetching both in one query. The stock backends stay in AUTHENTICATION_BACKENDS
after these: a session remembers the path of the backend that signed it in, so the people already signed in through a stock
one stay signed in (they pick up the saving at their next sign-in)."""
from allauth.account.auth_backends import AuthenticationBackend as AllauthBackend
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class WithProfile:
    def get_user(self, user_id):
        user_model = get_user_model()
        try:
            user = user_model._default_manager.select_related('profile').get(pk=user_id)
        except (user_model.DoesNotExist, ValueError, TypeError, OverflowError):
            return None
        return user if self.user_can_authenticate(user) else None


class ProfileModelBackend(WithProfile, ModelBackend):
    pass


class ProfileAllauthBackend(WithProfile, AllauthBackend):
    pass

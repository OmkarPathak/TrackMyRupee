"""The assistants a person has connected, and disconnecting them."""
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from oauth2_provider.models import (get_access_token_model, get_application_model, get_grant_model,
                                    get_refresh_token_model)

from .scopes import ADD, labels


def connections(user):
    """One entry per connected app that can still read: it holds a live access token or an unused refresh token."""
    access = get_access_token_model().objects.filter(user=user)
    refresh = get_refresh_token_model().objects.filter(user=user)
    live = Q(pk__in=refresh.filter(revoked__isnull=True).values('application_id')) | \
        Q(pk__in=access.filter(expires__gt=timezone.now()).values('application_id'))
    found = []
    for app in get_application_model().objects.filter(live).order_by('name', 'pk'):
        tokens = access.filter(application=app).order_by('created')
        first = tokens.first() or refresh.filter(application=app).order_by('created').first()
        latest = tokens.last()
        found.append({
            'app': app,
            'connected': first.created if first else None,
            'shares': labels(latest.scope.split()) if latest else [],
            'can_add': bool(latest) and ADD in latest.scope.split(),
        })
    return found


@transaction.atomic
def _delete(**who):
    get_grant_model().objects.filter(**who).delete()
    get_refresh_token_model().objects.filter(**who).delete()
    get_access_token_model().objects.filter(**who).delete()


def disconnect(user, application):
    _delete(user=user, application=application)


def disconnect_all(user):
    _delete(user=user)

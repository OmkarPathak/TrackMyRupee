"""Who may connect an AI assistant, and the addresses the connection uses."""
from django.conf import settings


def enabled():
    return bool(getattr(settings, 'MCP_ENABLED', False))


def base_url():
    return settings.SITE_URL.rstrip('/')


def resource_url():
    """The one address people paste into their assistant; tokens are issued for it and nothing else."""
    return base_url() + '/mcp'


def on_allowlist(user):
    allowed = getattr(settings, 'MCP_ALLOWED_USER_IDS', ())
    return not allowed or user.pk in allowed


def available_to(user):
    """The feature exists for this person (they may still need PRO to use it)."""
    return enabled() and user.is_authenticated and on_allowlist(user)


def may_connect(user):
    """On a plan with AI connections (the trial included), not the shared demo account."""
    if not available_to(user) or not user.is_active or user.username == 'demo':
        return False
    profile = getattr(user, 'profile', None)
    return bool(profile and profile.plan_has('ai_connection'))


def writes_enabled():
    return enabled() and bool(getattr(settings, 'MCP_WRITES_ENABLED', False))


def may_write(user):
    """May this person's assistant add entries? Asked on every request, so turning the switch off stops it at once."""
    allowed = getattr(settings, 'MCP_WRITE_USER_IDS', ())
    return writes_enabled() and may_connect(user) and (not allowed or user.pk in allowed)

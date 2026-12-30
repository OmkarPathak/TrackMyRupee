from django import template
from django.contrib.auth.models import User
from django.core.cache import cache

register = template.Library()


@register.simple_tag
def people_count():
    """How many people have an account, the one figure every public page shows (counted once an hour)."""
    count = cache.get('landing_total_users_count')
    if count is None:
        count = User.objects.count()
        cache.set('landing_total_users_count', count, timeout=3600)
    return count

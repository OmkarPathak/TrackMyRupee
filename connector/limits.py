"""A small fixed-window counter in the cache."""
from django.core.cache import cache


def over_limit(name, key, limit, seconds=60):
    cache_key = f'connector:limit:{name}:{key}'
    cache.add(cache_key, 0, seconds)
    try:
        return cache.incr(cache_key) > limit
    except ValueError:          # expired between the two calls: the next request starts a new window
        return False

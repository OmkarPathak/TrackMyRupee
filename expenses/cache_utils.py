import functools
import hashlib
import logging
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from django.conf import settings
from django.core.cache import cache
from django.views.decorators.cache import cache_page

logger = logging.getLogger(__name__)

# Per-thread/per-task flag. The old implementation disconnected the signal receivers globally,
# which silently disabled invalidation for every other request running in the same process.
_dashboard_invalidation_suppressed = ContextVar('dashboard_invalidation_suppressed', default=False)


def dashboard_invalidation_suppressed():
    return _dashboard_invalidation_suppressed.get()


@contextmanager
def suppress_dashboard_cache_invalidation(user_id=None, invalidate_on_exit=True):
    """
    Context manager to temporarily suppress dashboard cache invalidation signals
    during bulk operations (such as TMR Flows commit or recurring transaction processing).
    If invalidate_on_exit is True and user_id is provided, invalidate_dashboard_cache is called
    once upon exiting the block.
    """
    from .signals import invalidate_dashboard_cache

    token = _dashboard_invalidation_suppressed.set(True)
    try:
        yield
    finally:
        _dashboard_invalidation_suppressed.reset(token)
        if invalidate_on_exit and user_id is not None:
            invalidate_dashboard_cache(user_id=user_id, force=True)


def anonymous_cache_page(timeout):
    """
    Decorator that applies cache_page only for anonymous (unauthenticated) visitors.
    Authenticated requests bypass the cache completely to avoid serving stale or
    cross-user account data.
    """
    def decorator(view_func):
        cached_view = cache_page(timeout)(view_func)

        @functools.wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            if not getattr(request, 'user', None) or not request.user.is_authenticated:
                return cached_view(request, *args, **kwargs)
            return view_func(request, *args, **kwargs)

        return _wrapped_view

    return decorator


def page_cache_enabled():
    """Pieces of pages are cached in production only: the tests see every figure freshly worked out (a test opts in with
    ``override_settings(PAGE_CACHE_IN_TESTS=True)`` to check the caching itself)."""
    if getattr(settings, 'PAGE_CACHE_IN_TESTS', False):
        return True
    return not (getattr(settings, 'TESTING', False) or 'test' in sys.argv)


def user_cached(user_id, name, parts, ttl, build):
    """``build()``'s result, kept for ``ttl`` seconds for this person and these ``parts`` (what the answer depends on,
    such as the filters in the address).

    Every save that changes what a person's pages show bumps a version of theirs (see dashboard_warm), and the version is
    part of the key, so a save retires everything kept here at once, with nothing to delete. A result built while a save
    happened is not kept."""
    if not page_cache_enabled() or not user_id:
        return build()
    from .dashboard_warm import dashboard_version

    version = dashboard_version(user_id)
    digest = hashlib.md5(repr(parts).encode()).hexdigest()[:16]
    key = f'pc_{name}_{user_id}_{version}_{digest}'
    try:
        hit = cache.get(key)
    except Exception:
        hit = None
    if hit is not None:
        return hit
    value = build()
    try:
        if dashboard_version(user_id) == version:
            cache.set(key, value, ttl)
    except Exception:
        logger.warning("Could not keep %s for user %s", name, user_id, exc_info=True)
    return value

"""Where the cache lives: the tests, Redis (when REDIS_URL is set) or the process's own memory.

Redis keeps what the pages keep (dashboards, totals, charts) across a deploy or a worker restart, which the process's memory
cannot. It is an extra, never a dependency: with no REDIS_URL the site runs on the memory cache as before, and if Redis
stops answering the cache calls give up quickly and the pages are worked out from the database (slower, never an error).
"""


def build_cache_settings(redis_url, testing):
    """{'CACHES': ..., 'SESSION_ENGINE': ... (Redis only), 'SESSION_CACHE_ALIAS': ...}."""
    if testing:
        return {'CACHES': {'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'test-cache',
        }}}
    if redis_url:
        return {
            'CACHES': {'default': {
                'BACKEND': 'django_redis.cache.RedisCache',
                'LOCATION': redis_url,
                'KEY_PREFIX': 'tmr',
                'OPTIONS': {
                    'CLIENT_CLASS': 'django_redis.client.DefaultClient',
                    # Redis is on the same machine: an answer that takes longer than this is not coming
                    'SOCKET_CONNECT_TIMEOUT': 0.3,
                    'SOCKET_TIMEOUT': 0.3,
                    # a cache that cannot be reached is a cache that is empty, not a page that fails
                    'IGNORE_EXCEPTIONS': True,
                    # a dashboard is ~30 KB of pickle and shrinks several times over: more people fit in the memory cap
                    'COMPRESSOR': 'django_redis.compressors.zlib.ZlibCompressor',
                    'CONNECTION_POOL_KWARGS': {'max_connections': 20},
                },
            }},
            # Sessions are kept in the database and read through the cache: one query fewer per page, and nobody is
            # signed out when Redis restarts or drops an entry.
            'SESSION_ENGINE': 'django.contrib.sessions.backends.cached_db',
            'SESSION_CACHE_ALIAS': 'default',
        }
    return {'CACHES': {'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'OPTIONS': {'MAX_ENTRIES': 500},     # ~10-20 MB; safe for a small server
    }}}

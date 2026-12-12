"""Where the cache lives (finance_tracker/cache_config.py)."""
from django.test import SimpleTestCase

from finance_tracker.cache_config import build_cache_settings

URL = 'redis://redis:6379/1'


class CacheConfigTests(SimpleTestCase):
    def test_tests_use_the_memory_cache_even_when_a_redis_address_is_set(self):
        conf = build_cache_settings(URL, testing=True)
        self.assertEqual(conf['CACHES']['default']['BACKEND'], 'django.core.cache.backends.locmem.LocMemCache')
        self.assertNotIn('SESSION_ENGINE', conf)

    def test_without_an_address_the_process_keeps_its_own_cache_as_before(self):
        conf = build_cache_settings(None, testing=False)
        self.assertEqual(conf['CACHES']['default']['BACKEND'], 'django.core.cache.backends.locmem.LocMemCache')
        self.assertEqual(conf['CACHES']['default']['OPTIONS']['MAX_ENTRIES'], 500)
        self.assertNotIn('SESSION_ENGINE', conf)
        build_cache_settings('', testing=False)            # an empty value is "not set"

    def test_with_an_address_redis_is_used_and_cannot_take_a_page_down(self):
        default = build_cache_settings(URL, testing=False)['CACHES']['default']
        self.assertEqual(default['BACKEND'], 'django_redis.cache.RedisCache')
        self.assertEqual(default['LOCATION'], URL)
        options = default['OPTIONS']
        self.assertTrue(options['IGNORE_EXCEPTIONS'])
        self.assertLessEqual(options['SOCKET_CONNECT_TIMEOUT'], 0.5)
        self.assertLessEqual(options['SOCKET_TIMEOUT'], 0.5)

    def test_with_an_address_sessions_stay_in_the_database_and_are_read_through_the_cache(self):
        conf = build_cache_settings(URL, testing=False)
        self.assertEqual(conf['SESSION_ENGINE'], 'django.contrib.sessions.backends.cached_db')

    def test_a_redis_that_is_not_there_is_an_empty_cache_not_an_error(self):
        """Nothing listens on this port: every call must come back at once with "nothing there"."""
        import time
        from django.core.cache import caches
        from django.test import override_settings
        conf = build_cache_settings('redis://127.0.0.1:1/1', testing=False)['CACHES']
        with override_settings(CACHES=conf):
            cache = caches['default']
            started = time.monotonic()
            self.assertIsNone(cache.get('missing'))
            cache.set('key', {'a': 1}, 60)
            self.assertIsNone(cache.get('key'))
            cache.delete_many(['key', 'other'])
            self.assertFalse(cache.add('flag', 1, 60))
            self.assertLess(time.monotonic() - started, 2)

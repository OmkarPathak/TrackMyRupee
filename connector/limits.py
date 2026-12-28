"""How much a connection may ask: a count per minute, and how many requests run at once."""
import threading
from collections import Counter
from contextlib import contextmanager

from django.core.cache import cache


def over_limit(name, key, limit, seconds=60):
    cache_key = f'connector:limit:{name}:{key}'
    cache.add(cache_key, 0, seconds)
    try:
        return cache.incr(cache_key) > limit
    except ValueError:          # expired between the two calls: the next request starts a new window
        return False


class Busy(Exception):
    pass


# The connector shares one worker and its threads with the website, so only a few requests may run at once.
# Counted per process: the site runs a single gunicorn worker.
MAX_AT_ONCE = 4
MAX_AT_ONCE_PER_USER = 2
_lock = threading.Lock()
_running = Counter()


@contextmanager
def slot(user_id):
    with _lock:
        if sum(_running.values()) >= MAX_AT_ONCE or _running[user_id] >= MAX_AT_ONCE_PER_USER:
            raise Busy
        _running[user_id] += 1
    try:
        yield
    finally:
        with _lock:
            _running[user_id] -= 1
            if not _running[user_id]:
                del _running[user_id]

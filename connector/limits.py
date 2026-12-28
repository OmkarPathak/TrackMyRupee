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


# The connector shares one worker and its threads with the website, so only a few requests may run at once. Assistants
# often send several calls together, so one that finds no free place waits a moment for its turn. A waiting call holds
# a thread too, so running and waiting calls are capped as well, which leaves the website the rest of the 8 threads.
# Counted per process: the site runs a single gunicorn worker.
MAX_AT_ONCE = 2                       # the server has one CPU: the others are left for the website
MAX_AT_ONCE_PER_USER = 2
MAX_HELD = 6
WAIT_SECONDS = 5
_turn = threading.Condition()
_running = Counter()
_held = 0


@contextmanager
def slot(user_id):
    global _held

    def free():
        return sum(_running.values()) < MAX_AT_ONCE and _running[user_id] < MAX_AT_ONCE_PER_USER

    with _turn:
        if _held >= MAX_HELD:
            raise Busy
        _held += 1
        if not _turn.wait_for(free, timeout=WAIT_SECONDS):
            _held -= 1
            raise Busy
        _running[user_id] += 1
    try:
        yield
    finally:
        with _turn:
            _held -= 1
            _running[user_id] -= 1
            if not _running[user_id]:
                del _running[user_id]
            _turn.notify_all()

"""Run the tests as if it were another day.

    TMR_TEST_TODAY=2026-12-01 python manage.py test

Tests that work out "this month", "last month", a salary cycle or a due date from the real clock behave differently on the
1st, the 31st, in January or on 29 February, and the real calendar only shows that on the day. Setting TMR_TEST_TODAY runs
the whole suite at 12 noon Indian time on that date (the clock still ticks), in every test process, so those days can be
tried at any time, and CI tries the awkward ones on every pull request. Only for tests: it does nothing outside them.
"""
import os
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def start_if_asked():
    raw = os.environ.get('TMR_TEST_TODAY', '').strip()
    if not raw:
        return None
    from freezegun import freeze_time          # a test-only package (requirements-e2e.txt and the CI test jobs install it)
    day = datetime.strptime(raw, '%Y-%m-%d')
    noon = datetime(day.year, day.month, day.day, 12, 0, tzinfo=IST)
    freezer = freeze_time(noon, tick=True, ignore=['asyncio', 'playwright'])
    freezer.start()
    return freezer


def browser_time(raw=None):
    """The same moment as a timezone-aware datetime, for the browser's own clock (e2e); None when the date is not pinned."""
    raw = (raw or os.environ.get('TMR_TEST_TODAY', '')).strip()
    if not raw:
        return None
    day = datetime.strptime(raw, '%Y-%m-%d')
    return datetime(day.year, day.month, day.day, 12, 0, tzinfo=IST)

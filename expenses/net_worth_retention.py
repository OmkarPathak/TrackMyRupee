"""How long daily net worth snapshots are kept.

One snapshot is written per active user per day and nothing used to remove them. What reads them needs only two things:
a snapshot from about the start of the current cycle (Insights, within a few days) and the last snapshot of each past
month (the family summary). So the daily rows of the last `keep_days` days are kept, and of older months only the
last snapshot of each month, per user. Everything else is removed.
"""
from collections import defaultdict
from datetime import timedelta

from django.conf import settings

from .models import NetWorthSnapshot

DEFAULT_KEEP_DAYS = 90
_CHUNK = 1000


def keep_days():
    return int(getattr(settings, 'NET_WORTH_SNAPSHOT_KEEP_DAILY_DAYS', DEFAULT_KEEP_DAYS))


def prunable_ids(today, days=None):
    """Ids of snapshots older than `days` days that are not the last one of their month for that user."""
    days = keep_days() if days is None else days
    cutoff = today - timedelta(days=days)
    last_of_month = {}                                   # (user, year, month) -> (date, id)
    older = []
    rows = (NetWorthSnapshot.objects.filter(as_of_date__lt=cutoff)
            .order_by('user_id', 'as_of_date').values_list('id', 'user_id', 'as_of_date').iterator(chunk_size=5000))
    for snap_id, user_id, day in rows:
        older.append(snap_id)
        last_of_month[(user_id, day.year, day.month)] = (day, snap_id)      # ascending dates: the last one wins
    keep = {snap_id for _day, snap_id in last_of_month.values()}
    return [snap_id for snap_id in older if snap_id not in keep]


def prune(today, days=None, dry_run=False):
    """Remove them (or only count them). Returns how many."""
    ids = prunable_ids(today, days)
    if not dry_run:
        for start in range(0, len(ids), _CHUNK):
            NetWorthSnapshot.objects.filter(pk__in=ids[start:start + _CHUNK]).delete()
    return len(ids)


def summary(today, days=None):
    """(total rows, how many would go) for a dry-run report."""
    return NetWorthSnapshot.objects.count(), len(prunable_ids(today, days))

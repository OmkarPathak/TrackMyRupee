from datetime import timedelta

from django.core.cache import cache
from django.db.models import Exists, OuterRef
from django.utils import timezone

from . import added
from .models import AddedEntry, ToolCall

KEEP_DAYS = 90


def record(user, app, tool, rows=0, outcome=ToolCall.OK):
    ToolCall.objects.create(user=user, app=app[:100], tool=tool[:64], rows=rows, outcome=outcome)
    purge()


def purge():
    """Once a day, by whichever comes first: an assistant's call or the daily alerts."""
    if cache.add('connector:audit-purged', True, 60 * 60 * 24):
        before = timezone.now() - timedelta(days=KEEP_DAYS)
        ToolCall.objects.filter(created_at__lt=before).delete()
        AddedEntry.objects.filter(undone_at__lt=before).delete()
        forget_deleted(before)


def forget_deleted(before):
    """The note of an entry that was since deleted in the app: Settings stops showing it after 90 days, and nothing keeps it longer.
    (One that still stands keeps its mark in the lists.)"""
    for kind, model in added.models().items():
        there = model.objects.filter(uuid=OuterRef('entry'), is_deleted=False)
        AddedEntry.objects.filter(kind=kind, created_at__lt=before).filter(~Exists(there)).delete()

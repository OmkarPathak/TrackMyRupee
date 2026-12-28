from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone

from .models import ToolCall

KEEP_DAYS = 90


def record(user, app, tool, rows=0, outcome=ToolCall.OK):
    ToolCall.objects.create(user=user, app=app[:100], tool=tool[:64], rows=rows, outcome=outcome)
    # Once a day, by whichever call comes first: no scheduled job to set up
    if cache.add('connector:audit-purged', True, 60 * 60 * 24):
        ToolCall.objects.filter(created_at__lt=timezone.now() - timedelta(days=KEEP_DAYS)).delete()

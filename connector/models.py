from django.conf import settings
from django.db import models


class ToolCall(models.Model):
    """What a connected assistant asked for, kept for 90 days. Never the question's text or the data returned."""
    OK, ERROR, LIMITED = 'ok', 'error', 'limited'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='connector_calls')
    app = models.CharField(max_length=100, blank=True)
    tool = models.CharField(max_length=64)
    rows = models.PositiveIntegerField(default=0)
    outcome = models.CharField(max_length=8, default=OK)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.tool} ({self.outcome}) {self.created_at:%Y-%m-%d %H:%M}'

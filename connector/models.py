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


class AddedEntry(models.Model):
    """An expense, income or transfer an assistant added: who added it, and what it was, so it can be shown and undone."""
    EXPENSE, INCOME, TRANSFER = 'EXPENSE', 'INCOME', 'TRANSFER'
    KINDS = [(EXPENSE, 'Expense'), (INCOME, 'Income'), (TRANSFER, 'Transfer')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_entries')
    app = models.CharField(max_length=100, blank=True)
    kind = models.CharField(max_length=8, choices=KINDS)
    entry = models.UUIDField(unique=True)               # its uuid (the entry itself can be deleted from any page)
    details = models.JSONField(default=dict)            # as it was added: added.facts()
    created_at = models.DateTimeField(auto_now_add=True)
    undone_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        verbose_name_plural = 'added entries'
        indexes = [models.Index(fields=['user', 'created_at'], name='connector_added_user_at')]

    def __str__(self):
        return f'{self.kind} by {self.app} {self.created_at:%Y-%m-%d %H:%M}'

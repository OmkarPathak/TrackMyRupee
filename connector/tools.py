"""What an assistant can ask for. Every tool only reads, and only the signed-in person's own records.

A tool is a function of the person (never a user id from the request) and its arguments, returning the data and
how many rows it holds. ``scope`` is what the person must have ticked for it; None needs no tick.
"""
from dataclasses import dataclass, field
from typing import Callable, Optional

from django.utils import timezone

from expenses.dashboard_simple import cycle_of


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    run: Callable
    scope: Optional[str] = None
    input_schema: dict = field(default_factory=lambda: {'type': 'object', 'properties': {}, 'additionalProperties': False})

    def describe(self):
        return {
            'name': self.name, 'title': self.title, 'description': self.description, 'inputSchema': self.input_schema,
            'annotations': {'title': self.title, 'readOnlyHint': True, 'openWorldHint': False},
        }


def get_context(user, arguments):
    today = timezone.localtime().date()
    start, end = cycle_of(user, today)
    return {
        'today': today.isoformat(),
        'currency': user.profile.currency,
        'budget_month': {'start': start.isoformat(), 'end': end.isoformat()},
    }, 1


TOOLS = [
    Tool('get_context', 'Today, currency and budget month',
         "Today's date, the person's currency and the first and last day of their current budget month (it follows "
         'their salary day). Call this first when a question says "this month".', get_context),
]


def available(scopes):
    return [t for t in TOOLS if t.scope is None or t.scope in scopes]


def find(name):
    return next((t for t in TOOLS if t.name == name), None)

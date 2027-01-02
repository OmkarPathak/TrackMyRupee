"""What assistants added: marking it in the lists, showing it in Settings, undoing it and the day's one notification."""
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db import transaction
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from expenses.account_closing import AccountClosed

from .models import AddedEntry

SHOW_DAYS = 90
ASSISTANT_UNDO = timedelta(hours=24)
NAMED = 3                                       # how many the notification names


class CannotUndo(Exception):
    """The sentence is safe to show."""


def models():
    from expenses.models import Expense, Income, Transfer
    return {AddedEntry.EXPENSE: Expense, AddedEntry.INCOME: Income, AddedEntry.TRANSFER: Transfer}


def facts(kind, entry):
    """The entry in a few plain values: what is compared to see if it was changed since, and shown once it is gone."""
    found = {'date': entry.date.isoformat(), 'amount': f'{Decimal(entry.amount):.2f}', 'description': entry.description or ''}
    if kind == AddedEntry.TRANSFER:
        found.update(currency=entry.from_account.currency, account_id=entry.from_account_id, account=entry.from_account.name,
                     to_account_id=entry.to_account_id, to_account=entry.to_account.name)
    else:
        found.update(currency=entry.currency, account_id=entry.account_id, account=entry.account.name if entry.account else '',
                     category=entry.category if kind == AddedEntry.EXPENSE else entry.source_type)
    return found


def _changed(record, entry):
    """Edited in the app since, or tied to something else there: money paid back on it, or units bought with it."""
    names = ('account', 'to_account')
    now, then = facts(record.kind, entry), record.details
    if any(now[key] != then.get(key) for key in now if key not in names):
        return True
    if record.kind == AddedEntry.EXPENSE:
        return bool(entry.refunded_base)
    if record.kind == AddedEntry.TRANSFER:
        return entry.holding_allocations.exists()
    return bool(entry.refund_for_expense_id or entry.refund_for_capital_event_id)


def _entries(user, records):
    """{uuid: entry} of those that are still there, one query for each kind."""
    found = {}
    for kind, model in models().items():
        wanted = [r.entry for r in records if r.kind == kind]
        if wanted:
            rows = model.objects.filter(user=user, uuid__in=wanted, is_deleted=False)
            if kind != AddedEntry.TRANSFER:
                rows = rows.select_related('account')
            found.update({row.uuid: row for row in rows})
    return found


# ── The mark in the lists ────────────────────────────────────────────────────────────────────────

def _any_key(user_id):
    return f'connector:added-any:{user_id}'


def mark(user, rows):
    """Put ``added_by`` (the assistant's name) on the rows an assistant added: one query for a page, none for most people.

    The rows are the lists' dicts (``type`` and ``pk``, the uuid).
    """
    rows = list(rows)
    if not rows:
        return rows
    key = _any_key(user.pk)
    any_added = cache.get(key)
    if any_added is None:
        any_added = AddedEntry.objects.filter(user=user).exists()
        cache.set(key, any_added, 60 * 60 * 24)
    if any_added:
        wanted = [row['pk'] for row in rows if row.get('type') in models()]
        names = {uid.hex: app or 'AI' for uid, app in
                 AddedEntry.objects.filter(user=user, entry__in=wanted).values_list('entry', 'app')}
        for row in rows:
            row['added_by'] = names.get(str(row['pk']).replace('-', ''))
    return rows


# ── Adding and undoing ───────────────────────────────────────────────────────────────────────────

def remember(user, app, kind, entry):
    """Call inside the transaction that saved the entry, so there is never one without its record."""
    record = AddedEntry.objects.create(user=user, app=app[:100], kind=kind, entry=entry.uuid, details=facts(kind, entry))
    transaction.on_commit(lambda: _after(user))
    return record


def _after(user):
    from expenses.composer import usual_cache_key
    from expenses.dashboard_warm import schedule_dashboard_warm
    cache.set(_any_key(user.pk), True, 60 * 60 * 24)
    cache.delete(usual_cache_key(user.pk))
    schedule_dashboard_warm(user.pk)


@transaction.atomic
def undo(record, by_assistant=False):
    """Take the entry back; the balances follow, as when it is deleted from its list. An assistant may only undo what it
    added in the last day and nobody has touched since."""
    record = AddedEntry.objects.select_for_update().select_related('user__profile').get(pk=record.pk)
    entry = _entries(record.user, [record]).get(record.entry)
    if record.undone_at or entry is None:
        raise CannotUndo(_('This entry is no longer there.'))
    if by_assistant:
        if timezone.now() - record.created_at > ASSISTANT_UNDO:
            raise CannotUndo(_('This was added more than a day ago. It can be undone in TrackMyRupee, under Settings, Connect with your AI.'))
        if _changed(record, entry):
            raise CannotUndo(_('This entry was changed in TrackMyRupee after it was added. It can only be undone there.'))
    record.details = facts(record.kind, entry)          # (what was taken back, with any change made since)
    try:
        entry.delete()
    except AccountClosed as closed:
        raise CannotUndo(str(closed)) from None
    record.undone_at = timezone.now()
    record.save(update_fields=['details', 'undone_at'])
    transaction.on_commit(lambda: _after(record.user))
    tell(record.user, timezone.localtime(record.created_at).date(), news=False)


# ── Showing them ─────────────────────────────────────────────────────────────────────────────────

def recent(user, days=SHOW_DAYS, limit=100):
    """Newest first, as rows for the page. One that was undone or deleted is shown as it was then, or as it was added."""
    from expenses.models import Income
    records = list(AddedEntry.objects.filter(user=user, created_at__gte=timezone.now() - timedelta(days=days))[:limit])
    there = _entries(user, records)
    kinds = dict(Income.SOURCE_TYPE_CHOICES)
    rows = []
    for record in records:
        entry = None if record.undone_at else there.get(record.entry)
        shown = facts(record.kind, entry) if entry else record.details
        category = shown.get('category', '')
        if record.kind == AddedEntry.INCOME:
            category = str(kinds.get(category, category))
        accounts = shown['account']
        if record.kind == AddedEntry.TRANSFER:
            accounts = _('%(from)s to %(to)s') % {'from': shown['account'], 'to': shown['to_account']}
        title = shown['description'] or category or _('Transfer')
        rows.append({
            'record': record, 'kind': record.kind, 'app': record.app, 'added_on': timezone.localtime(record.created_at).date(),
            'title': title, 'category': category, 'sub': ' · '.join(filter(None, [category if category != title else '', accounts])),
            'amount': Decimal(shown['amount']), 'currency': shown['currency'],
            'state': 'undone' if record.undone_at else 'deleted' if entry is None else 'there',
            'changed': bool(entry) and _changed(record, entry),
        })
    return rows


def tell(user, day, news=True):
    """The day's one notification: made with the first entry, kept up to date with the rest, gone if all are undone."""
    from expenses.holdings_service import money
    from expenses.models import Notification
    slug = f'assistant-{day.isoformat()}'
    with translation.override(user.profile.language or 'en'):
        start = timezone.make_aware(datetime.combine(day, time.min))
        rows = [r for r in recent(user, days=(timezone.localdate() - day).days + 2) if r['added_on'] == day and r['state'] == 'there']
        notes = Notification.objects.filter(user=user, slug=slug, created_at__gte=start)
        if not rows:
            notes.delete()
            return
        apps = {r['app'] for r in rows}
        count = {'n': len(rows), 'app': next(iter(apps)) if len(apps) == 1 and '' not in apps else _('Your assistant')}
        title = ngettext('%(app)s added %(n)s entry', '%(app)s added %(n)s entries', len(rows)) % count
        parts = [f"{r['title'][:40]} {money(r['amount'], r['currency'])}" for r in rows[:NAMED]]
        if len(rows) > NAMED:
            more = len(rows) - NAMED
            parts.append(ngettext('%(n)s more', '%(n)s more', more) % {'n': more})
        named = parts[0] if len(parts) == 1 else _('%(list)s and %(last)s') % {'list': ', '.join(parts[:-1]), 'last': parts[-1]}
        said = {
            'title': title[:255], 'message': _('%(named)s. Tap to check or undo.') % {'named': named},
            'link': reverse('connected-apps') + '#added',
            'metadata': {'do': '', 'later': '', 'quiet': [title[:255], _('Tap to check or undo.')], 'covers': []},
        }
        if not notes.update(**said, **({'is_read': False} if news else {})) and news:
            Notification.objects.create(user=user, slug=slug, kind='assistant', notification_type='SYSTEM', **said)

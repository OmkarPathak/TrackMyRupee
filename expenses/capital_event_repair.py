"""One-off repair of what big purchases did to their accounts before the direction rule was fixed.

Two things were wrong, and both left the ledger (and so the balance the app shows) out of line with the account:

1. A "Gift Received" was posted as money leaving its account. It should add to it.
2. A big purchase that is left out of "Cash flow / Net worth" (so it never touched the account's stored balance) was
   still posted to the ledger as money leaving.

This puts the saved ones right: for (1) the account's stored balance gains the amount twice over (once to undo the wrong
deduction, once for the gift) and in the ledger the wrong entry is reversed and the right one (money in, filed on an
income ledger) is posted; for (2) the wrong ledger entry is reversed.

It takes the model classes as arguments so a migration can hand it the historical models. It acts only on entries whose
net effect on the account is still wrong, so running it again changes nothing (a gift the ledger has no record of is the
one exception: it has nothing to tell it apart, so it is fixed by the one-time migration only).
"""
from decimal import Decimal

from django.db.models import F

GIFT_CODE = 'GIFT_RECEIVED'
ZERO = Decimal('0.00')


def _is_reversal(entry) -> bool:
    metadata = entry.metadata or {}
    return ((entry.description or '').startswith('Reversal:') or 'REVERSE' in metadata.get('shadow_action', '')
            or metadata.get('kind') == 'REVERSAL')


def _bump_cached(LedgerAccount, lines):
    deltas = {}
    for line in lines:
        delta = line['amount'] if line['direction'] == 'DEBIT' else -line['amount']
        deltas[line['ledger_account_id']] = deltas.get(line['ledger_account_id'], ZERO) + delta
    for ledger_account_id, total in deltas.items():
        if total:
            LedgerAccount.objects.filter(pk=ledger_account_id).update(cached_balance=F('cached_balance') + total)


def _post(JournalEntry, JournalLine, LedgerAccount, event, label, lines, description, metadata):
    entry, created = JournalEntry.objects.get_or_create(
        idempotency_key=f'CAPITAL_EVENT:{event.pk}:FIX-{label}',
        defaults={'user_id': event.user_id, 'source_type': 'CAPITAL_EVENT', 'source_id': event.pk, 'status': 'POSTED',
                  'description': description, 'metadata': metadata})
    if created:
        JournalLine.objects.bulk_create([JournalLine(journal_entry=entry, **ln) for ln in lines])
        _bump_cached(LedgerAccount, lines)


def _as_dict(line, direction=None, ledger_account_id=None):
    return dict(ledger_account_id=ledger_account_id or line.ledger_account_id, amount=line.amount, currency=line.currency,
                fx_rate_to_base=line.fx_rate_to_base, base_amount=line.base_amount, account_ref_id=line.account_ref_id,
                direction=direction or line.direction)


def _flip(direction):
    return 'CREDIT' if direction == 'DEBIT' else 'DEBIT'


def _what_the_ledger_has(JournalEntry, event):
    """(the lines of the latest forward entry, the net effect on the account across every posted entry)."""
    entries = list(JournalEntry.objects.filter(source_type='CAPITAL_EVENT', source_id=event.pk, status='POSTED')
                   .order_by('-created_at', '-id'))
    forward = next((e for e in entries if not _is_reversal(e)), None)
    net = ZERO
    for entry in entries:
        for ln in entry.lines.all():
            if ln.account_ref_id:
                net += ln.amount if ln.direction == 'DEBIT' else -ln.amount
    return (list(forward.lines.all()) if forward else []), net


def repair(CapitalEvent, Account, JournalEntry, JournalLine, LedgerAccount, convert=None) -> int:
    """Put right every saved big purchase described in the module note. ``convert(amount, from_currency, to_currency)`` is
    used only for a gift the ledger has no record of, in a currency other than its account's. Returns how many were fixed."""
    fixed = 0
    events = (CapitalEvent.objects.filter(is_deleted=False, account__isnull=False)
              .select_related('account').order_by('pk'))
    for event in events:
        account = event.account
        lines, net = _what_the_ledger_has(JournalEntry, event)
        asset_line = next((ln for ln in lines if ln.account_ref_id), None)

        if not event.include_in_net_worth:
            if net == ZERO or not lines:
                continue                     # nothing on the ledger: already right
            _post(JournalEntry, JournalLine, LedgerAccount, event, 'EXCLUDED-REV',
                  [_as_dict(ln, _flip(ln.direction)) for ln in lines], f'Reversal: {event.note or "Big purchase"}',
                  {'shadow_action': 'EXCLUDED_FIX_REVERSE', 'kind': 'REVERSAL'})
            fixed += 1
            continue

        if event.subtype != 'gift_received':
            continue

        moved = None
        if lines:
            if net >= ZERO:
                continue                     # money in already: right
            income_ledger, _created = LedgerAccount.objects.get_or_create(
                code=f'USR:{event.user_id}:INCOME:CAPITAL_EVENT:{GIFT_CODE}',
                defaults={'user_id': event.user_id, 'name': 'Capital Event - gift_received', 'account_type': 'INCOME',
                          'currency': event.currency, 'is_active': True})
            _post(JournalEntry, JournalLine, LedgerAccount, event, 'GIFT-REV',
                  [_as_dict(ln, _flip(ln.direction)) for ln in lines], f'Reversal: {event.note or "Gift Received"}',
                  {'shadow_action': 'GIFT_FIX_REVERSE', 'kind': 'REVERSAL'})
            _post(JournalEntry, JournalLine, LedgerAccount, event, 'GIFT-POST',
                  [_as_dict(ln, 'DEBIT', None) if ln.account_ref_id else _as_dict(ln, 'CREDIT', income_ledger.pk)
                   for ln in lines], event.note or 'Gift Received', {'shadow_action': 'GIFT_FIX_POST'})
            if asset_line.currency == account.currency:
                moved = asset_line.amount

        # The account's own stored balance: the gift was taken off it, and is now put on it
        if moved is None:
            moved = event.amount
            if event.currency != account.currency and convert is not None:
                moved = convert(event.amount, event.currency, account.currency)
        Account.objects.filter(pk=account.pk).update(balance=F('balance') + 2 * moved)
        fixed += 1
    return fixed

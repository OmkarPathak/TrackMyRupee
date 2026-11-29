"""Keeping the ledger in step with what an account holds.

Pages show the ledger's balance for an account (LEDGER_READ_ENABLED), while the account also stores a balance of its
own. They agree when every change goes through a transaction that posts to the ledger. A change that sets the stored
balance directly (the first-time setup does, to the balance the person typed) leaves the ledger without it, and the
account then shows the wrong balance. `align_ledger_to_balance` posts one adjustment that closes the gap, the same kind of
entry a manual balance edit posts, so the ledger and the stored balance say the same again. Where the ledger is the one
that is right, `set_stored_balance_to_ledger` does the opposite: the stored balance is brought to the ledger's.
"""
from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.utils import timezone

from .ledger_read_service import LedgerReadService

CENT = Decimal('0.01')


def ledger_balance(account) -> Decimal:
    """What the ledger says the account holds (the figure the pages show)."""
    return Decimal(LedgerReadService.get_account_ledger_delta(account)).quantize(CENT)


def drift(account) -> Decimal:
    """Stored balance minus ledger balance: positive when the account holds more than the ledger knows."""
    return (Decimal(account.balance) - ledger_balance(account)).quantize(CENT)


def align_ledger_to_balance(account, *, kind: str, note: str = '', actor_user_id=None) -> Decimal:
    """Post one adjustment so the ledger holds what the account's stored balance says. Returns the amount posted (0 when
    there was nothing to do, or when the ledger is not being written).

    The entry is keyed by the two balances it bridges, so asking again for the same gap posts nothing a second time."""
    from .ledger_service import LedgerPostingService
    from .models import _run_ledger_shadow

    if not getattr(settings, 'LEDGER_WRITE_ENABLED', False):
        return Decimal('0.00')
    ledger_before = ledger_balance(account)
    stored = Decimal(account.balance).quantize(CENT)
    delta = (stored - ledger_before).quantize(CENT)
    if delta == 0:
        return Decimal('0.00')

    version_token = f'{kind}-{stored}-{ledger_before}'
    metadata = {'kind': kind, 'stored_balance': str(stored), 'ledger_balance_before': str(ledger_before), 'note': note}
    if actor_user_id:
        metadata['actor_user_id'] = actor_user_id

    def post():
        LedgerPostingService.post_account_balance_adjustment(account=account, delta=delta, version_token=version_token, metadata=metadata)

    _run_ledger_shadow(post, source_type='ADJUSTMENT', source_id=account.id, action=kind,
                       payload={'handler': 'ledger_alignment', 'version_token': version_token, 'delta': str(delta)})
    return delta


def set_stored_balance_to_ledger(account) -> Decimal | None:
    """The opposite of align_ledger_to_balance, for where the ledger is right: bring the stored balance to what the ledger
    holds. A plain update, since the ledger is the record and nothing is posted. Returns how much the stored balance moved
    (0 when they already agreed), or None when the ledger is not being written (it would say nothing true then)."""
    from .models import Account

    if not getattr(settings, 'LEDGER_WRITE_ENABLED', False):
        return None
    account.refresh_from_db(fields=['balance'])          # (an earlier save in the same request may have moved it)
    ledger = ledger_balance(account)
    before = Decimal(account.balance).quantize(CENT)
    if before == ledger:
        return Decimal('0.00')
    Account.objects.filter(pk=account.pk).update(balance=ledger, updated_at=timezone.now())
    account.balance = ledger
    return (ledger - before).quantize(CENT)

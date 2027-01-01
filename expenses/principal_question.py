"""Is the money moved into an NPS (or another scheme people pay into) part of the principal typed on it, or new money?

The form asks for a principal, and the same money is often moved in afterwards. The app guesses when it is the same
(account_valuation._principal_not_in_ledger), and no guess is right for everybody, so the person is asked. The answer is kept on each
payment (``Transfer.part_of_principal``), and decides for it wherever the account is valued.

Nobody is asked about every contribution: once one payment was said to be new money, those after it are too, until the person
changes it on the account's page. Nor is a payment a schedule posts asked about: that is always new money.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.utils import timezone

from . import activity
from .account_valuation import _TOP_UP_SCHEMES, DepositMovements, _get_account_ledger_balance, get_current_deposit

AT_ONCE = 50        # payments on the list


@dataclass
class Payment:
    pk: int
    day: date
    amount: Decimal
    come_from: str
    ticked: bool = False


@dataclass
class Question:
    account: object
    principal: Decimal
    payments: list = field(default_factory=list)
    worth_if_part: Decimal | None = None        # (for one payment: what the account shows after each answer)
    worth_if_new: Decimal | None = None
    changing: bool = False


def may_ask(account) -> bool:
    """With a rate, the day it was opened is known and what came in later is new money; people open an NPS with the principal typed
    and move it in over some days, rate or not."""
    return bool(account.is_active and account.account_type in _TOP_UP_SCHEMES and account.deposit_principal and account.deposit_principal > 0
                and not account.deposit_closed_date
                and (account.account_type == 'NPS' or account.deposit_rate is None or account.deposit_start_date is None))


def _by_hand(account, movements):
    """The payments that can be asked about, oldest first. (Those from before the account was added here are in the principal typed
    that day.)"""
    since = timezone.localtime(account.created_at).date() if account.created_at else date.min
    if account.deposit_rate is not None and account.deposit_start_date is not None:
        since = max(since, account.deposit_start_date)
    paid = movements.payments(account, timezone.localdate())
    return sorted((p for p in paid if not p.scheduled and p.day >= since), key=lambda p: (p.day, p.pk))


def answered(account, movements=None) -> bool:
    return may_ask(account) and any(p.said is not None for p in _by_hand(account, movements or DepositMovements()))


def waiting(account, ledger_balance, movements):
    """The payments to ask about now: none, once the principal is all there or a payment was said to be new money."""
    if not may_ask(account):
        return []
    paid = _by_hand(account, movements)
    if any(p.said is False for p in paid):
        return []
    opening = (ledger_balance - sum((p.amount for p in movements.payments(account, timezone.localdate())), Decimal('0'))
               + movements.withdrawn(account, timezone.localdate()))
    told = sum((p.amount for p in paid if p.said), Decimal('0'))
    if account.deposit_rate is None or account.deposit_start_date is None:
        if account.deposit_principal - opening - told <= 0:
            return []
    elif account.deposit_principal - told <= 0:
        return []
    return [p for p in paid if p.said is None]


def question(account, *, changing=False, ledger_balance=None, movements=None):
    """What to ask about this account now, or None. ``changing``: every payment again, with what was answered."""
    from .models import Transfer
    if not may_ask(account):
        return None
    movements = movements or DepositMovements()
    if ledger_balance is None:
        ledger_balance = _get_account_ledger_balance(account)
    paid = _by_hand(account, movements) if changing else waiting(account, ledger_balance, movements)
    if not paid:
        return None
    paid = paid[:AT_ONCE]
    names = dict(Transfer.objects.filter(pk__in=[p.pk for p in paid]).values_list('pk', 'from_account__name'))
    asked = Question(account=account, principal=account.deposit_principal, changing=changing,
                     payments=[Payment(p.pk, p.day, p.amount, names.get(p.pk, ''), bool(p.said)) for p in paid])
    if len(paid) == 1:
        worth = lambda said: get_current_deposit(account, ledger_balance=ledger_balance, movements=movements.supposing({paid[0].pk: said}))
        asked.worth_if_part, asked.worth_if_new = worth(True), worth(False)
    return asked


def after_transfer(transfer):
    """The account to ask about now that this was saved, or None."""
    account = transfer.to_account
    if not may_ask(account) or transfer.part_of_principal is not None:
        return None
    account.refresh_from_db()
    asked = waiting(account, _get_account_ledger_balance(account), DepositMovements())
    return account if any(p.pk == transfer.pk for p in asked) else None


def answer(account, asked, part):
    """``asked``: the ids that were on the list; those in ``part`` are of the principal, the others are new money."""
    from .models import Transfer
    from .signals import invalidate_dashboard_cache
    here = {t.pk: t for t in Transfer.objects.filter(user_id=account.user_id, to_account=account, pk__in=asked)}
    for said, pks in ((True, [pk for pk in here if pk in part]), (False, [pk for pk in here if pk not in part])):
        changed = [here[pk] for pk in pks if here[pk].part_of_principal is not said]
        if not changed:
            continue
        # (written past save(), which takes the money back and moves it again: no amount changes here)
        Transfer.objects.filter(pk__in=[t.pk for t in changed]).update(part_of_principal=said)
        for transfer in changed:
            activity.note(account.user_id, activity.CHANGED, 'account', account.name, account.uuid,
                          {'paid_as_principal' if said else 'paid_as_new': activity._plain(transfer.amount)}, currency=transfer.from_account.currency)
    if here:
        invalidate_dashboard_cache(user_id=account.user_id)
    return len(here)

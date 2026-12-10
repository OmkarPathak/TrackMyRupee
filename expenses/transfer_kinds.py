"""Two kinds of transfer, told apart by the accounts they move money between.

An *investment* transfer puts money into an investment or deposit account (mutual funds, stocks, an FD, a PPF) from an
account that is not itself an investment (`investing.into_investments`). Every other transfer is an *account* transfer: between a person's own bank
accounts, paying a card, or taking money back out of an investment. Nothing is stored; the kind follows from the two
accounts, so older transfers are classified too and an account whose type is corrected reclassifies its transfers.
"""
from __future__ import annotations

from django.db.models import Case, CharField, Q, Value, When

from .account_types import investment_codes
from .investing import into_investments

INVESTMENT, ACCOUNT = 'INVESTMENT', 'ACCOUNT'


def is_investment_move(from_type: str | None, to_type: str | None) -> bool:
    """Whether money moving from an account of one type to an account of another type is an investment (the same rule as
    `investing.into_investments`, for a transfer already in hand)."""
    codes = investment_codes()
    return bool(to_type in codes and from_type not in codes)


def kind_of(transfer) -> str:
    return INVESTMENT if is_investment_move(transfer.from_account.account_type, transfer.to_account.account_type) else ACCOUNT


def investing() -> Q:
    """For a queryset of transfers: the investment transfers. Use ``~investing()`` for the account transfers."""
    return into_investments()


def kind_annotation() -> Case:
    """The kind of each transfer in a queryset, to put in a list or a union with other kinds of entry."""
    return Case(When(investing(), then=Value(INVESTMENT)), default=Value(ACCOUNT), output_field=CharField())

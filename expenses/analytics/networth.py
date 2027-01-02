"""Net worth at the end of each step of a period, and what it is made of.

``LedgerReadService.get_net_worth`` already knows how to value every account on any past day; this module asks
it for a handful of dates (never more than ``MAX_POINTS``) and keeps the answers in the cache until something
the net worth depends on changes (the same signals that clear the other dashboard caches).
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from ..account_types import ACCOUNT_TYPES, is_liability
from ..ledger_read_service import LedgerReadService

MAX_POINTS = 12
CACHE_SECONDS = 600
ZERO = Decimal('0')

# (key, label, the app's account groups it is made of); anything unmatched but owed counts as a loan or card
GROUPS = (
    ('cash', _('Cash & bank'), ('Cash & Bank',)),
    ('fixed', _('Fixed income'), ('Fixed-Income',)),
    ('invest', _('Investments'), ('Investments',)),
    ('property', _('Property & insurance'), ('Physical Assets', 'Insurance')),
    ('debt', _('Loans & cards'), ('Short-Term Credit', 'Long-Term Loans')),
)
# the old catch-all account types
_LEGACY = {'CASH': 'cash', 'BANK': 'cash', 'INVESTMENT': 'invest', 'FIXED_DEPOSIT': 'fixed', 'OTHER': 'property'}
OTHER_KEY = 'other'                                           # savings-goal reserves

_GROUP_OF: dict[str, str] = {}
for _key, _title, _names in GROUPS:
    for _group, _choices in ACCOUNT_TYPES:
        if _group in _names:
            for _code, _display in _choices:
                _GROUP_OF.setdefault(_code, _key)
_GROUP_OF.update(_LEGACY)
CARD_CODES = {code for _group, _choices in ACCOUNT_TYPES if _group == 'Short-Term Credit' for code, _display in _choices}


def group_of(account_type: str) -> str:
    return _GROUP_OF.get(account_type) or ('debt' if is_liability(account_type) else 'property')


def group_labels() -> dict[str, str]:
    labels = {key: str(title) for key, title, _names in GROUPS}
    labels[OTHER_KEY] = str(_('Other'))
    return labels


@dataclass(frozen=True)
class NetWorthPoint:
    day: date
    total: Decimal
    groups: dict[str, Decimal]
    held: dict[str, Decimal]                  # the same, counting only accounts with a positive balance
    owed: dict[str, Decimal] = field(default_factory=dict)      # what is owed (positive), as 'cards' and 'loans'
    accounts: dict[int, Decimal] = field(default_factory=dict)  # account id -> what it adds to net worth (below zero when owed)
    gains: dict[int, Decimal] = field(default_factory=dict)     # account id -> its value over the money put in (interest, market value)

    @property
    def idle(self) -> Decimal:
        """Money sitting in bank accounts: only what you hold, so an overdrawn account does not shrink it."""
        return self.held.get('cash', ZERO)

    @property
    def growing(self) -> Decimal:
        return self.held.get('invest', ZERO) + self.held.get('fixed', ZERO)


def _cache_key(user_id: int) -> str:
    return f'analytics_nw_points_v4_{user_id}'


def _point(accounts, as_of: date, total: Decimal, balances: dict, unlinked_loans: Decimal = ZERO,
           ledger: dict | None = None, currency: str = '') -> NetWorthPoint:
    groups: dict[str, Decimal] = {}
    held: dict[str, Decimal] = {}
    owed: dict[str, Decimal] = {}
    values: dict[int, Decimal] = {}
    gains: dict[int, Decimal] = {}
    for account in accounts:
        if account.closed_on and account.pk not in balances:
            continue                                           # (closed by then)
        value = Decimal(str(balances.get(account.pk, ZERO)))
        liability = is_liability(account.account_type)
        if liability:
            value = -abs(value)                                # what is owed always reduces net worth
        values[account.pk] = value
        if not liability and ledger and account.pk in ledger and account.currency == currency:
            gains[account.pk] = value - Decimal(str(ledger[account.pk]))
        key = group_of(account.account_type)
        groups[key] = groups.get(key, ZERO) + value
        if liability:
            side = 'cards' if account.account_type in CARD_CODES else 'loans'
            owed[side] = owed.get(side, ZERO) - value
        if not liability and value > 0:
            held[key] = held.get(key, ZERO) + value
    if unlinked_loans:                                         # a loan no account stands for is owed like any other
        groups['debt'] = groups.get('debt', ZERO) - unlinked_loans
        owed['loans'] = owed.get('loans', ZERO) + unlinked_loans
    groups[OTHER_KEY] = Decimal(str(total)) - sum(groups.values(), ZERO)
    if groups[OTHER_KEY] > 0:
        held[OTHER_KEY] = groups[OTHER_KEY]
    return NetWorthPoint(day=as_of, total=Decimal(str(total)), groups=groups, held=held, owed=owed, accounts=values, gains=gains)


def net_worth_points(user, days: Iterable[date], today: date) -> list[NetWorthPoint]:
    """The net worth on each of ``days`` (the last may be today), computing only the ones not already cached."""
    days = list(days)
    stored: dict[str, dict] = cache.get(_cache_key(user.id)) or {}
    wanted = {min(day, today) for day in days if min(day, today).isoformat() not in stored}
    details: dict[date, dict] = {day: {'ledger': {}} for day in wanted}
    values: dict[date, tuple] = LedgerReadService.get_net_worth_on_days(user, [day for day in wanted if day < today], details)
    if today in wanted:
        values[today] = LedgerReadService.get_net_worth(user, detail=details[today])
    # (an account closed since still has its place in the days before; _point leaves out the ones a day has no balance for)
    accounts = list(user.accounts.filter(Q(is_active=True) | Q(closed_on__gt=min(wanted)))) if wanted else []
    currency = user.profile.currency if wanted else ''
    out: list[NetWorthPoint] = []
    for day in days:
        key = min(day, today).isoformat()
        hit = stored.get(key)
        if hit is None:
            detail = details[min(day, today)]
            point = _point(accounts, min(day, today), *values[min(day, today)], Decimal(str(detail.get('unlinked_loans') or 0)),
                           detail.get('ledger'), currency)
            hit = {'total': str(point.total), 'groups': {k: str(v) for k, v in point.groups.items()},
                   'held': {k: str(v) for k, v in point.held.items()}, 'owed': {k: str(v) for k, v in point.owed.items()},
                   'accounts': {k: str(v) for k, v in point.accounts.items()}, 'gains': {k: str(v) for k, v in point.gains.items()}}
            stored[key] = hit
        out.append(NetWorthPoint(day=min(day, today), total=Decimal(hit['total']),
                                 groups={k: Decimal(v) for k, v in hit['groups'].items()},
                                 held={k: Decimal(v) for k, v in hit.get('held', {}).items()},
                                 owed={k: Decimal(v) for k, v in hit.get('owed', {}).items()},
                                 accounts={k: Decimal(v) for k, v in hit['accounts'].items()}, gains={k: Decimal(v) for k, v in hit['gains'].items()}))
    cache.set(_cache_key(user.id), stored, CACHE_SECONDS)
    return out

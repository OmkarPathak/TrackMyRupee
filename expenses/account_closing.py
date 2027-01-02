"""Closing an account, and what a closed one allows.

A closed account (is_active False, closed_on set) keeps its history. Nothing new is recorded in it, and the entries it has keep
their amount, date and account; what they are about (category, description, payment method) can still be put right. Reopening it
lifts all of that. Net worth counts it on every day before the one it was closed on.

The rule is kept by the models themselves (see guard_save and guard_delete, connected in signals.py), so it holds for every way in:
pages, undo buttons, imports, assistants and the admin. AccountClosed is not a ValidationError on purpose: several views turn those
into a message about exchange rates. ClosedAccountMiddleware answers it.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Exists, Max, OuterRef, QuerySet
from django.utils import timezone
from django.utils.translation import gettext as _

from .account_types import STRATEGY, strategy_for

ZERO = Decimal('0.00')


class AccountClosed(Exception):
    """Something would change what a closed account holds."""

    def __init__(self, account):
        self.account = account
        super().__init__(_('%(account)s is closed, so its entries are locked. Reopen it to change them.') % {'account': account.name})


_allowed: ContextVar[bool] = ContextVar('closed_accounts_may_change', default=False)


@contextmanager
def closed_accounts_may_change():
    """For deleting a person's data, where a closed account goes with everything else."""
    token = _allowed.set(True)
    try:
        yield
    finally:
        _allowed.reset(token)


# ── The lock ─────────────────────────────────────────────────────────────────────────────────────

# {model: (the links to the account, what may not change)}. A change of any link counts as well.
GUARDED = {
    'Expense': (('account',), ('amount', 'currency', 'date', 'is_deleted')),
    'Income': (('account',), ('amount', 'currency', 'date', 'is_deleted')),
    'Transfer': (('from_account', 'to_account'), ('amount', 'date', 'is_deleted')),
    'GoalContribution': (('account',), ('amount', 'date', 'goal_id', 'is_deleted')),
    'LoanRepayment': (('from_account',), ('amount', 'principal_portion', 'interest_portion', 'date', 'loan_id', 'is_deleted')),
    'LoanDisbursement': (('account',), ('amount', 'date', 'loan_id', 'is_deleted')),
    'CapitalEvent': (('account',), ('amount', 'currency', 'date', 'subtype', 'include_in_net_worth', 'linked_loan_id', 'is_deleted')),
    'HoldingTransaction': (('holding__account',), ('amount', 'date', 'kind', 'units', 'holding_id')),
}
# Filing an entry in another currency under something else posts it again, at today's rate: that would move the closed balance
_REPRICED = ('category', 'source')
# Kept as they were recorded: saving a new description must not convert the amount again at today's rate
_KEPT = ('exchange_rate', 'base_amount')


def _linked(instance, path):
    for name in path.split('__'):
        instance = getattr(instance, name, None)
    return instance


def guard_save(sender, instance, raw=False, **kwargs):
    if raw or _allowed.get():
        return
    links, fields = GUARDED[sender.__name__]
    now = [account for account in (_linked(instance, path) for path in links) if account is not None]
    if instance._state.adding:
        for account in now:
            if account.closed_on:
                raise AccountClosed(account)
        return
    before = instance.__dict__.pop('_row_before', None) or sender._base_manager.select_related(*links).filter(pk=instance.pk).first()
    if before is None:
        return
    was = [account for account in (_linked(before, path) for path in links) if account is not None]
    closed = next((account for account in was + now if account.closed_on), None)
    if closed is None:
        return
    if sender.__name__ == 'HoldingTransaction' and before.status == 'PENDING' and before.date == instance.date:
        return                      # (an order placed before the account was closed gets the price of its day)
    if getattr(before, 'currency', closed.currency) != closed.currency:
        fields += _REPRICED
    if {a.pk for a in was} != {a.pk for a in now} or any(getattr(before, f) != getattr(instance, f) for f in fields if hasattr(before, f)):
        raise AccountClosed(closed)
    for name in _KEPT:
        if any(f.attname == name for f in sender._meta.concrete_fields):
            setattr(instance, name, getattr(before, name))


def guard_delete(sender, instance, origin=None, **kwargs):
    if _allowed.get():
        return
    if origin is not None and origin is not instance and not (isinstance(origin, QuerySet) and origin.model is sender):
        return                      # (it goes with something else that is being deleted, which has its own rule)
    for path in GUARDED[sender.__name__][0]:
        account = _linked(instance, path)
        if account is not None and account.closed_on:
            raise AccountClosed(account)


def refuse_if_closed(*accounts):
    """For writes that go around save(): bulk creates, and work done in parts that must not stop half way."""
    for account in accounts:
        if account is not None and account.closed_on:
            raise AccountClosed(account)


def lock_form(form, links, fields):
    """On the form of an entry in a closed account: what is locked is shown but not taken from the page. Sets form.closed_lock,
    which components/closed_lock.html explains to the person."""
    form.closed_lock = None
    instance = form.instance
    if not instance.pk:
        return
    accounts = {name: getattr(instance, name, None) for name in links}
    closed = [account for account in accounts.values() if account is not None and account.closed_on]
    if not closed:
        return
    for name, account in accounts.items():
        field = form.fields.get(name)
        if field is not None and account is not None:
            field.queryset = type(account)._base_manager.filter(pk=account.pk)
            if hasattr(field, 'object_cache'):
                field.object_cache = {account.pk: account}
    if getattr(instance, 'currency', closed[0].currency) != closed[0].currency:
        fields += ('category', 'source_type')
    names = [name for name in (*links, *fields) if name in form.fields]
    for name in names:
        form.fields[name].disabled = True
    form.closed_lock = {'account': closed[0], 'fields': ','.join(names),
                        'labels': {str(form.fields[name].label) for name in names},
                        'shown': {name: account.name for name, account in accounts.items() if account is not None}}


# ── What an account holds ────────────────────────────────────────────────────────────────────────

def _entry_sources():
    """(model, its link to the account) for everything that is an entry of an account."""
    from . import models as m
    return [(getattr(m, name), link) for name, (links, _fields) in GUARDED.items() for link in links]


def _live(model):
    found = model._base_manager.all()
    return found.filter(is_deleted=False) if any(f.name == 'is_deleted' for f in model._meta.fields) else found


def last_entry_date(account) -> date | None:
    """The day of the newest entry, or None for an account with none."""
    days = [_live(model).filter(**{link: account}).aggregate(d=Max('date'))['d'] for model, link in _entry_sources()]
    return max((d for d in days if d), default=None)


def never_used(accounts):
    """The accounts of a queryset that have no entries and nothing else standing on them: the only ones that can be deleted."""
    from . import models as m
    for model, link in _entry_sources():
        accounts = accounts.exclude(Exists(model._base_manager.filter(**{link: OuterRef('pk')})))
    for model, links in ((m.Holding, ('account',)), (m.RecurringTransaction, ('account', 'from_account', 'to_account', 'payout_for')),
                         (m.AccountReconciliation, ('account',)), (m.Loan, ('pre_emi_account',))):
        for link in links:
            accounts = accounts.exclude(Exists(model._base_manager.filter(**{link: OuterRef('pk')})))
    return accounts.filter(linked_loan__isnull=True, linked_physical_asset__isnull=True)


def keeps_cash(account) -> bool:
    """Whether its balance is money that has to go somewhere when it closes (and not a loan, a fund, a policy or a house)."""
    return strategy_for(account.account_type) in (STRATEGY.BALANCE, STRATEGY.REVOLVING_CREDIT)


def owes_on_card(account) -> bool:
    return strategy_for(account.account_type) == STRATEGY.REVOLVING_CREDIT and account.balance < 0


# ── Closing and reopening ────────────────────────────────────────────────────────────────────────

def _correct(account, delta, why):
    """Move the balance by ``delta`` without it being income or spending, in the account and in the ledger."""
    from .ledger_alignment import align_ledger_to_balance
    account.balance = (account.balance + delta).quantize(Decimal('0.01'))
    account.save(update_fields=['balance', 'updated_at'])
    align_ledger_to_balance(account, kind=f'{why}-{timezone.now():%Y%m%d%H%M%S%f}', note=why)


@transaction.atomic
def close(account, on: date, move_to=None, correct=False):
    """Close ``account`` on a day. What it still holds goes to ``move_to`` (or comes from it, for a balance below zero), or is
    corrected away. The form has checked the choices; what is checked again here is what may have changed since."""
    from .models import Account, Transfer
    account = Account.objects.select_for_update().get(pk=account.pk)
    if not account.is_active:
        return account
    left = account.balance if keeps_cash(account) else ZERO
    if left and move_to is not None:
        if left > 0:
            Transfer(user=account.user, from_account=account, to_account=move_to, amount=left, date=on).save()
        else:
            from .utils import get_exchange_rate
            amount = -left
            if move_to.currency != account.currency:
                amount = (amount * get_exchange_rate(account.currency, move_to.currency)).quantize(Decimal('0.01'))
            Transfer(user=account.user, from_account=move_to, to_account=account, amount=amount, date=on).save()
        account.refresh_from_db()
        left = account.balance      # (a paisa can be left over from a conversion)
        correct = bool(left)
    if left and correct:
        _correct(account, -left, 'ACCOUNT_CLOSED')
        account.closing_correction = -left
    account.is_active = False
    account.is_pinned = False
    account.closed_on = on
    account.save()
    return account


@transaction.atomic
def reopen(account):
    """The account takes entries again. A balance that was corrected away on closing comes back; money that was moved stays
    where it went, as a transfer that can be deleted."""
    from .activity import quiet
    from .models import Account
    account = Account.objects.select_for_update().get(pk=account.pk)
    if account.is_active:
        return account
    correction = account.closing_correction
    account.is_active, account.closed_on, account.closing_correction = True, None, None
    account.save()
    if correction:
        _correct(account, -correction, 'ACCOUNT_REOPENED')
    policy = account.linked_physical_asset
    if policy is not None and not policy.is_active:          # (Account.save switched it off when the account closed)
        policy.is_active = True
        with quiet():               # (the account's own line says it)
            policy.save(update_fields=['is_active'])
    return account


"""Credit cards of one bank that use one limit between them.

The cards that share a limit have the same ``limit_group``, and each keeps the limit itself in ``credit_limit``, so what reads a
card's limit needs to know nothing of this. What is owed stays each card's own; how much of the limit is used, and what is left of
it, is counted over all of them (``limit_used``, ``available_credit`` and ``credit_utilization_pct`` on the account).

Nothing is joined by itself: two cards can have equal limits that are separate. ``waiting`` finds the cards that look as if they
share one, and the person is asked. ``own_limit`` remembers a no.
"""
import uuid
from decimal import Decimal

from django.db import transaction
from django.utils.translation import ngettext

CARD = 'CREDIT_CARD'
ZERO = Decimal('0.00')
# (words a name starts with that say nothing of the bank)
NO_BANK = frozenset({'credit', 'card', 'cc', 'my', 'the', 'new', 'old', 'rupay', 'visa', 'mastercard'})


# ── Reading ──────────────────────────────────────────────────────────────────────────────────────

def attach(accounts, *, balances=None, complete=False):
    """Work out the shared limits of one person's ``accounts`` at once, instead of one query for each card.
    ``balances``: {id: balance} where the caller has read them. ``complete``: no open account is missing from the list."""
    from .ledger_read_service import LedgerReadService
    from .models import Account
    sharing = [a for a in accounts if a.limit_group and a.is_active]
    for account in accounts:
        account._limit_mates, account._limit_used = [], None
    if not sharing:
        return accounts
    members = {a.pk: a for a in sharing}
    if not complete:
        missing = list(Account.objects.filter(user_id=sharing[0].user_id, is_active=True, limit_group__in={a.limit_group for a in sharing})
                       .exclude(pk__in=members))
        for account in missing:
            account.user = sharing[0].user
        for pk, balance in LedgerReadService.get_account_balances(missing).items():
            next(a for a in missing if a.pk == pk).display_balance = balance
        members.update({a.pk: a for a in missing})
    groups = {}
    for account in members.values():
        groups.setdefault(account.limit_group, []).append(account)
    for account in sharing:
        together = groups[account.limit_group]
        if len(together) < 2:
            continue
        account._limit_mates = sorted((a for a in together if a.pk != account.pk), key=lambda a: a.name.lower())
        account._limit_used = sum((_owed(a, balances) for a in together), ZERO)
    return accounts


def _owed(account, balances):
    if balances is not None and account.pk in balances:
        return max(ZERO, -Decimal(str(balances[account.pk] or 0)))
    return account.used_credit


def group_name(cards):
    """What their names start with ("ICICI"), or how many they are."""
    words = [card.name.split() for card in cards]
    same = []
    for column in zip(*words):
        if len({word.casefold() for word in column}) > 1:
            break
        same.append(column[0])
    return ' '.join(same) or ngettext('%(count)s card', '%(count)s cards', len(cards)) % {'count': len(cards)}


def all_limits(cards):
    """How much of the limits of ``cards`` is used, all together and in the person's own currency (``base_rate`` on each): a limit
    that cards share is counted once. None when no card has one. ``whole``: that is also all that they owe."""
    once = {card.limit_group if card.limit_mates else card.pk: card for card in cards if card.is_active and card.has_credit_limit}
    if not once:
        return None
    return {'used': sum((c.limit_used * c.base_rate for c in once.values()), ZERO), 'limit': sum((c.credit_limit * c.base_rate for c in once.values()), ZERO),
            'whole': all(card.has_credit_limit and card.display_balance <= 0 for card in cards)}


# ── The question ─────────────────────────────────────────────────────────────────────────────────

def waiting(cards):
    """[the cards of one bank with one and the same limit, ...] that nobody has said share it, or do not."""
    alike = {}
    for card in cards:
        bank = (card.name.split() or [''])[0].casefold()
        if card.account_type == CARD and card.is_active and card.has_credit_limit and len(bank) > 1 and bank not in NO_BANK and not bank.isdigit():
            alike.setdefault((bank, card.currency, card.credit_limit), []).append(card)
    found = []
    for some in alike.values():
        sizes = {}
        for card in some:
            if card.limit_group:
                sizes[card.limit_group] = sizes.get(card.limit_group, 0) + 1
        alone = [card for card in some if sizes.get(card.limit_group, 0) < 2]
        groups = [key for key, size in sizes.items() if size > 1]
        # (two groups of one bank are what the person made of them)
        if len(some) > 1 and len(groups) < 2 and any(not card.own_limit for card in alone):
            found.append(sorted((c for c in some if c not in alone or not c.own_limit), key=lambda c: c.name.lower()))
    return [some for some in found if len(some) > 1]


def question(account):
    """The cards to ask about on this card's page, itself among them, or None."""
    from .models import Account
    from .plan_locks import open_accounts
    if account.account_type != CARD or not account.is_active or not account.has_credit_limit:
        return None
    alike = open_accounts(account.user).filter(account_type=CARD, credit_limit=account.credit_limit, currency=account.currency).exclude(pk=account.pk)
    if not alike.exists():
        return None
    cards = list(Account.objects.filter(pk__in=alike.values('pk'))) + [account]
    return next((some for some in waiting(cards) if account in some), None)


def answer(account, yes):
    """Was there anything to answer? (The same answer can come twice.)"""
    cards = question(account)
    if not cards:
        return False
    if yes:
        share(account, [c for c in cards if c.pk != account.pk])
    else:
        from .models import Account
        Account.objects.filter(pk__in=[c.pk for c in cards if not c.limit_group]).update(own_limit=True)
        account.own_limit = not account.limit_group
    return True


# ── Changing ─────────────────────────────────────────────────────────────────────────────────────

def _names(cards):
    return ', '.join(sorted((c.name for c in cards), key=str.lower))


def _say(account, before, after):
    """One line in Activity, on the card it was done from."""
    from . import activity
    if before != after:
        activity.note(account.user_id, activity.CHANGED, 'account', account.name, account.uuid, {'shares_limit_with': after or None},
                      {'shares_limit_with': before} if before else None, account.currency)


@transaction.atomic
def share(account, others):
    """``account`` and ``others`` have one limit, the one on ``account``, and no other card has a part in it. No others: its own."""
    from .models import Account
    mine = Account.objects.select_for_update().filter(user_id=account.user_id, is_active=True)
    now = Account.objects.get(pk=account.pk).limit_group
    were = list(mine.filter(limit_group=now).exclude(pk=account.pk)) if now else []
    others = list(mine.filter(pk__in=[c.pk for c in others], account_type=CARD, currency=account.currency).exclude(pk=account.pk))
    left = [c.pk for c in were if c not in others]
    touched = {c.limit_group for c in others if c.limit_group} | ({now} if now else set())
    if others:
        group = now or uuid.uuid4()
        # (past save(): no balance changes, and the one line in Activity is the card's that was edited)
        mine.filter(pk__in=[account.pk, *(c.pk for c in others)]).update(limit_group=group, credit_limit=account.credit_limit, own_limit=False)
        account.limit_group, account.own_limit = group, False
    elif now:
        mine.filter(pk=account.pk).update(limit_group=None, own_limit=True)
        account.limit_group, account.own_limit = None, True
    if left and others:
        # (taken out by hand, so not asked about again. With no others it is this card that left, and the rest go on sharing)
        mine.filter(pk__in=left).update(limit_group=None, own_limit=True)
    for group in touched:
        tidy(group)
    account.__dict__.pop('_limit_used', None)
    account.__dict__.pop('_limit_mates', None)
    _say(account, _names(were), _names(others))


def tidy(group):
    """One card left does not share with anyone: it is a card like any other again, and keeps the limit."""
    from .models import Account
    cards = Account.objects.filter(limit_group=group, is_active=True)
    if cards.count() < 2:
        cards.update(limit_group=None)


def limit_changed(account):
    """The card was changed somewhere that knows of it only (Guided Setup, a form left open from before): the others have its new
    limit too. In another currency, or with no limit, it does not share one any more."""
    from .models import Account
    if not account.limit_group:
        return
    others = Account.objects.filter(limit_group=account.limit_group, user_id=account.user_id, is_active=True).exclude(pk=account.pk)
    if not account.has_credit_limit or others.exclude(currency=account.currency).exists():
        share(account, [])
    else:
        others.update(credit_limit=account.credit_limit)


def choices(user, account=None, *, ticked=None):
    """The other cards, for the card's form: what each owes, its limit, and the cards it already shares it with."""
    from .ledger_read_service import LedgerReadService
    from .models import Account
    from .plan_locks import open_accounts
    group = account.limit_group if account is not None and account.pk else None
    mates = list(Account.objects.filter(user=user, limit_group=group, is_active=True).values_list('pk', flat=True)) if group else []
    cards = list(open_accounts(user, keep=mates).filter(account_type=CARD).exclude(pk=account.pk if account is not None else None).order_by('name', 'id'))
    balances = LedgerReadService.get_account_balances(cards)
    chosen = set(mates) if ticked is None else ticked
    rows = [{'card': c, 'owed': _owed(c, balances), 'ticked': c.pk in chosen,
             'with': ' '.join(str(o.pk) for o in cards if c.limit_group and o.limit_group == c.limit_group and o.pk != c.pk)} for c in cards]
    return sorted(rows, key=lambda r: not r['ticked'])


__all__ = ['all_limits', 'attach', 'answer', 'choices', 'group_name', 'limit_changed', 'question', 'share', 'tidy', 'waiting']

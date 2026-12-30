"""What a person's plan leaves open, in one place.

When a plan ends (or drops from Pro to Plus) nothing is deleted. The oldest accounts, loans and schedules up to the plan's
number stay open and the newer ones are locked: they stay in the lists and in every total, but they cannot be opened,
changed or chosen on a form until the person upgrades again (or has fewer of them). The numbers are in
finance_tracker/plans.py. The same oldest-first order is used by UserProfile.is_account_locked and the others, and by the
engine that posts schedules, so a page can never offer what another page says is locked.

Every function gives a queryset with the rule inside it: no extra query, and nothing at all is added for an unlimited plan.
"""
from django.db.models import Q

from finance_tracker.plans import get_limit


def _within(queryset, user, limit_key, keep=()):
    """`queryset` (everything that uses up the plan's number) narrowed to what the plan leaves open. ``keep``: ids
    that stay as well, for the form of an entry that already uses them (None is ignored)."""
    limit = get_limit(user.profile.active_tier, limit_key)
    if limit == -1 or limit is None:
        return queryset
    open_ids = queryset.order_by('created_at', 'id').values('pk')[:limit]
    rule = Q(pk__in=open_ids)
    keep = [pk for pk in keep if pk]
    if keep:
        rule |= Q(pk__in=keep)
    return queryset.filter(rule)


def open_accounts(user, keep=()):
    from .models import Account
    return _within(Account.objects.filter(user=user, is_active=True), user, 'accounts', keep)


def locked_accounts(user):
    """The accounts beyond the plan: nothing new is recorded in them, by a person or by a schedule."""
    from .models import Account
    if get_limit(user.profile.active_tier, 'accounts') in (-1, None):
        return Account.objects.none()
    return Account.objects.filter(user=user, is_active=True).exclude(pk__in=open_accounts(user).values('pk'))


def open_loans(user, keep=()):
    """The loans still being repaid that the plan leaves open."""
    from .models import Loan
    return _within(Loan.objects.filter(user=user, is_active=True), user, 'loans', keep)


def open_schedules(user):
    """The schedules that will record something: within the plan's number, and not on an account the plan has locked."""
    from .models import RecurringTransaction
    found = _within(RecurringTransaction.objects.filter(user=user, is_active=True), user, 'recurring_transactions')
    if get_limit(user.profile.active_tier, 'accounts') in (-1, None):
        return found
    locked = locked_accounts(user).values('pk')
    return found.exclude(account__in=locked).exclude(from_account__in=locked).exclude(to_account__in=locked)


def locked_account_of(schedule, locked_ids):
    """The locked account this schedule would use, or None."""
    for name in ('account', 'from_account', 'to_account'):
        if getattr(schedule, f'{name}_id') in locked_ids:
            return getattr(schedule, name)
    return None

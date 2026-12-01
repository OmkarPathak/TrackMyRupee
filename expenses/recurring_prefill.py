"""Start a recurring transaction from one the user already recorded (the "Make recurring" item in a row's menu).

The new schedule's first repeat is one month after that transaction, never on it, so the original is not created a second
time; if that date has already passed (an old transaction), it moves on to the next such date from today.
"""
import uuid
from datetime import date

from dateutil.relativedelta import relativedelta
from django.http import Http404
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .models import Expense, Income, Transfer

PARAMS = {'from_expense': (Expense, 'EXPENSE'), 'from_income': (Income, 'INCOME'), 'from_transfer': (Transfer, 'TRANSFER')}
KIND_NAMES = {'EXPENSE': _('expense'), 'INCOME': _('income'), 'TRANSFER': _('transfer')}


def first_repeat(when: date, today: date) -> date:
    """One month after `when`; if that is already past, the first monthly date from `when` that is not."""
    months = 1
    while when + relativedelta(months=months) < today:
        months += 1
    return when + relativedelta(months=months)


def _key(value):
    """A row id as the lists write it: a UUID with or without dashes, or the old numeric id."""
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return str(value)


def prefill(user, params):
    """(initial form values, note for the page) for ?from_expense=, ?from_income= or ?from_transfer=; (None, None) when there is no
    such transaction of this user's (or it was deleted), so a wrong or stale link just opens the empty form."""
    from .views.utils import get_object_by_uuid_or_pk          # (here, not at the top: the views import this module)

    for param, (model, kind) in PARAMS.items():
        value = params.get(param)
        if not value:
            continue
        try:
            obj = get_object_by_uuid_or_pk(model, _key(value), user=user)
        except (Http404, ValueError, TypeError):
            return None, None
        if getattr(obj, 'is_deleted', False):
            return None, None
        return _initial(obj, kind)
    return None, None


def _initial(obj, kind):
    when = obj.date.date() if hasattr(obj.date, 'date') else obj.date
    repeats = first_repeat(when, timezone.localdate())
    initial = {'transaction_type': kind, 'amount': obj.amount, 'frequency': 'MONTHLY', 'start_date': repeats}
    if kind == 'EXPENSE':
        initial.update(account=obj.account_id, category=obj.category, currency=obj.currency, payment_method=obj.payment_method,
                       description=obj.description or obj.category)
        label, currency = obj.description or obj.category, obj.currency
    elif kind == 'INCOME':
        initial.update(account=obj.account_id, source=obj.source, currency=obj.currency, description=obj.description or obj.source)
        label, currency = obj.source, obj.currency
    else:
        currency = getattr(obj.from_account, 'currency', None) or '₹'
        label = obj.description or f'{obj.from_account.name} → {obj.to_account.name}'
        initial.update(from_account=obj.from_account_id, to_account=obj.to_account_id, currency=currency, description=label)
    note = {'kind': KIND_NAMES[kind], 'amount': obj.amount, 'currency': currency, 'date': when, 'label': label, 'first_repeat': repeats}
    return initial, note

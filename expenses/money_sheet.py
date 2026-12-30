"""Behind the Add income and Move Money sheets: what they start with, and saving what was filled in.

The rules are those of the full forms (IncomeForm, TransferForm), which do the saving, so the two ways of adding cannot differ.
"""
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation

from django.urls import reverse
from django.utils import timezone

from . import usual
from .account_types import holdings_codes
from .composer import CURRENCY_CODES, account_info, visible_accounts
from .entry_examples import income_examples, move_examples
from .form_defaults import default_account, most_used_account
from .forms import INCOME_SOURCE_ICONS, IncomeForm, TransferForm
from .models import CURRENCY_CHOICES, Income, RecurringTransaction, Transfer
from .plan_locks import open_accounts
from .templatetags.expense_extras import without_recurring_suffix
from .transfer_shortcuts import transfer_shortcuts

INCOME, MOVE = 'income', 'move'
MODELS = {INCOME: Income, MOVE: Transfer}
RECENT = 120                # entries looked at for what is usual
CHIPS = 4


def _plain(amount) -> str:
    return format(amount.normalize(), 'f')


def _accounts(user, accounts):
    funds = holdings_codes()
    return [{'id': a.id, 'name': a.name, 'type': a.account_type, 'currency': a.currency, 'balance': str(a.balance), 'funds': a.account_type in funds}
            for a in accounts]


def income_history(user):
    """The person's latest incomes, newest first, as (description, source, amount, currency, account)."""
    rows = (Income.objects.filter(user=user, refund_for_expense=None, refund_for_capital_event=None).order_by('-date', '-id')
            .values_list('description', 'source_type', 'amount', 'currency', 'account_id')[:RECENT])
    return [(without_recurring_suffix(d or '').strip(), *rest) for d, *rest in rows]


def _income_data(user, accounts):
    ids = {a.id for a in accounts}
    history = income_history(user)
    labels = dict(Income.SOURCE_TYPE_CHOICES)
    used = Counter(row[1] for row in history)
    only = accounts[0].pk if len(accounts) == 1 else None
    order = list(dict.fromkeys(row[4] for row in history if row[4] in ids))
    start = order[0] if order else getattr(default_account(accounts), 'pk', None) or only
    return {
        'sources': [{'value': v, 'text': str(labels[v]), 'icon': INCOME_SOURCE_ICONS.get(v, 'bi-wallet2')}
                    for v in sorted(labels, key=lambda v: -used[v])],
        'repeats': [{'value': v, 'text': str(text)} for v, text in RecurringTransaction.FREQUENCY_CHOICES],
        'usual': [{'name': u['description'] or str(labels.get(u['source_type'], u['source_type'])), 'description': u['description'], 'source': u['source_type'],
                   'amount': _plain(u['amount']) if u['amount'] is not None else None, 'currency': u['currency'], 'account_id': u['account_id']}
                  for u in usual.usual_incomes(user, ids, CHIPS)],
        'start': {'account': start, 'last_used': bool(order)},
        'by_use': order,
        'currencies': [{'value': sym, 'text': sym if sym == CURRENCY_CODES.get(sym, sym) else f'{sym} {CURRENCY_CODES[sym]}'} for sym, _l in CURRENCY_CHOICES],
    }


def _move_data(user, accounts):
    ids = {a.id for a in accounts}
    names = {a.id: a.name for a in accounts}
    short = transfer_shortcuts(user, ids)
    last = next(iter(short['pairs']), None)
    busiest = None if last else most_used_account(accounts)
    order = []
    for pair in short['pairs']:
        order += [pair['from'], pair['to']]
    order += [o['id'] for o in short['often']]
    return {
        'usual': [{'from': u['from_account_id'], 'to': u['to_account_id'], 'from_name': names[u['from_account_id']], 'to_name': names[u['to_account_id']],
                   'amount': _plain(u['amount']) if u['amount'] is not None else None} for u in usual.usual_moves(user, ids, CHIPS)],
        'start': {'from': last['from'] if last else (busiest.pk if busiest else None), 'last_used': bool(last)},
        'by_use': list(dict.fromkeys(order)),
    }


def payload(user, kind):
    accounts = visible_accounts(user)
    data = {'today': timezone.localdate().isoformat(), 'currency': user.profile.currency, 'accounts': _accounts(user, accounts)}
    data.update((_income_data if kind == INCOME else _move_data)(user, accounts))
    if kind == INCOME:
        data['examples'] = income_examples(account_info(accounts), data['start']['account'])
    else:
        usual_to = data['usual'][0] if data['usual'] else {}
        data['examples'] = move_examples(account_info(accounts), usual_to.get('from') or data['start']['from'], usual_to.get('to'))
    return data


def again(entry, kind):
    """What the sheet starts with to add ``entry`` once more, like one of the usual ones."""
    same = {'amount': _plain(entry.amount), 'description': without_recurring_suffix(entry.description or '')}
    if kind == MOVE:
        return dict(same, **{'from': entry.from_account_id, 'to': entry.to_account_id})
    return dict(same, source=entry.source_type, currency=entry.currency, account_id=entry.account_id)


def bound_form(user, kind, body):
    """The full form, filled in with what the sheet sent."""
    def text(name):
        value = body.get(name)
        return '' if value is None else str(value)
    data = {'date': text('date'), 'amount': text('amount').replace(',', ''), 'description': text('description').strip()[:500], 'client_dedup_key': text('key')[:255]}
    if kind == MOVE:
        data.update(from_account=text('from'), to_account=text('to'))
        form = TransferForm(data, user=user)
    else:
        data.update(currency=text('currency'), account=text('account'), source_type=text('source'), frequency=text('repeats'))
        if data['frequency']:
            data['add_to_recurring'] = 'on'
        form = IncomeForm(data, user=user)
    form.instance.user = user
    return form


def already_saved(user, kind, body):
    """The entry an earlier copy of the same request made (a double tap, a retry after a lost answer), or None."""
    key = str(body.get('key') or '')[:255]
    return MODELS[kind].objects.filter(user=user, client_dedup_key=key).first() if key else None


def field_errors(kind, form):
    """The form's messages under the sheet's names for the fields; '' is about the whole."""
    names = {'account': 'account', 'source_type': 'source', 'frequency': 'repeats', 'add_to_recurring': 'repeats', 'from_account': 'from', 'to_account': 'to',
             'amount': 'amount', 'date': 'date', 'description': 'description', 'currency': 'amount'}
    return {names.get(field, ''): errors[0] for field, errors in form.errors.items()}


def full_form_url(kind):
    return reverse('income-create' if kind == INCOME else 'transfer-create')


# ── The full form, opened from a sheet ──────────────────────────────────────────

def from_query(request, kind):
    """First values for the full form from the address: what the person had filled in on the sheet. Anything invalid is left out."""
    q, found = request.GET, {}
    try:
        amount = Decimal(q.get('amount', '').replace(',', ''))
        if amount.is_finite() and 0 < amount < Decimal('1e13'):
            found['amount'] = amount.quantize(Decimal('0.01'))
    except InvalidOperation:
        pass
    try:
        found['date'] = date.fromisoformat(q.get('date', ''))
    except ValueError:
        pass
    if q.get('description', '').strip():
        found['description'] = q['description'].strip()[:200]
    names = {'account': 'account'} if kind == INCOME else {'from_account': 'from_account', 'to_account': 'to_account'}
    for param, field in names.items():
        raw = q.get(param, '')
        if raw.isascii() and raw.isdigit() and len(raw) < 19:
            account = open_accounts(request.user).filter(pk=int(raw)).first()
            if account:
                found[field] = account.pk
    if kind == INCOME:
        if q.get('currency') in dict(CURRENCY_CHOICES):
            found['currency'] = q['currency']
        if q.get('source_type') in dict(Income.SOURCE_TYPE_CHOICES):
            found['source_type'] = q['source_type']
    return found

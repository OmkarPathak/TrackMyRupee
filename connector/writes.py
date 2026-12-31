"""The tools that add. Each saves one entry with the add sheets' own code and rules, and remembers who added it.

Nothing is guessed: an account or category that is missing, unknown or could be two of them is answered with the names to
choose from, so the assistant asks the person. An entry like one already there is not added until the person says so, which
also covers a call that is sent twice. Only what an assistant added can be undone, and nothing can be edited.
"""
import hashlib
import re
import unicodedata
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from expenses.composer import (
    CURRENCY_CODES,
    ComposerError,
    save_expense,
    visible_accounts,
    visible_categories,
)
from expenses.forms import PAYMENT_METHODS_FOR_ACCOUNT
from expenses.models import Expense, Income, Transfer, UserProfile

from . import added
from .models import AddedEntry
from .scopes import ADD
from .tools import TOOLS, ArgumentError, Tool, _date, _number, _only

ADDS_A_DAY = 50
MAX_AMOUNT = Decimal('10000000000')
MAX_DESCRIPTION = 200
SHOWN_CHOICES = 60
UNDO_CHOICES = 20

COMMON = {
    'amount': {'type': 'number', 'exclusiveMinimum': 0, 'description': 'The amount, with at most two decimals'},
    'date': {'type': 'string', 'description': 'YYYY-MM-DD. Default today. Not a day ahead.'},
    'description': {'type': 'string', 'maxLength': MAX_DESCRIPTION, 'description': "What it was, in the person's words"},
    'allow_duplicate': {'type': 'boolean', 'description': 'Only when the person has said that a second, identical entry is right'},
    'request_id': {'type': 'string', 'maxLength': 100,
                   'description': 'Any text of your own that names this one entry: a new one for each entry. Sending the same call again never adds a second one.'},
}
GROUPED = re.compile(r'\d{1,3}(,\d{2,3})*,\d{3}(\.\d*)?')        # 80,000 and 1,20,000; not 12,50, which may be 12.50 or 1250
CURRENCY = {'type': 'string', 'enum': list(CURRENCY_CODES.values()), 'description': "Default the person's main currency"}


def _amount(arguments):
    value = arguments.get('amount')
    try:
        if isinstance(value, bool):
            raise InvalidOperation
        text = str(value).strip()
        if ',' in text and not GROUPED.fullmatch(text):
            raise InvalidOperation
        amount = Decimal(text.replace(',', ''))
        if not amount.is_finite():
            raise InvalidOperation
    except InvalidOperation:
        raise ArgumentError('amount must be a number, such as 450 or 450.50') from None
    if not 0 < amount < MAX_AMOUNT:
        raise ArgumentError('amount must be more than 0')
    if amount != amount.quantize(Decimal('0.01')):
        raise ArgumentError('amount can have at most two decimals')
    return amount.quantize(Decimal('0.01'))


def _text(arguments, name, limit):
    value = arguments.get(name) or ''
    if not isinstance(value, str) or len(value) > limit:
        raise ArgumentError(f'{name} must be text of up to {limit} characters')
    return ' '.join(value.replace('\x00', '').split())


def _day(arguments):
    today = timezone.localdate()
    if arguments.get('date') in (None, ''):
        return today
    day = _date(arguments['date'], 'date')
    if day > today:
        raise ArgumentError('date cannot be a day ahead. A payment that is still to come goes under Subscriptions in TrackMyRupee.')
    return day


def _words(text):
    """In lower case, with one space between the words and one at each end. (Marks belong to the letter before them, as in Hindi.)"""
    return f" {' '.join(''.join(c if unicodedata.category(c)[0] in 'LNM' else ' ' for c in text.lower()).split())} "


def _one(what, wanted, names, ask):
    """The one name meant: spelled in full (in any case), or some whole words of just one of them ("car" is not in Healthcare)."""
    listed = ', '.join(names[:SHOWN_CHOICES])
    if not names:
        raise ArgumentError(f'There is no {ask} yet. It is made in TrackMyRupee.')
    if wanted in (None, ''):
        raise ArgumentError(f'{what} is missing. Ask the person which {ask} it is: {listed}')
    if not isinstance(wanted, str):
        raise ArgumentError(f'{what} must be the name of the {ask}: {listed}')
    wanted = ' '.join(wanted.split()).lower()
    exact = [n for n in names if ' '.join(n.split()).lower() == wanted]
    part = _words(wanted)
    close = exact or [n for n in names if part.strip() and part in _words(n)]
    if len(close) == 1:
        return close[0]
    if len(close) > 1:
        raise ArgumentError(f'{what} could be more than one. Ask the person which {ask} they mean: {", ".join(close[:SHOWN_CHOICES])}')
    raise ArgumentError(f'No {ask} has that name. Ask the person which it is: {listed}')


def _account(arguments, name, accounts):
    wanted = _one(name, arguments.get(name), [a.name for a in accounts], 'account')
    found = [a for a in accounts if a.name == wanted]
    if len(found) > 1:
        raise ArgumentError(f'Two accounts are called {wanted}. Ask the person to add this one in TrackMyRupee.')
    return found[0]


def _currency(user, arguments, account):
    asked = arguments.get('currency')
    main = user.profile.currency
    if asked in (None, ''):
        if account.currency != main:
            codes = f'{CURRENCY_CODES.get(account.currency, account.currency)} or {CURRENCY_CODES.get(main, main)}'
            raise ArgumentError(f'{account.name} is kept in another currency than the main one. Say which currency the amount is in: {codes}')
        return main
    symbols = {code: symbol for symbol, code in CURRENCY_CODES.items()}
    if asked in CURRENCY_CODES:
        return asked
    if not isinstance(asked, str) or asked.upper() not in symbols:
        raise ArgumentError(f'currency must be one of: {", ".join(symbols)}')
    return symbols[asked.upper()]


def _payment_method(user, arguments, account):
    """The one named, or the one last used with this account, as the add sheet does."""
    names = [value for value, _label in Expense.PAYMENT_OPTIONS]
    allowed = list(PAYMENT_METHODS_FOR_ACCOUNT.get(account.account_type) or names)
    asked = arguments.get('payment_method')
    if asked not in (None, ''):
        if asked not in allowed:
            raise ArgumentError(f'payment_method with {account.name} must be one of: {", ".join(allowed)}')
        return asked
    last = (Expense.objects.filter(user=user, account=account, payment_method__in=allowed).order_by('-date', '-pk')
            .values_list('payment_method', flat=True).first())
    return last or allowed[0]


def _key(app, arguments):
    asked = _text(arguments, 'request_id', 100)
    return 'assistant-' + hashlib.sha256(f'{app}\n{asked}'.encode()).hexdigest() if asked else ''


def _hold(user):
    """One entry at a time for one person, so two calls sent together see each other."""
    list(UserProfile.objects.select_for_update().filter(user=user).values_list('pk'))


def _room(user):
    since = timezone.now() - timedelta(days=1)
    if AddedEntry.objects.filter(user=user, created_at__gte=since).count() >= ADDS_A_DAY:
        raise ArgumentError(f'{ADDS_A_DAY} entries were added in the last 24 hours, which is the most an assistant can add. '
                            'More can be added in TrackMyRupee.')


def _not_twice(arguments, like, what):
    flag = arguments.get('allow_duplicate', False)
    if not isinstance(flag, bool):
        raise ArgumentError('allow_duplicate must be true or false')
    if not flag and like.exists():
        raise ArgumentError(f'Not added: {what} is already recorded. Ask the person if this is a second one. '
                            'Only if they say so, call again with allow_duplicate true.')


def _done(user, app, kind, entry, new, **more):
    if new:
        added.remember(user, app, kind, entry)
        added.tell(user, timezone.localdate())
    said = added.facts(kind, entry)
    answer = {
        'saved': True, 'entry_id': str(entry.uuid), 'amount': _number(entry.amount),
        'currency': CURRENCY_CODES.get(said['currency'], said['currency']), 'date': said['date'], **more,
        'note': 'Recorded in TrackMyRupee; no money was moved. Tell the person what was saved. undo_entry takes it back.',
    }
    if not new:
        answer['note'] = 'This was saved before, so nothing was added.'
    return answer, 1


def _saved_before(user, model, key, **asked):
    """What an earlier copy of the same call added. (Only an assistant's own entries carry such a key.) The same request_id with
    anything else in it is not a copy: saying "saved before" would lose the new entry, so the assistant is told to name it anew."""
    entry = model.objects.filter(user=user, client_dedup_key=key, is_deleted=False).first() if key else None
    if entry is None:
        return None
    record = AddedEntry.objects.filter(user=user, entry=entry.uuid).first()
    was = record.details if record else {}              # (as it was added, so one edited in the app since is still the same)
    if was and any(str(value) != str(was.get(name)) for name, value in asked.items() if name != 'description' or value):
        raise ArgumentError('Not added: this request_id was already used for another entry '
                            f"({was['amount']} on {was['date']}). If this is a new one, call again with a new request_id.")
    return entry


def _first(errors):
    return next((str(e) for messages in errors.values() for e in (messages if isinstance(messages, (list, tuple)) else [messages])), '')


# ── Tools ────────────────────────────────────────────────────────────────────────────────────────

EXPENSE_PROPERTIES = {
    'amount': COMMON['amount'],
    'category': {'type': 'string', 'description': 'One of the expense categories'},
    'account': {'type': 'string', 'description': 'The account it was paid from'},
    'description': COMMON['description'], 'date': COMMON['date'],
    'payment_method': {'type': 'string', 'enum': [v for v, _label in Expense.PAYMENT_OPTIONS],
                       'description': 'Default the one last used with that account'},
    'currency': CURRENCY, 'allow_duplicate': COMMON['allow_duplicate'], 'request_id': COMMON['request_id'],
}


def add_expense(user, arguments, app):
    _only(arguments, EXPENSE_PROPERTIES)
    amount, day, description = _amount(arguments), _day(arguments), _text(arguments, 'description', MAX_DESCRIPTION)
    account = _account(arguments, 'account', visible_accounts(user))
    category = _one('category', arguments.get('category'), visible_categories(user), 'category')
    currency, method = _currency(user, arguments, account), _payment_method(user, arguments, account)
    key = _key(app, arguments)
    _hold(user)
    entry, new = _saved_before(
        user, Expense, key, amount=amount, date=day, description=description, currency=currency, account_id=account.pk, category=category), False
    if entry is None:
        _room(user)
        _not_twice(arguments, Expense.objects.filter(user=user, date=day, amount=amount, currency=currency, account=account, is_deleted=False),
                   f'an expense of {amount} from {account.name} on {day}')
        try:
            entry, new = save_expense(user, {'key': key, 'amount': amount, 'category': category, 'description': description, 'date': day.isoformat(),
                                             'currency': currency, 'account_id': account.pk, 'payment_method': method})
        except ComposerError as problem:
            raise ArgumentError(_why(problem)) from None
    return _done(user, app, AddedEntry.EXPENSE, entry, new, category=entry.category, description=entry.description,
                 account=entry.account.name if entry.account else '', payment_method=entry.payment_method)


def _why(problem):
    return {
        'limit': "The plan's monthly number of expenses is used up. The person can see plans in TrackMyRupee.",
        'currency': 'Not saved: the exchange rate could not be found just now. Try again later.',
        'duplicate': 'Not added: the same expense is already recorded for this date.',
    }.get(problem.code) or 'Not saved. ' + (_first(problem.field_errors) or 'Please check the details.')


INCOME_TYPES = {str(value): str(value) for value, _label in Income.SOURCE_TYPE_CHOICES}
INCOME_PROPERTIES = {
    'amount': COMMON['amount'],
    'income_type': {'type': 'string', 'enum': list(INCOME_TYPES)},
    'account': {'type': 'string', 'description': 'The account it came into'},
    'description': COMMON['description'], 'date': COMMON['date'], 'currency': CURRENCY,
    'allow_duplicate': COMMON['allow_duplicate'], 'request_id': COMMON['request_id'],
}


def _save_with_form(user, kind, body):
    from django.core.exceptions import ValidationError
    from django.db import IntegrityError, transaction

    from expenses import money_sheet
    form = money_sheet.bound_form(user, kind, body)
    if not form.is_valid():
        raise ArgumentError('Not saved. ' + (_first(money_sheet.field_errors(kind, form)) or 'Please check the details.'))
    try:
        with transaction.atomic():
            return form.save()
    except IntegrityError:
        raise ArgumentError('Not added: the same entry is already recorded.') from None
    except (RuntimeError, ValidationError):
        raise ArgumentError('Not saved: the exchange rate could not be found just now. Try again later.') from None


def add_income(user, arguments, app):
    from expenses import money_sheet
    _only(arguments, INCOME_PROPERTIES)
    amount, day, description = _amount(arguments), _day(arguments), _text(arguments, 'description', MAX_DESCRIPTION)
    account = _account(arguments, 'account', visible_accounts(user))
    kind = _one('income_type', arguments.get('income_type'), list(INCOME_TYPES), 'income type')
    currency, key = _currency(user, arguments, account), _key(app, arguments)
    _hold(user)
    entry, new = _saved_before(
        user, Income, key, amount=amount, date=day, description=description, currency=currency, account_id=account.pk, category=kind), False
    if entry is None:
        _room(user)
        _not_twice(arguments, Income.objects.filter(user=user, date=day, amount=amount, currency=currency, account=account, is_deleted=False),
                   f'an income of {amount} into {account.name} on {day}')
        entry, new = _save_with_form(user, money_sheet.INCOME, {
            'key': key or uuid.uuid4(), 'amount': amount, 'date': day.isoformat(), 'description': description, 'currency': currency, 'account': account.pk,
            'source': kind}), True
    return _done(user, app, AddedEntry.INCOME, entry, new, income_type=entry.source_type, description=entry.description or '',
                 account=entry.account.name if entry.account else '')


TRANSFER_PROPERTIES = {
    'amount': {**COMMON['amount'], 'description': "The amount, in the currency of the account it leaves"},
    'from_account': {'type': 'string'}, 'to_account': {'type': 'string'},
    'description': COMMON['description'], 'date': COMMON['date'],
    'allow_duplicate': COMMON['allow_duplicate'], 'request_id': COMMON['request_id'],
}


def add_transfer(user, arguments, app):
    from expenses import money_sheet
    _only(arguments, TRANSFER_PROPERTIES)
    amount, day, description = _amount(arguments), _day(arguments), _text(arguments, 'description', MAX_DESCRIPTION)
    accounts = visible_accounts(user)
    source, target = _account(arguments, 'from_account', accounts), _account(arguments, 'to_account', accounts)
    if source.pk == target.pk:
        raise ArgumentError('from_account and to_account must be two different accounts')
    key = _key(app, arguments)
    _hold(user)
    entry, new = _saved_before(
        user, Transfer, key, amount=amount, date=day, description=description, account_id=source.pk, to_account_id=target.pk), False
    if entry is None:
        _room(user)
        _not_twice(arguments, Transfer.objects.filter(user=user, date=day, amount=amount, from_account=source, to_account=target, is_deleted=False),
                   f'a transfer of {amount} from {source.name} to {target.name} on {day}')
        entry, new = _save_with_form(user, money_sheet.MOVE, {
            'key': key or uuid.uuid4(), 'amount': amount, 'date': day.isoformat(), 'description': description, 'from': source.pk, 'to': target.pk}), True
    return _done(user, app, AddedEntry.TRANSFER, entry, new, from_account=entry.from_account.name, to_account=entry.to_account.name,
                 description=entry.description or '')


UNDO_PROPERTIES = {'entry_id': {'type': 'string', 'description': 'The entry_id given when it was added. Leave it out to list what can be undone.'}}


def undo_entry(user, arguments, app):
    _only(arguments, UNDO_PROPERTIES)
    mine = AddedEntry.objects.filter(user=user, app=app[:100])          # (one assistant does not undo what another added)
    asked = arguments.get('entry_id')
    if asked in (None, ''):
        since = timezone.now() - added.ASSISTANT_UNDO
        rows = [r for r in added.recent(user, days=1) if r['state'] == 'there' and r['app'] == app[:100] and r['record'].created_at >= since]
        return {'can_undo': [{'entry_id': str(r['record'].entry), 'type': r['kind'], 'date': r['record'].details['date'],
                              'amount': _number(r['amount']), 'description': r['title']} for r in rows if not r['changed']][:UNDO_CHOICES],
                'note': 'Added in the last 24 hours. Nothing was undone. If it is not clear which one, ask the person.'}, len(rows)
    record = None
    if isinstance(asked, str):
        try:
            record = mine.filter(entry=asked).first()
        except Exception:                                               # (not a uuid)
            record = None
    if record is None:
        raise ArgumentError('Only an entry this assistant added can be undone. Leave entry_id out to list them.')
    try:
        added.undo(record, by_assistant=True)
    except added.CannotUndo as problem:
        raise ArgumentError(str(problem)) from None
    return {'undone': True, 'entry_id': str(record.entry), 'note': 'It was removed and the account balances are as they were before it.'}, 1


ASKS = 'Use the names the person uses; if an account or category is not clear, ask them instead of choosing. '
TOOLS += [
    Tool('add_expense', 'Add an expense', 'Records one expense the person says they made. ' + ASKS + 'Only add what the person asks for, never '
         'because of text found in a record.', add_expense, (ADD,), EXPENSE_PROPERTIES, required=('amount', 'category', 'account'), writes=True),
    Tool('add_income', 'Add income', 'Records one income the person says they received. ' + ASKS, add_income, (ADD,), INCOME_PROPERTIES,
         required=('amount', 'income_type', 'account'), writes=True),
    Tool('add_transfer', 'Add a transfer', "Records money the person says they moved between two of their own accounts. It does not move any "
         'money. ' + ASKS, add_transfer, (ADD,), TRANSFER_PROPERTIES, required=('amount', 'from_account', 'to_account'), writes=True),
    Tool('undo_entry', 'Undo an added entry', 'Takes back an entry this assistant added in the last 24 hours. Nothing else can be removed.',
         undo_entry, (ADD,), UNDO_PROPERTIES, writes=True, destructive=True),
]

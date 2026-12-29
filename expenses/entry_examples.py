"""The example in the empty box of the Add expense, Add income and Move Money sheets, written with the person's own accounts.

Each function gives the wordings to choose from, longest first: the sheet shows the first that fits its box (entry_line.js).
An account is only named by a word the reader (parser.py, money_parser.py) understands as that account and no other.
"""
import re

from django.utils.translation import gettext as _

from . import parser
from .money_parser import parse_income, parse_move
from .parser import parse_expense_nl

LONGEST = 10                # letters of an account's name that still fit in a phone's box
_SAID = {'petrol', 'salary', 'yesterday'}     # already in the example


def _called(account, accounts, reads_as):
    """One word that is enough to say this account ("icici" for "ICICI Savings 2041"), or None."""
    words = re.findall(r'(?:[^\W\d_]|[\u0900-\u0963])+', account['name'].lower())
    for word in (['cash'] if account['type'] == 'CASH_WALLET' else []) + words:
        if 3 <= len(word) <= LONGEST and word not in parser._ACCOUNT_GENERIC and word not in parser._SHOP_WORDS | _SAID and reads_as(word):
            return word
    return None


def _first(accounts, account_id):
    """That account, then the others."""
    return sorted(accounts, key=lambda a: a['id'] != account_id)


def expense_examples(accounts, start_id):
    def text(word):
        return _('petrol 500 %(account)s') % {'account': word}

    for account in _first(accounts, start_id)[:3]:
        def right(word, account=account):
            read = parse_expense_nl(text(word), account_info=accounts)
            return bool(read) and str(read.get('account_id')) == str(account['id']) and word not in (read.get('description') or '').lower()
        word = _called(account, accounts, right)
        if word:
            break
    else:
        word = None
    return [_('e.g. %(example)s') % {'example': text(word) if word else _('petrol 500 yesterday')},
            _('e.g. %(example)s') % {'example': _('petrol 500')}, _('petrol 500')]


def income_examples(accounts, start_id):
    def text(word):
        return _('salary 85000 %(account)s') % {'account': word}

    for account in _first(accounts, start_id)[:3]:
        word = _called(account, accounts, lambda w, a=account: (parse_income(text(w), accounts) or {}).get('account_id') == a['id'])
        if word:
            break
    else:
        word = None
    return [_('e.g. %(example)s') % {'example': text(word) if word else _('salary 85000 yesterday')},
            _('e.g. %(example)s') % {'example': _('salary 85000')}, _('salary 85000')]


def move_examples(accounts, from_id, to_id):
    """``to_id``: where money was last moved to; without one, cash (the usual withdrawal) or any other account."""
    def text(a, b):
        return _('2000 %(from)s to %(to)s') % {'from': a, 'to': b}

    def called(account, side):
        def right(word):
            read = parse_move(f'2000 {side} {word}', accounts) or {}
            return read.get(f'{side}_id') == account['id']
        return _called(account, accounts, right)

    out = next(((a, w) for a in _first(accounts, from_id)[:3] if (w := called(a, 'from'))), None)
    if out:
        rest = [a for a in accounts if a is not out[0]]
        rest.sort(key=lambda a: (a['id'] != to_id, a['type'] != 'CASH_WALLET'))
        into = next(((a, w) for a in rest[:4] if (w := called(a, 'to'))), None)
        if into:
            read = parse_move(text(out[1], into[1]), accounts)
            if read['from_id'] == out[0]['id'] and read['to_id'] == into[0]['id'] and not read['check']:
                short = _('2000 to %(to)s') % {'to': into[1]}
                return [_('e.g. %(example)s') % {'example': text(out[1], into[1])}, _('e.g. %(example)s') % {'example': short}, short]
    return [_('e.g. %(example)s') % {'example': _('2000 to cash')}, _('2000 to cash')]

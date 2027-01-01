"""Reads one typed, spoken or pasted line about money that came in ("salary 85000") or moved between the person's own accounts
("2000 hdfc to cash"). A dry run like parser.py, whose amounts, dates and account names it shares: it never touches the database.

What is not certain is listed in ``check`` for the sheet to ask about, rather than guessed at silently; ``options`` holds what it could be.
"""
import re

from django.utils import timezone

from . import parser as p
from .investing import is_investment_type

_L, _R = p._L, p._R


def _any(words):
    return '(?:' + '|'.join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + ')'


def _word(words, plural=False):
    return re.compile(_L + _any(words) + ('(?:s|es)?' if plural else '') + _R, re.IGNORECASE)


# ── Money that came in ──────────────────────────────────────────────────────────
# Looked at in this order: "flipkart refund" is a refund, "fd interest" is not a salary for having come from a bank.
_SOURCES = [(name, _word(words, plural=True)) for name, words in (
    ('Refund / Reimbursement', ['refund', 'refunded', 'reimbursement', 'reimbursed', 'reimburse', 'returned', 'paid back', 'paid me back', 'gave back', 'payback',
                                'udhar', 'udhaar', 'wapas', 'vapas', 'split', 'settled up', 'वापस', 'परत', 'रिफंड', 'उधार']),
    ('Cashback & Rewards', ['cashback', 'cash back', 'reward', 'scratch card', 'referral', 'loyalty', 'voucher', 'कैशबैक', 'कॅशबॅक']),
    ('Investment Returns', ['dividend', 'interest', 'maturity', 'matured', 'redemption', 'redeemed', 'capital gain', 'profit booked', 'mutual fund', 'stock', 'share',
                            'fd', 'fixed deposit', 'rd', 'ppf', 'bond', 'byaj', 'vyaj', 'ब्याज', 'व्याज', 'लाभांश']),
    ('Rental Income', ['rent', 'rental', 'tenant', 'kiraya', 'bhada', 'किराया', 'भाडे', 'भाडं']),
    ('Salary', ['salary', 'sal', 'wage', 'stipend', 'paycheck', 'pay cheque', 'payslip', 'payroll', 'bonus', 'pension', 'tankhwah', 'pagar', 'pagaar',
                'वेतन', 'सैलरी', 'तनख्वाह', 'पगार', 'बोनस', 'पेंशन', 'पेन्शन']),
    ('Freelance / Consulting', ['freelance', 'freelancing', 'consulting', 'consultancy', 'consultation', 'client', 'gig', 'upwork', 'fiverr', 'invoice', 'retainer',
                                'logo design', 'website', 'web design', 'commission', 'tuition fee', 'tuition', 'फ्रीलांस']),
    ('Business', ['business', 'sale', 'shop', 'dukan', 'dukaan', 'customer', 'order payment', 'gst refund', 'व्यापार', 'व्यवसाय', 'दुकान', 'धंदा', 'बिक्री']),
    ('Other', ['gift', 'gifted', 'shagun', 'eidi', 'pocket money', 'lottery', 'prize', 'won', 'scholarship', 'sold', 'olx', 'quikr', 'insurance claim', 'गिफ्ट', 'भेंट', 'शगुन']),
)]
_REPEATS = [(code, re.compile(_L + '(?:' + words + ')' + _R, re.IGNORECASE)) for code, words in (
    ('BIWEEKLY', r'every (?:2|two) weeks|every other week|fortnightly'),
    ('BIMONTHLY', r'every (?:2|two) months|every other month'),
    ('QUARTERLY', r'every (?:3|three) months|every quarter|repeats? quarterly'),
    ('SEMIANNUALLY', r'every (?:6|six) months'),
    ('DAILY', r'every ?day|repeats? daily|har din|roz|रोज|हर दिन'),
    ('WEEKLY', r'every week|repeats? weekly|har hafte|हर हफ्ते|दर आठवड्याला'),
    ('MONTHLY', r'every month|each month|repeats? monthly|har mahine|har month|हर महीने|दर महिन्याला'),
    ('YEARLY', r'every year|each year|repeats? yearly|har saal|हर साल|दर वर्षी'),
)]
_CAME_IN = re.compile(
    r'^(?:(?:i|we)\s+)?(?:(?:have|had|just)\s+)*(?:(?:got|get|received|recieved|receive|earned|earn|made|credited|income|mila|mili|mile|aaya|aayi|aaye|मिला|मिली|मिले|आया|आयी|मिळाले|आले)' + _R + r'\s*)?'
    r'(?:(?:for|of|as)\s+)?(?:(?:a|an|some|the|my)\s+)?', re.IGNORECASE)
_CAME_IN_END = re.compile(
    r'\s+(?:received|recieved|credited|came in|came|aaya|aayi|aaye|aai|mila|mili|mile|hua|ka|ki|ke|मिला|मिली|मिले|आया|आयी|आई|मिळाले|मिळाला|आला|आली|आले)$', re.IGNORECASE)
_IN_CASH = re.compile(_L + r'(?:in\s+|by\s+)?(?:cash|नकद|रोख|कैश)(?:\s+(?:me|mein|में|मध्ये))?' + _R + r'(?!\s*back)', re.IGNORECASE)
_INTO = r'(?:in|into|to|se|me|mein|में|मध्ये)'


def _tidy(text):
    return re.sub(r'\s+', ' ', re.sub(r'\x00+', ' ', text)).strip(' \t,.;:-=/+>→')


_SHORT = re.compile(_L + r'(?:sip|fd|rd|ppf|epf|pf|nps|emi|atm|gst|mf)' + _R, re.IGNORECASE)


def _capital(text):
    return _SHORT.sub(lambda m: m.group().upper(), text[:1].upper() + text[1:])


def _blank(text, spans):
    chars = list(text)
    for start, end in spans:
        chars[start:end] = '\x00' * (end - start)
    return ''.join(chars)


def _start(text):
    """What both kinds begin with: date, amount and currency. Returns (text, spans, result so far)."""
    today = timezone.localdate()
    text = p.spoken_names(text).translate(p._DEVANAGARI_DIGITS)
    found, span = p._extract_date(text, today)
    spans = [span] if span else []
    spans.extend(m.span() for m in p._TIME_RE.finditer(p._mask(text, spans)))
    amount, currency, span, sure = p._extract_amount(p._mask(text, spans), litres=False)
    if span:
        only = re.compile(r'\s*/[-=]').match(text, span[1])
        spans.append((span[0], only.end() if only else span[1]))
    result = {
        'amount': str(amount) if amount else None, 'currency': currency, 'date': (found or today).isoformat(), 'date_found': bool(found),
        'options': {}, 'check': [] if amount is not None and sure != 'low' else ['amount'],
    }
    return text, spans, result


def _of_type(accounts, *types):
    return [a for a in accounts if a.get('type') in types]


def _only(accounts):
    """(the account, whether it is certain) of the kind that was meant: with several of them it is a question."""
    return (accounts[0]['id'], len(accounts) == 1) if accounts else (None, False)


def parse_income(text, accounts, history=None):
    """``accounts``: [{'id', 'name', 'type'}]. ``history``: {description in small letters: the source it was saved with before}."""
    if not text or not text.strip():
        return None
    text = p.spoken_names(text).translate(p._DEVANAGARI_DIGITS)
    message = p._read_message(text) if re.search(r'credited|debited|received', text, re.IGNORECASE) else None
    came_in = True
    if message:
        came_in = bool(re.search(r'credited|received|deposited', text, re.IGNORECASE)) and not re.search(r'debited|spent|sent', text, re.IGNORECASE)
        text = message[1]
    text, spans, result = _start(text)
    if not came_in and 'amount' not in result['check']:
        result['check'].append('amount')              # money that went out

    repeats = None
    for code, rx in _REPEATS:
        m = rx.search(p._mask(text, spans))
        if m:
            repeats = code
            spans.append(m.span())
            break

    left = p._mask(text, spans)
    source, word = next(((name, m.group()) for name, rx in _SOURCES if (m := rx.search(left))), (None, ''))
    # "dividend from hdfc" says who paid it, "salary in hdfc" where it went
    payer = [m.span() for m in re.finditer(_L + r'(?:from|by|of|via)\s+[^\s\x00]+', left, re.IGNORECASE)]
    look = p._mask(left, payer)
    if re.search(_L + r'(?:credit\s*card|card|cc)' + _R, look, re.IGNORECASE):
        method = 'Credit Card'
    elif source in ('Refund / Reimbursement', 'Cashback & Rewards'):
        method = None                                 # these can go back to a card as well as to a bank account
    else:
        method = 'NetBanking'
    if message:                                       # (a bank message names its own bank first: not as the payer)
        look = left
    account, found, sure = p._match_account(look, accounts, method)
    account_id = account['id'] if account else None
    unsure_account = sure == 'low'
    cash = _IN_CASH.search(look)
    if found:
        for start, end in found:
            into = re.compile(_L + _INTO + r'\s+(?:my\s+|the\s+)?$', re.IGNORECASE).search(text[:start])
            after = re.compile(r'\s+(?:me|mein|में|मध्ये|card|credit card)' + _R, re.IGNORECASE).match(text, end)
            spans.append((into.start() if into else start, after.end() if after else end))
    elif cash:
        account_id, certain = _only(_of_type(accounts, 'CASH_WALLET'))
        unsure_account = bool(account_id) and not certain
        spans.append(cash.span())
    wallets = p._PAYMENT_PHRASES['UPI'][1:] if source in ('Refund / Reimbursement', 'Cashback & Rewards') else ()      # ("phonepe cashback": who gave it)
    spans.extend(m.span() for m in p._PAYMENT_RE.finditer(p._mask(left, payer)) if m.group('p').lower() not in wallets)

    description = _tidy(_blank(text, spans))
    description = _CAME_IN.sub('', description)
    description = re.sub(r'(?<=\S)\s+(?:credited|received|recieved)' + _R, '', description, flags=re.IGNORECASE)
    for _i in range(2):
        description = _CAME_IN_END.sub('', description)
    description = _tidy(re.sub(r'\s+(?:in|into|to|on|via|by|at|of|account)$', '', description, flags=re.IGNORECASE))
    if message:
        who = re.search(r'(?:\bfrom\s+(?:vpa\s+)?|\bby\s+(?!neft|imps|upi|rtgs|transfer|rs|inr|₹))([A-Za-z][\w&.\' -]*?)(?:@\w+)?(?=\s*(?:\.(?:\s|$)|,|;|\(|\bon\b|\bref|\bupi|\bavl|\bvia|\bto\b|\x00|$))',
                        re.sub(r'\s+', ' ', _blank(text, spans)), re.IGNORECASE)
        who = who.group(1).strip() if who else ''
        description = (who.capitalize() if who.isupper() or who.islower() else who) or word
    past = (history or {}).get(description.lower())
    if past:
        source = past                                 # what they chose for the same words last time
    result.update(description=_capital(description), source=source, account_id=account_id, repeats=repeats)
    if not source:
        result['check'].append('source')
    if unsure_account:
        result['check'].append('account')
        named = _of_type(accounts, 'CASH_WALLET') if cash and not found else next((m[1] for m in _mentions(look, 0, accounts)), [])
        result['options']['account'] = [a['id'] for a in named]
    return result


# ── Money that moved ────────────────────────────────────────────────────────────
_BEFORE = {**dict.fromkeys(['from', 'out of', 'via', 'using'], 'from'), **dict.fromkeys(['to', 'into', 'in', 'towards', 'for', '→', '->', '=>', '>'], 'to')}
_AFTER = {**dict.fromkeys(['se', 'से', 'madhun', 'मधून', 'हून'], 'from'), **dict.fromkeys(['ko', 'me', 'mein', 'mai', 'में', 'को', 'मध्ये', 'ला'], 'to')}
_MARK_RE = re.compile(r'(?P<sign>→|->|=>|>)|' + _L + '(?P<word>' + _any([w for w in (*_BEFORE, *_AFTER) if w[0].isalpha() or ord(w[0]) > 0x900 and w != '→']) + ')' + _R, re.IGNORECASE)
_OUT_RE = _word(['withdraw', 'withdrew', 'withdrawn', 'withdrawal', 'atm', 'took out', 'nikala', 'nikale', 'nikali', 'निकाला', 'निकाले', 'काढले', 'एटीएम'])
_IN_RE = _word(['deposit', 'deposited', 'jama', 'जमा'])
_BILL_RE = re.compile(_L + r'(?:credit\s*card|card|cc)\s*(?:bill|due|dues|payment|statement)' + _R + '|' + _L + r'(?:bill|dues)' + _R, re.IGNORECASE)
_INVEST_RE = _word(['sip', 'invest', 'invested', 'investment', 'mutual fund', 'mf', 'निवेश', 'गुंतवणूक'], plural=True)
_KINDS = (
    (re.compile(_L + r'(?:credit\s*card|cc|card)' + _R, re.IGNORECASE), ('CREDIT_CARD',)),
    (re.compile(_L + r'(?:cash(?:\s+wallet)?|wallet|नकद|रोख|कैश)' + _R, re.IGNORECASE), ('CASH_WALLET',)),
    (re.compile(_L + r'(?:savings(?:\s+(?:account|a/c))?|saving\s+(?:account|a/c))' + _R, re.IGNORECASE), ('SAVINGS_ACCOUNT',)),
    (re.compile(_L + r'(?:ppf|pf|epf|nps|fd|rd)' + _R, re.IGNORECASE), ()),
)
_MOVE_WORDS = re.compile(
    _L + r'(?:(?:i|we)\s+)?(?:took out|move|moved|moving|transfer|transferred|transfered|xfer|send|sent|shift|shifted|put|pay|paid|add|added|withdraw|withdrew|withdrawn|withdrawal|atm|deposit|'
    r'deposited|jama|nikala|nikale|nikali|kiya|kiye|bheja|bheje|dala|dale|money|my|the|account|a/c|bank|जमा|निकाला|निकाले|काढले|भेजा|भेजे|किया|किए|डाले|टाकले|केले|एटीएम)' + _R, re.IGNORECASE)


def _mentions(part, start, accounts):
    """Every account named in one part of the text: [(position, [accounts it can be], spans)]."""
    out, left = [], part
    method = 'Credit Card' if _KINDS[0][0].search(part) else None
    for _i in range(3):
        account, spans, sure = p._match_account(left, accounts, method)
        if not account:
            break
        level = [account]
        if sure == 'low':
            words = [left[a:b].lower().split()[0] for a, b in spans]
            level = [a for a in accounts if all(re.search(_L + re.escape(w) + _R, a['name'], re.IGNORECASE) for w in words)] or level
        out.append((start + spans[0][0], level, [(start + a, start + b) for a, b in spans]))
        left = p._mask(left, spans)
    for rx, types in _KINDS:
        m = rx.search(left)
        if m and types:
            named = _of_type(accounts, *types)
            if named:
                out.append((start + m.start(), named, [(start + m.start(), start + m.end())]))
                left = p._mask(left, [m.span()])
    # "hdfc card", "sbi savings": the kind narrows the name down, it is not a second account
    merged = []
    for item in sorted(out, key=lambda o: o[0]):
        both = [a for a in item[1] if merged and a in merged[-1][1]]
        if both:
            merged[-1] = (merged[-1][0], both, merged[-1][2] + item[2])
        else:
            merged.append(item)
    return merged


def parse_move(text, accounts):
    """``accounts``: [{'id', 'name', 'type'}]. The side that was not said is left empty: the sheet asks for it or offers the usual one."""
    if not text or not text.strip():
        return None
    text, spans, result = _start(text)
    left = p._mask(text, spans)

    # An account's full name first: "Trip to Goa" has a "to" of its own
    found = {'from': None, 'to': None}
    named, taken = [], left
    for a in sorted(accounts, key=lambda a: -len(a['name'])):
        m = re.search(_L + re.escape(a['name']) + _R, taken, re.IGNORECASE)
        if m:
            named.append((m.start(), [a], [m.span()]))
            taken = p._mask(taken, [m.span()])

    others = [a for a in accounts if not any(a is n[1][0] for n in named)]
    marks = [(m.start(), m.end(), (m.group('sign') or m.group('word')).lower()) for m in _MARK_RE.finditer(taken)]
    edges = [0, *[x for start, end, _w in marks for x in (start, end)], len(taken)]
    parts = [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2)]
    loose = []
    for i, (start, end) in enumerate(parts):
        here = [n for n in named if start <= n[0] < end] + _mentions(taken[start:end], start, others)
        here.sort(key=lambda n: n[0])
        if not here:
            continue
        before = _BEFORE.get(marks[i - 1][2]) if i else None
        after = _AFTER.get(marks[i][2]) if i < len(marks) else None
        for n, mention in enumerate(here):                   # ("to" goes with the name after it, "me" with the one before it)
            role = (before if n == 0 else None) or (after if n == len(here) - 1 else None)
            if role and not found[role]:
                found[role] = mention
            else:
                loose.append(mention)
    taking_out, putting_in = _OUT_RE.search(left), _IN_RE.search(left)
    bill, invest = _BILL_RE.search(left), _INVEST_RE.search(left)
    cash = _of_type(accounts, 'CASH_WALLET')

    def is_cash(mention):
        return all(a['type'] == 'CASH_WALLET' for a in mention[1])
    if taking_out and found['to'] and not found['from'] and not is_cash(found['to']):
        found['from'], found['to'] = found['to'], None       # "withdrew 5000 in sbi"
    for mention in loose:                                    # said without from or to
        if found['from'] and found['to']:
            break
        if taking_out:
            side = 'to' if is_cash(mention) else 'from'
        elif putting_in:
            side = 'from' if is_cash(mention) else 'to'
        elif bill:
            side = 'to' if any(a['type'] == 'CREDIT_CARD' for a in mention[1]) else 'from'
        elif found['to'] or (len(loose) > 1 and not found['from']):
            side = 'from'
        else:
            side = 'to'                                      # "5000 groww": where it goes
        if not found[side]:
            found[side] = mention
        elif not found['to' if side == 'from' else 'from']:
            found['to' if side == 'from' else 'from'] = mention
    guess = {'from': None, 'to': None}
    if taking_out and not found['to']:
        guess['to'] = cash
    if putting_in and not found['from']:
        guess['from'] = cash
    if bill and not found['to']:
        guess['to'] = _of_type(accounts, 'CREDIT_CARD')
    if invest and not found['to'] and not guess['to']:
        guess['to'] = [a for a in accounts if is_investment_type(a.get('type') or '')]

    options = {side: list(found[side][1]) if found[side] else (guess[side] or []) for side in found}
    # money is moved out of a bank account rather than a card of the same name, and never into the account it came from
    banks = [a for a in options['from'] if a['type'] != 'CREDIT_CARD']
    if len(options['from']) > 1 and banks:
        options['from'] = banks
    if putting_in and len(options['to']) > 1:
        options['to'] = [a for a in options['to'] if a['type'] != 'CREDIT_CARD'] or options['to']
    if bill and len(options['to']) > 1:
        options['to'] = _of_type(options['to'], 'CREDIT_CARD') or options['to']
    for one, other in (('from', 'to'), ('to', 'from')):
        if len(options[one]) == 1:
            options[other] = [a for a in options[other] if a is not options[one][0]]
    for side in ('from', 'to'):
        choices = options[side]
        result[f'{side}_id'] = choices[0]['id'] if len(choices) == 1 else None
        if len(choices) > 1 or (found[side] and not choices):
            result['check'].append(side)
            result['options'][side] = [a['id'] for a in choices]

    for mention in found.values():
        if mention:
            spans.extend(mention[2])
    spans.extend(m.span() for m in p._PAYMENT_RE.finditer(left) if m.group('p').lower() not in ('cash', 'credit card'))
    spans.extend((start, end) for start, end, _w in marks)
    note = _MOVE_WORDS.sub(' ', _blank(text, spans))
    note = _tidy(note)
    if re.fullmatch(r'(?:' + _KINDS[1][0].pattern + r'|for|of|via|\W)*', note, re.IGNORECASE):
        note = ''
    if note.lower() in ('bill', 'dues', 'payment', 'card bill'):
        note = 'Credit card bill'
    result.update(description=_capital(note), currency_found=bool(result['currency']))
    return result

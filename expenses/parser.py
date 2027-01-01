"""Natural-language expense parser (dry run: never touches the database).

``parse_expense_nl`` turns one typed/spoken line such as ``"swiggy dinner 450 upi"``
into the six composer fields (amount, date, description, category, account,
payment method) plus a currency, each with a confidence level.  Callers supply
pre-fetched context (categories, accounts, learned keyword hints) so the parser
itself stays pure and fast.
"""
import re
import unicodedata
from datetime import date as date_cls
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from finance_tracker.ai_utils import predict_category_ai

# ── Boundaries that also work next to Devanagari (\b does not, matras are not \w) ──
_L = r'(?<![A-Za-z0-9_ऀ-ॿ])'
_R = r'(?![A-Za-z0-9_ऀ-ॿ])'

_DEVANAGARI_DIGITS = str.maketrans('०१२३४५६७८९', '0123456789')

# ── Currency words → the symbol the app stores in Expense.currency ──────────────
CURRENCY_WORDS = {
    '₹': '₹', 'inr': '₹', 'rs.': '₹', 'rs': '₹', 'rupee': '₹', 'rupees': '₹', 'rupaye': '₹',
    'रुपये': '₹', 'रुपए': '₹', 'रु': '₹',
    '$': '$', 'usd': '$', 'dollar': '$', 'dollars': '$', 'bucks': '$',
    '€': '€', 'eur': '€', 'euro': '€', 'euros': '€',
    '£': '£', 'gbp': '£', 'pound': '£', 'pounds': '£',
    '¥': '¥', 'jpy': '¥', 'yen': '¥',
    'a$': 'A$', 'aud': 'A$',
    'c$': 'C$', 'cad': 'C$',
    'chf': 'CHF',
    '元': '元', 'cny': '元', 'yuan': '元', 'rmb': '元',
    '₩': '₩', 'krw': '₩', 'won': '₩',
}
_CUR_RE = '|'.join(re.escape(w) for w in sorted(CURRENCY_WORDS, key=len, reverse=True))

_MULTIPLIERS = {
    'k': 1000, 'thousand': 1000, 'hazaar': 1000, 'hazar': 1000, 'hajar': 1000, 'हजार': 1000, 'हज़ार': 1000,
    'lakh': 100000, 'lakhs': 100000, 'lac': 100000, 'lacs': 100000, 'lak': 100000, 'लाख': 100000,
    'crore': 10000000, 'crores': 10000000, 'cr': 10000000, 'करोड़': 10000000, 'करोड': 10000000,
}
_MULTIPLIERS = {unicodedata.normalize('NFC', word): value for word, value in _MULTIPLIERS.items()}
_MULT_RE = '|'.join(re.escape(w) for w in sorted(_MULTIPLIERS, key=len, reverse=True))

# Expense.amount is DecimalField(max_digits=15, decimal_places=2).
MAX_AMOUNT = Decimal('1e13')

# The whole number or none of it: "2.68xyz" is not 2.
_NUM = r'(?:\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?!\d|\.\d|,\d\d)'
_AMOUNT_RE = re.compile(
    r'(?<![\w.,])(?P<pre>' + _CUR_RE + r')?\s*(?P<num>' + _NUM + r')\s*(?P<mult>' + _MULT_RE + r')?'
    r'\s*(?P<post>' + _CUR_RE + r')?' + _R,
    re.IGNORECASE | re.UNICODE,
)

# "2.68L": lakh, though "2l" can be litres as well (see _extract_amount)
_LAKH_RE = re.compile(
    r'(?<![\w.,])(?P<pre>' + _CUR_RE + r')?\s*(?P<num>' + _NUM + r')\s?(?P<unit>l)(?:\s*(?P<post>' + _CUR_RE + r'))?' + _R,
    re.IGNORECASE | re.UNICODE,
)
_LIQUID_RE = re.compile(
    _L + r'(?:milk|doodh|dudh|water|pani|petrol|diesel|fuel|oil|tel|ghee|juice|coke|cola|pepsi|sprite|soda|beer|wine|paint|curd|dahi|lassi|'
    r'cans?|bottles?|jars?|tank|दूध|पानी|पाणी|तेल|पेट्रोल|डीजल|डीज़ल|डिझेल)' + _R, re.IGNORECASE)

# ── Dates ──────────────────────────────────────────────────────────────────────
_MONTHS = {
    'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
    'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12,
}
_MONTH_RE = (
    r'jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|'
    r'sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?'
)
_YEAR = r'(?:\s*,?\s*(?P<y>20\d\d)|(?P<sep>[-/.]?)(?P<y2>\d{2}))?'       # "27 Dec 2026", "27-Dec-26", "27Dec26"
_DATE_DM_RE = re.compile(
    _L + r'(?P<d>\d{1,2})(?:st|nd|rd|th)?[\s-]*(?:of\s+)?(?P<m>' + _MONTH_RE + r')\.?' + _YEAR + _R, re.IGNORECASE)
_DATE_MD_RE = re.compile(
    _L + r'(?P<m>' + _MONTH_RE + r')\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?'
    r'(?:\s*,?\s*(?P<y>20\d\d))?' + _R, re.IGNORECASE)
_DATE_ISO_RE = re.compile(
    _L + r'(?P<y>\d{4})[/-](?P<m>\d{1,2})[/-](?P<d>\d{1,2})' + _R)
_DATE_SLASH_RE = re.compile(
    _L + r'(?P<d>\d{1,2})[/-](?P<m>\d{1,2})(?:[/-](?P<y>\d{2,4}))?' + _R
    + r'(?!\s*(?:kg|kilo|litre|liter|ltr|l|plate|dozen|cup)' + _R + ')', re.IGNORECASE)            # ("1/2 kg paneer" is no date)
_DATE_DOT_RE = re.compile(_L + r'(?P<d>\d{1,2})\.(?P<m>\d{1,2})\.(?P<y>\d{4}|\d{2})' + _R)

# "kal" means yesterday or tomorrow; an expense is something already spent, so yesterday.
_DATE_WORDS = {
    'day before yesterday': -2, 'yesterday': -1, 'yest': -1, 'yday': -1, 'last night': -1, 'last evening': -1,
    'today': 0, 'this morning': 0, 'this afternoon': 0, 'this evening': 0, 'tonight': 0, 'just now': 0,
    'day after tomorrow': 2, 'tomorrow': 1, 'tmrw': 1, 'last week': -7,
    'parso': -2, 'parson': -2, 'kal': -1, 'aaj': 0,
    'परसों': -2, 'परसो': -2, 'कल': -1, 'आज': 0, 'परवा': -2, 'काल': -1, 'उद्या': 1,
}
_PART_OF_DAY = r'(?:\s+(?:morning|afternoon|evening|night|subah|dopahar|shaam|sham|raat|सुबह|शाम|रात|सकाळी|संध्याकाळी|रात्री)' + _R + ')?'
_DATE_WORD_RE = re.compile(
    _L + '(?P<w>' + '|'.join(re.escape(w) for w in sorted(_DATE_WORDS, key=len, reverse=True)) + ')' + _R + _PART_OF_DAY,
    re.IGNORECASE)
_SMALL_NUMBERS = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'ek': 1, 'do': 2, 'teen': 3, 'char': 4}
_DATE_AGO_RE = re.compile(
    _L + r'(?P<n>\d{1,3}|' + '|'.join(_SMALL_NUMBERS) + r')\s+(?P<u>day|week|din|दिन)s?\s+(?:ago|back|before|earlier|pehle|pahle|पहले)' + _R, re.IGNORECASE)
_WEEKDAYS = {'mon': 0, 'tue': 1, 'wed': 2, 'thu': 3, 'fri': 4, 'sat': 5, 'sun': 6}
_WEEKDAY_RE = re.compile(
    r'(?<!black )(?<!good )(?<!next )' + _L + r'(?:(?P<how>on|last|this)\s+)?'
    r'(?P<w>mon|tue|wed|thu|fri|sat|sun)(?P<full>(?:s|nes|rs|ur)?day)?' + _R + _PART_OF_DAY, re.IGNORECASE)
_DAY_OF_MONTH_RE = re.compile(_L + r'on\s+(?:the\s+)?(?P<d>\d{1,2})(?:st|nd|rd|th)' + _R, re.IGNORECASE)
_TIME_RE = re.compile(_L + r'(?:(?:at|around|by)\s+)?\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)' + _R, re.IGNORECASE)

# ── Payment methods (values match Expense.PAYMENT_OPTIONS exactly) ────────────
_PAYMENT_PHRASES = {
    'UPI': ['upi', 'gpay', 'g pay', 'google pay', 'googlepay', 'phonepe', 'phone pe', 'paytm', 'bhim', 'यूपीआई'],
    'Credit Card': ['credit card', 'creditcard', 'cc', 'क्रेडिट कार्ड'],
    'Debit Card': ['debit card', 'debitcard', 'dc', 'डेबिट कार्ड'],
    'Cash': ['cash', 'कैश', 'नकद', 'रोख'],
    'NetBanking': ['net banking', 'netbanking', 'neft', 'imps', 'rtgs', 'नेट बैंकिंग'],
}
_PAYMENT_LOOKUP = {p: m for m, phrases in _PAYMENT_PHRASES.items() for p in phrases}
_PAYMENT_RE = re.compile(
    _L + '(?P<p>' + '|'.join(re.escape(p) for p in sorted(_PAYMENT_LOOKUP, key=len, reverse=True)) + ')' + _R,
    re.IGNORECASE)
# ("birthday card", "metro card": something bought, not a way to pay)
_BARE_CARD_RE = re.compile(
    r'(?<!birthday )(?<!greeting )(?<!wedding )(?<!invitation )(?<!pan )(?<!sim )(?<!metro )(?<!gift )(?<!memory )(?<!sd )(?<!id )'
    r'(?<!aadhar )(?<!aadhaar )(?<!visiting )(?<!business )(?<!smart )(?<!library )(?<!report )' + _L + r'card' + _R, re.IGNORECASE)

_BANK_TYPES = {'SAVINGS_ACCOUNT', 'SALARY_ACCOUNT', 'CURRENT_ACCOUNT', 'BANK'}

# Words inside account names that say nothing about *which* account.
_ACCOUNT_GENERIC = {
    'account', 'accounts', 'savings', 'saving', 'bank', 'card', 'cards', 'credit', 'debit', 'wallet',
    'current', 'salary', 'loan', 'the', 'and', 'of', 'my', 'pay', 'mutual', 'fund', 'funds', 'investment', 'investments',
}

# Connector words dropped from the description when they touch a recognised token.
_CONNECTORS = {
    'spent', 'paid', 'pay', 'on', 'for', 'at', 'via', 'using', 'by', 'with', 'from', 'in', 'through',
    'liye', 'ko', 'se', 'mein', 'me', 'par', 'ka', 'ki', 'ke',
}

# "I spent 200 on lunch", "bought shoes": only what it was for is kept
_OPENING_RE = re.compile(
    r'^(?:(?:i|we)\s+)?(?:(?:have|had|just)\s+)*(?:(?:spent|paid|bought|purchased|ordered|gave|got|kharida)' + _R + r'\s*)?'
    r'(?:(?:to|for|on)\s+)?(?:(?:a|an|some|the)\s+)?', re.IGNORECASE)
_CLOSING_RE = re.compile(r'\s+(?:dala|dali|diya|diye|liya|liye|kharida|bhara|kharch|kharcha|hua|lage|laga|दिए|दिया|लिया|दिले|घेतले)$', re.IGNORECASE)

_KEYWORD_STOPWORDS = _CONNECTORS | {'a', 'an', 'the', 'and', 'to', 'of', 'my', 'expense'}


def keyword_candidates(text):
    """Lower-cased word tokens (len >= 3, non-numeric) used to look up learned hints."""
    if not text:
        return []
    text = text.translate(_DEVANAGARI_DIGITS).lower()
    seen = []
    for tok in re.findall(r"[^\W\d_]{3,}", text, re.UNICODE):
        if tok not in _KEYWORD_STOPWORDS and tok not in seen:
            seen.append(tok)
    return seen[:12]


def keyword_for_description(description):
    """The single keyword remembered for a description (its first meaningful word)."""
    cands = keyword_candidates(description)
    return cands[0] if cands else ''


def _mask(text, spans):
    chars = list(text)
    for start, end in spans:
        for i in range(start, end):
            chars[i] = ' '
    return ''.join(chars)


def _safe_date(year, month, day):
    try:
        return date_cls(year, month, day)
    except ValueError:
        return None


def _resolve_year(day, month, year, today):
    """Pick a year for a date written without one: this year unless that is far in the future."""
    if year:
        year = int(year)
        if year < 100:
            year += 2000
        return _safe_date(year, month, day)
    candidate = _safe_date(today.year, month, day)
    if candidate and candidate > today + timedelta(days=31):
        candidate = _safe_date(today.year - 1, month, day)
    return candidate


def _extract_date(text, today):
    """Return (date, span) for the first date expression, or (None, None)."""
    m = _DATE_ISO_RE.search(text)
    if m:
        found = _safe_date(int(m.group('y')), int(m.group('m')), int(m.group('d')))
        if found:
            return found, m.span()
    for rx in (_DATE_DM_RE, _DATE_MD_RE):
        m = rx.search(text)
        if m:
            year = m.group('y') or (m.groupdict().get('y2') if rx is _DATE_DM_RE else None)
            found = _resolve_year(int(m.group('d')), _MONTHS[m.group('m')[:3].lower()], year, today)
            if found:
                return found, m.span()
    m = _DATE_DOT_RE.search(text) or _DATE_SLASH_RE.search(text)
    if m:
        day, month = int(m.group('d')), int(m.group('m'))
        if 1 <= day <= 31 and 1 <= month <= 12:
            found = _resolve_year(day, month, m.group('y'), today)
            if found:
                return found, m.span()
    m = _DATE_WORD_RE.search(text)
    if m:
        return today + timedelta(days=_DATE_WORDS[m.group('w').lower()]), m.span()
    m = _DATE_AGO_RE.search(text)
    if m:
        number = m.group('n').lower()
        days = _SMALL_NUMBERS.get(number) or int(number)
        return today - timedelta(days=days * (7 if m.group('u').lower() == 'week' else 1)), m.span()
    m = _DAY_OF_MONTH_RE.search(text)
    if m:                                        # the latest day with that number: "on the 3rd"
        day, year, month = int(m.group('d')), today.year, today.month
        for _i in range(3):
            found = _safe_date(year, month, day)
            if found and found <= today:
                return found, m.span()
            year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    for m in _WEEKDAY_RE.finditer(text):         # the latest one: "on friday", "last friday", "lunch sunday 240"
        if not (m.group('full') or m.group('how')):
            continue                             # ("sun", "sat" and "wed" are words as well)
        back = (today.weekday() - _WEEKDAYS[m.group('w').lower()]) % 7
        if back == 0 and (m.group('how') or '').lower() == 'last':
            back = 7
        return today - timedelta(days=back), m.span()
    return None, None


def _to_decimal(raw, mult):
    try:
        value = Decimal(raw.replace(',', ''))
    except InvalidOperation:
        return None
    if mult:
        value *= _MULTIPLIERS[mult.lower()]
    if value >= MAX_AMOUNT:
        return None  # beyond what an amount field can hold: not a price
    return value.quantize(Decimal('0.01'))


# A number with one of these next to it counts or measures something: it is not the price while there is another number.
_QUANTITY_RE = re.compile(
    r'\s*(?:%|(?:kgs?|kilos?|gms?|grams?|g|ltrs?|litres?|liters?|l|ml|pcs?|pieces?|plates?|packets?|packs?|dozen|cups?|bottles?|'
    r'people|persons?|ppl|pax|friends|kids|nights?|days?|weeks?|months?|years?|yrs?|hrs?|hours?|mins?|minutes?|tickets?|items?|'
    r'kms?|inch(?:es)?|gb|mb|st|nd|rd|th|किलो|लीटर)' + _R + ')', re.IGNORECASE)
# "200+50", "20 x 3"
_SUM_RE = re.compile(r'(?<![\w.,])(?:' + _NUM + r')(?:\s*\+\s*(?:' + _NUM + r'))+' + _R)
_TIMES_RE = re.compile(r'(?<![\w.,])(?P<a>' + _NUM + r')\s*[xX*×]\s*(?P<b>' + _NUM + ')' + _R)
_GLUED_RE = re.compile(r'(?<![^\s])[^\W\d_]{3,}(?P<num>\d{2,6})(?![^\s])')       # "lunch450"
_OTHER_CURRENCY_RE = re.compile(_L + r'(?:aed|dirhams?|sgd|thb|baht|hkd|nzd|myr|idr|lkr|npr|sar|qar|omr|kwd)' + _R, re.IGNORECASE)

_WORD_UNITS = {
    'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12,
    'thirteen': 13, 'fourteen': 14, 'fifteen': 15, 'sixteen': 16, 'seventeen': 17, 'eighteen': 18, 'nineteen': 19, 'twenty': 20,
    'thirty': 30, 'forty': 40, 'fifty': 50, 'sixty': 60, 'seventy': 70, 'eighty': 80, 'ninety': 90,
    'ek': 1, 'do': 2, 'teen': 3, 'char': 4, 'chaar': 4, 'paanch': 5, 'panch': 5, 'chhe': 6, 'saat': 7, 'aath': 8, 'nau': 9, 'das': 10,
    'pandrah': 15, 'bees': 20, 'pachees': 25, 'tees': 30, 'chalis': 40, 'pachas': 50, 'pachaas': 50, 'sattar': 70, 'assi': 80, 'nabbe': 90,
    'dedh': Decimal('1.5'), 'dhai': Decimal('2.5'), 'sadhe': Decimal('0.5'), 'saadhe': Decimal('0.5'),
}
# Spoken Hindi and Marathi: every number to 99 has a word of its own, in order from 1. "/" separates spellings.
_HINDI = ('एक दो तीन चार पांच/पाँच छह/छः/छे सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह/पन्द्रह सोलह सत्रह अठारह/अट्ठारह उन्नीस बीस '
          'इक्कीस बाईस/बाइस तेईस/तेइस चौबीस पच्चीस छब्बीस सत्ताईस/सत्ताइस अट्ठाईस/अठ्ठाईस/अट्ठाइस उनतीस तीस '
          'इकतीस/इकत्तीस बत्तीस तैंतीस/तेंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस '
          'इकतालीस बयालीस/बयालिस तैंतालीस चौवालीस/चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास '
          'इक्यावन बावन तिरपन/तिरेपन चौवन/चौअन पचपन छप्पन सत्तावन अट्ठावन/अठ्ठावन/अठावन उनसठ साठ '
          'इकसठ बासठ तिरसठ/तिरेसठ चौंसठ/चौसठ पैंसठ छियासठ सड़सठ/सरसठ अड़सठ उनहत्तर/उनसत्तर सत्तर '
          'इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर/पिचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी/उन्यासी अस्सी '
          'इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी/सतासी अट्ठासी/अठ्ठासी/अठासी नवासी नब्बे '
          'इक्यानवे/इक्यानबे बानवे/बानबे तिरानवे/तिरानबे चौरानवे/चौरानबे पचानवे/पंचानवे/पचानबे छियानवे/छियानबे सत्तानवे/सत्तानबे अट्ठानवे/अट्ठानबे/अठानवे निन्यानवे/निन्यानबे')
_MARATHI = ('एक दोन तीन चार पाच सहा सात आठ नऊ दहा अकरा बारा तेरा चौदा पंधरा सोळा सतरा अठरा एकोणीस वीस '
            'एकवीस बावीस तेवीस चोवीस पंचवीस सव्वीस सत्तावीस अठ्ठावीस/अठ्ठाविस/अट्ठावीस एकोणतीस तीस '
            'एकतीस बत्तीस तेहतीस चौतीस पस्तीस छत्तीस सदतीस अडतीस एकोणचाळीस चाळीस '
            'एक्केचाळीस बेचाळीस त्रेचाळीस चव्वेचाळीस पंचेचाळीस सेहेचाळीस/शेहेचाळीस सत्तेचाळीस अठ्ठेचाळीस/अट्ठेचाळीस एकोणपन्नास पन्नास '
            'एक्कावन्न बावन्न त्रेपन्न चोपन्न पंचावन्न छप्पन्न सत्तावन्न अठ्ठावन्न/अट्ठावन्न एकोणसाठ साठ '
            'एकसष्ट बासष्ट त्रेसष्ट चौसष्ट पासष्ट सहासष्ट सदुसष्ट अडुसष्ट एकोणसत्तर सत्तर '
            'एक्काहत्तर बाहत्तर त्र्याहत्तर चौऱ्याहत्तर पंच्याहत्तर शहात्तर सत्याहत्तर अठ्ठ्याहत्तर एकोणऐंशी ऐंशी '
            'एक्क्याऐंशी ब्याऐंशी त्र्याऐंशी चौऱ्याऐंशी पंच्याऐंशी शहाऐंशी सत्त्याऐंशी/सत्याऐंशी अठ्ठ्याऐंशी एकोणनव्वद नव्वद '
            'एक्क्याण्णव ब्याण्णव त्र्याण्णव चौऱ्याण्णव पंच्याण्णव शहाण्णव सत्त्याण्णव/सत्याण्णव अठ्ठ्याण्णव नव्व्याण्णव')
_PARTS = {'डेढ़': '1.5', 'ढाई': '2.5', 'दीड': '1.5', 'अडीच': '2.5', 'साढ़े': '0.5', 'साडे': '0.5'}       # (साढ़े तीन: three and a half)


def _spoken_units():
    words = {}
    for numbers in (_HINDI, _MARATHI):
        for value, spellings in enumerate(numbers.split(), 1):
            words.update(dict.fromkeys(spellings.split('/'), value))
    words.update({w: Decimal(v) for w, v in _PARTS.items()})
    words.update({w + 'शे': value * 100 for w, value in list(words.items())})                             # पाचशे, अडीचशे
    return words


_WORD_UNITS.update(_spoken_units())
_WORD_SCALES = {'hundred': 100, 'sau': 100, 'सौ': 100, 'शे': 100, 'शंभर': 100, **{w: v for w, v in _MULTIPLIERS.items() if len(w) > 2}}
_WORD_UNITS, _WORD_SCALES = ({spelling: value for word, value in table.items() for spelling in (word, word.replace('\u093c', ''))}
                             for table in (_WORD_UNITS, _WORD_SCALES))                    # with and without the dot of ज़ and ढ़
_ANY_WORD = '|'.join(re.escape(w) for w in sorted({**_WORD_UNITS, **_WORD_SCALES}, key=len, reverse=True))
_WORD_AMOUNT_RE = re.compile(
    _L + r'(?P<words>(?:a\s+)?(?:' + _ANY_WORD + r')(?:[\s-]+(?:and\s+)?(?:' + _ANY_WORD + r'))*)' + _R
    + r'\s*(?P<post>(?:' + _CUR_RE + ')' + _R + ')?', re.IGNORECASE)


def _amount_in_words(text):
    """(value, currency, span) of "five hundred", "two hundred fifty rupees" or "do sau", or None. Small counts ("two coffees") are not prices."""
    for m in _WORD_AMOUNT_RE.finditer(text):
        total, part = Decimal(0), Decimal(0)
        scaled = False
        for word in re.split(r'[\s-]+', m.group('words').lower()):
            if word in _WORD_SCALES:
                scale, scaled = _WORD_SCALES[word], True
                if scale == 100:
                    part = (part or 1) * 100
                else:
                    total, part = total + (part or 1) * scale, Decimal(0)
            elif word in _WORD_UNITS:
                part += _WORD_UNITS[word]
        value = total + part
        if value < MAX_AMOUNT and (scaled or m.group('post') or value >= 20):
            post = m.group('post')
            return value.quantize(Decimal('0.01')), CURRENCY_WORDS[post.lower()] if post else None, m.span()
    return None


def _extract_amount(text, litres=True):
    """Return (Decimal|None, currency symbol|None, span|None, confidence).

    ``litres``: whether "2l" can be a quantity. Spending has litres; money that came in or moved does not, so there it is always lakh.
    """
    m = _TIMES_RE.search(text)
    if m:
        value = _to_decimal(m.group('a'), None) * _to_decimal(m.group('b'), None)
        if 0 < value < MAX_AMOUNT:
            return value.quantize(Decimal('0.01')), None, m.span(), 'high'
    m = _SUM_RE.search(text)
    if m:
        value = sum(_to_decimal(part.strip(), None) or 0 for part in m.group(0).split('+'))
        if 0 < value < MAX_AMOUNT:
            return value.quantize(Decimal('0.01')), None, m.span(), 'high'

    candidates = []
    for m in _AMOUNT_RE.finditer(text):
        value = _to_decimal(m.group('num'), m.group('mult'))
        if value is None or value <= 0:
            continue
        marker = m.group('pre') or m.group('post')
        marked = bool(marker or m.group('mult'))
        if not marked and len(re.sub(r'\D', '', m.group('num').split('.')[0])) >= 10:
            continue  # ten digits or more with no currency: a phone or reference number, not a price
        currency = CURRENCY_WORDS[marker.lower()] if marker else None
        measure = not marked and bool(_QUANTITY_RE.match(text, m.end()))
        candidates.append((marked, value, currency, m.span(), measure, bool(marker)))
    lakhs = []
    for m in _LAKH_RE.finditer(text):
        value, marker = _to_decimal(m.group('num'), 'lakh'), m.group('pre') or m.group('post')
        if value is None or value <= 0:
            continue
        if marker or not litres:
            candidates.append((True, value, CURRENCY_WORDS[marker.lower()] if marker else None, m.span(), False, bool(marker)))
        elif m.group('unit') == 'L':
            lakhs.append((value, m.span()))
    if lakhs and all(c[4] for c in candidates) and not _LIQUID_RE.search(text):
        value, span = max(lakhs)
        return value, None, span, 'low'                     # "car 5L": nothing else is a price, but ask
    if not candidates:
        words = _amount_in_words(text)
        if words:
            return words[0], words[1], words[2], 'medium'
        m = _GLUED_RE.search(text)
        if m:
            return Decimal(m.group('num')).quantize(Decimal('0.01')), None, m.span('num'), 'medium'
        return None, None, None, None
    marked = [c for c in candidates if c[0]]
    if not any(c[5] for c in marked) and any(not c[0] and c[1] > max([m[1] for m in marked] or [MAX_AMOUNT]) for c in candidates):
        candidates, marked = [c for c in candidates if not c[0]], []           # ("4k tv 45000")
    if marked:
        pick = marked[0]
        return pick[1], pick[2], pick[3], 'high' if len({c[1] for c in marked}) == 1 else 'low'
    candidates = [c for c in candidates if not c[4]] or candidates
    # Several bare numbers ("pizza 2 450"): the biggest is almost always the price, for certain when the others are only counts.
    pick = max(candidates, key=lambda c: c[1])
    counts = all(c is pick or (c[1] <= 20 and c[1] == int(c[1]) and pick[1] >= 5 * c[1]) for c in candidates)
    sure = counts and not _OTHER_CURRENCY_RE.search(text)
    return pick[1], None, pick[3], 'high' if sure else 'low'


# Shops that lend their name to an account ("ICICI Amazon Pay Credit Card"): "amazon 999" is where it was spent, not what paid.
_SHOP_WORDS = {'amazon', 'flipkart', 'myntra', 'swiggy', 'zomato', 'ola', 'uber', 'airtel', 'jio', 'tata', 'reliance', 'paytm', 'makemytrip', 'ajio', 'bigbasket'}
_PAID_WITH = r'(?:from|via|using|with|through|by|se|से)\s+(?:my\s+|the\s+)?'
_METHOD_TYPES = {
    'Credit Card': {'CREDIT_CARD'}, 'Cash': {'CASH_WALLET'},
    'Debit Card': {'SAVINGS_ACCOUNT', 'SALARY_ACCOUNT', 'CURRENT_ACCOUNT', 'BANK'},
}
_METHOD_TYPES['NetBanking'] = _METHOD_TYPES['Debit Card']
_METHOD_TYPES['UPI'] = _METHOD_TYPES['Debit Card'] | {'DIGITAL_WALLET'}


def _match_account(text, accounts, payment_method=None):
    """Return (account dict|None, spans, confidence).

    The account with the most of its name in the text wins; when several are level ("hdfc"), the payment method decides if it can.
    """
    best = []
    for acc in accounts:
        name = acc['name']
        full = re.search(_L + re.escape(name) + _R, text, re.IGNORECASE)
        if full:
            best.append((len(name) + 100, acc, [full.span()]))
            continue
        words = re.findall(r'[^\W_]+', name, re.UNICODE)
        spans, score = [], 0
        for i, tok in enumerate(words):
            if len(tok) < 3 or tok.lower() in _ACCOUNT_GENERIC:
                continue
            pattern = _L + re.escape(tok) + _R
            if tok.lower() in _SHOP_WORDS:
                follows = re.escape(words[i + 1]) if i + 1 < len(words) else None
                forms = [_L + _PAID_WITH + re.escape(tok) + _R] + ([pattern + r'\s+' + follows + _R] if follows else [])
                pattern = '|'.join('(?:' + f + ')' for f in forms)
            m = re.search(pattern, text, re.IGNORECASE)
            if m:
                spans.append(m.span())
                score += len(tok)
        if spans:
            best.append((score, acc, spans))
    if not best:
        return None, [], None
    top = max(b[0] for b in best)
    level = [b for b in best if b[0] == top]
    if len(level) > 1 and payment_method in _METHOD_TYPES:
        fits = [b for b in level if b[1].get('type') in _METHOD_TYPES[payment_method]]
        level = fits or level
    _score, account, spans = level[0]
    # "sbi account", "hdfc bank": those words go with the name
    taken = []
    for start, end in spans:
        more = re.compile(r'(?:\s+(?:bank|account|acct|acc|a/c|savings|salary|wallet)' + _R + ')+', re.IGNORECASE).match(text, end)
        taken.append((start, more.end() if more else end))
    return account, taken, 'high' if len(level) == 1 else 'low'


# ── Bank messages ("Rs 450.00 debited from a/c XX1234 on 27-12-26 to VPA swiggy@ybl UPI Ref 6361...") ─────────────
_MESSAGE_RE = re.compile(
    r'debited|avl\.?\s*(?:lmt|limit|bal)|a/c\s*(?:no\.?\s*)?[*x]+\s*\d|(?:card|a/c)\s+(?:ending|[x*]{2,})|ref\s*(?:no)?\.?\s*:?\s*\d{6,}|vpa\s+\S+@', re.IGNORECASE)
_END = r'(?=\s*(?:\.(?:\s|$)|,|;|\(|\s-|\bon\b|\bref|\bupi\b|\bavl|\binfo\b|\bvia\b|\busing\b|\bfrom\b|\bnot you|$))'
_MERCHANT_RES = [re.compile(p, re.IGNORECASE) for p in (
    r'\bvpa\s+(?P<m>[\w.-]+)@',
    r'\bat\s+(?P<m>[^\W\d][\w&*\' ./-]*?)' + _END,
    r'\bto\s+(?P<m>[^\W\d][\w&*\' .-]*?)(?:@\w+)?' + _END,
    r';\s*(?P<m>[^\W\d][\w&*\' .-]*?)\s+credited',
    r'\b(?:towards|for)\s+(?!(?:rs|inr|dispute)\b)(?P<m>[^\W\d][\w&*\' .-]*?)' + _END,
)]


def _read_message(text):
    """What matters in a pasted bank message: who was paid, and the text without the balance, limit and reference numbers. Else None."""
    if len(text) < 40 or not _MESSAGE_RE.search(text):
        return None
    useful = re.sub(r'(?:avl|available|bal|total)[a-z.]*\s*(?:lmt|limit|bal(?:ance)?|amt)?[:.\s]*(?:is\s*)?(?:' + _CUR_RE + r')?[\s.]*[\d,.]+', ' ', text, flags=re.IGNORECASE)
    useful = re.sub(r'ref(?:no|\s*no)?[.:\s]*(?:no[.:\s]*)?\d{5,}', ' ', useful, flags=re.IGNORECASE)
    useful = re.sub(r'(?:ending\s+(?:with\s+|in\s+)?|[x*]+\s*)\d{3,}', ' ', useful, flags=re.IGNORECASE)
    for rx in _MERCHANT_RES:
        for m in rx.finditer(useful):
            name = re.sub(r'\s+', ' ', m.group('m')).strip(' .-*')
            if name and not re.match(r'(?:your|a/c|account|vpa|bank)\b', name, re.IGNORECASE):
                shown = re.sub(r'[._]+', ' ', name).capitalize() if name.islower() or name.isupper() else name
                return shown, useful, name
    return '', useful, ''


# Speech in Hindi and Marathi writes names of banks and apps in Devanagari; accounts are named in Latin letters
_SPOKEN_NAMES = {
    'एचडीएफसी': 'hdfc', 'एच डी एफ सी': 'hdfc', 'एसबीआई': 'sbi', 'एसबीआय': 'sbi', 'एस बी आई': 'sbi', 'आईसीआईसीआई': 'icici', 'आयसीआयसीआय': 'icici',
    'एक्सिस': 'axis', 'ॲक्सिस': 'axis', 'कोटक': 'kotak', 'पीएनबी': 'pnb', 'केनरा': 'canara', 'कॅनरा': 'canara', 'यूनियन बैंक': 'union bank', 'आईडीएफसी': 'idfc',
    'आयडीएफसी': 'idfc', 'इंडसइंड': 'indusind', 'यस बैंक': 'yes bank', 'फेडरल': 'federal', 'पेटीएम': 'paytm', 'फोनपे': 'phonepe', 'फोन पे': 'phonepe', 'गूगल पे': 'google pay',
    'जीपे': 'gpay', 'यूपीआई': 'upi', 'यूपीआय': 'upi', 'क्रेडिट कार्ड': 'credit card', 'डेबिट कार्ड': 'debit card', 'ग्रो': 'groww', 'ज़ेरोधा': 'zerodha', 'झेरोधा': 'zerodha',
}
_SPOKEN_RE = re.compile(_L + '(?:' + '|'.join(re.escape(n) for n in sorted(_SPOKEN_NAMES, key=len, reverse=True)) + r')(?P<end>ला|मधून|मध्ये|तून|हून|वरून|ने)?' + _R)


def spoken_names(text):
    """Those names in Latin letters; a Marathi ending joined to one becomes a word of its own."""
    def latin(m):
        end = m.group('end') or ''
        return ' '.join(filter(None, [_SPOKEN_NAMES[m.group()[:len(m.group()) - len(end)]], end]))
    return _SPOKEN_RE.sub(latin, unicodedata.normalize('NFC', text))      # (one way of writing ज़ and ढ़)


def parse_expense_nl(text, user_categories=None, user_accounts=None, user=None, account_info=None,
                     hints=None, default_currency='₹', default_account=None):
    """Parse one line of free text into expense fields.

    Args:
        user_categories: names of the user's categories.
        user_accounts: names of the user's active accounts (legacy; ``account_info`` is richer).
        account_info: list of ``{'id', 'name', 'type'}`` dicts for the user's active accounts.
        hints: ``{keyword: {'category', 'account_id', 'account', 'payment_method'}}`` learned from
            the user's own earlier expenses.  These beat generic guesses.
        default_currency: symbol used when the text carries no currency signal.
        default_account: info dict of the account that will be pre-selected (used only to infer
            what a bare "card" means).
    """
    if not text or not text.strip():
        return None
    text = spoken_names(text)

    today = timezone.localdate()
    text = text.translate(_DEVANAGARI_DIGITS)
    if account_info is None:
        account_info = [{'id': None, 'name': n, 'type': ''} for n in (user_accounts or [])]
    hints = hints or {}

    consumed = []
    confidence = {}

    message = _read_message(text)
    if message:
        text = message[1]
        if re.search(r'a/c|acct|account', text, re.IGNORECASE) and not re.search(_L + 'card' + _R, text, re.IGNORECASE):
            account_info = [a for a in account_info if a.get('type') != 'CREDIT_CARD']

    # 1. Date first, so "3 oct" / "03/10" are never mistaken for amounts.
    parsed_date, span = _extract_date(text, today)
    date = parsed_date or today
    if span:
        consumed.append(span)
        confidence['date'] = 'high'
    is_clue_found = bool(span)

    # 2. Amount and currency.
    times = [m.span() for m in _TIME_RE.finditer(_mask(text, consumed))]         # ("at 1pm" is neither a price nor part of the name)
    consumed.extend(times)
    amount, currency, span, amount_conf = _extract_amount(_mask(text, consumed))
    if span:
        only = re.compile(r'\s*/-|\s*/=').match(text, span[1])                     # "450/-"
        consumed.append((span[0], only.end() if only else span[1]))
        is_clue_found = True
        confidence['amount'] = amount_conf
        if message and re.search('credited|received', text, re.IGNORECASE) and not re.search('debited|spent|sent|paid|txn', text, re.IGNORECASE):
            confidence['amount'] = 'low'                                     # money that came in is not an expense
    if currency:
        confidence['currency'] = 'high'

    # 3. Payment method: explicit words first.
    methods = []
    pay_spans = []
    for m in _PAYMENT_RE.finditer(text):
        methods.append(_PAYMENT_LOOKUP[m.group('p').lower()])
        pay_spans.append(m.span())
    payment_method = None
    payment_ambiguous = False
    if methods:
        payment_method = methods[0]
        confidence['payment_method'] = 'high' if len(set(methods)) == 1 else 'low'
        consumed.extend(pay_spans)
        is_clue_found = True

    # 4. Account hint (bank / account name in the text).
    # (in a bank message the shop is known: its name says nothing about the account)
    account, spans, account_conf = _match_account(text.replace(message[2], ' ' * len(message[2])) if message and message[2] else text, account_info, payment_method)
    if account:
        confidence['account'] = account_conf
        consumed.extend(spans)
        is_clue_found = True

    # 5. A bare "card" is only usable when the account tells us which kind.
    if not payment_method:
        card = next((m for m in _BARE_CARD_RE.finditer(text)
                     if not any(s <= m.start() < e for s, e in pay_spans)), None)
        if card:
            consumed.append(card.span())
            ref = account or default_account
            if ref and ref.get('type') == 'CREDIT_CARD':
                payment_method, confidence['payment_method'] = 'Credit Card', 'medium'
            elif ref and ref.get('type') in _BANK_TYPES:
                payment_method, confidence['payment_method'] = 'Debit Card', 'medium'
            else:
                payment_ambiguous = True
                confidence['payment_method'] = 'low'
            is_clue_found = True

    # 6. Description: whatever no other field claimed.
    blanked = list(text)
    for start, end in consumed:
        for i in range(start, end):
            blanked[i] = '\x00'
    blanked = re.sub(r'(?<=\x00)\s*only' + _R, '\x00', ''.join(blanked), flags=re.IGNORECASE)
    conn = '|'.join(sorted(_CONNECTORS, key=len, reverse=True))
    blanked = re.sub(_L + r'(?:' + conn + r')' + _R + r'\s*\x00', '\x00', blanked, flags=re.IGNORECASE)
    blanked = re.sub(r'\x00\s*' + _L + r'(?:' + conn + r')' + _R, '\x00', blanked, flags=re.IGNORECASE)
    description = re.sub(r'\x00+', ' ', blanked)
    description = re.sub(r'\s+', ' ', description).strip(' \t,.;:-=/+')
    description = _OPENING_RE.sub('', description)
    description = re.sub(r'^(?:' + conn + r')\s+', '', description, flags=re.IGNORECASE)
    description = _CLOSING_RE.sub('', description).strip()
    if message:
        description = message[0]

    # 7. Category: user's own category named in the text > learned hint > rules/history.
    category = 'Other'
    category_conf = 'low'
    category_found = False
    if user_categories:
        for cat in user_categories:
            if re.search(_L + re.escape(cat) + _R, description, re.IGNORECASE):
                category, category_conf, category_found = cat, 'high', True
                is_clue_found = True
                break

    hint = None
    for tok in keyword_candidates(description or text):
        if tok in hints and (hint is None or hints[tok].get('count', 0) > hint.get('count', 0)):
            hint = hints[tok]
    if hint and not category_found and hint.get('category'):
        category, category_conf, category_found = hint['category'], 'high', True
        is_clue_found = True

    if not category_found and description:
        predicted = predict_category_ai(description, user=user, categories=user_categories)
        if predicted:
            category, category_conf = predicted, 'medium'
            is_clue_found = True
    confidence['category'] = category_conf

    # Learned account / payment method fill the gaps the text left open.
    if hint:
        if not account and hint.get('account_id'):
            account = next((a for a in account_info if a['id'] == hint['account_id']), None)
            if account:
                confidence['account'] = 'medium'
        if not payment_method and not payment_ambiguous and hint.get('payment_method'):
            payment_method = hint['payment_method']
            confidence['payment_method'] = 'medium'

    if not description:
        description = 'Expense'
    else:
        description = description[0].upper() + description[1:]

    check = [f for f, c in confidence.items() if c == 'low' and f != 'currency']
    if amount is None and 'amount' not in check:
        check.append('amount')

    return {
        'amount': str(amount) if amount else None,
        'currency': currency or default_currency,
        'currency_found': bool(currency),
        'category': category,
        'description': description,
        'account': account['name'] if account else None,
        'account_id': account['id'] if account else None,
        'payment_method': payment_method,
        'payment_ambiguous': payment_ambiguous,
        'date': date.isoformat(),
        'date_found': parsed_date is not None,
        'success': amount is not None,
        'is_clue_found': is_clue_found,
        'confidence': confidence,
        'check': check,
    }

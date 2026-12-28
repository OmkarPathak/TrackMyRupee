"""Matching a fund name the way people write it against the names AMFI publishes.

Investment apps write "<fund> Direct Growth". AMFI's price list leaves the wording to each fund house: the growth option is
"Growth", "Growth Option", "GROWTH", "Cumulative" (ICICI), or not named at all (many ETF and index funds). So "growth" is
read as "the option that does not pay out", never as a word the name has to contain."""
import re

from django.db.models import Q

_FILLER_WORDS = {'and', 'the', 'of', 'fund', 'plan', 'option'}
_CAP_WORD = re.compile(r'^(large|mid|small|flexi|multi|micro)-?cap$')
GROWTH_WORDS = ('growth', 'cumulative')
PAYOUT_WORDS = ('idcw', 'idwc', 'dividend', 'income distribution', 'payout', 'reinvest', 'bonus')
_CUMULATIVE_OPTION = re.compile(r'(?<= - )cumulative(?: option)?$', re.IGNORECASE)


def fund_search_words(text, split_caps=False):
    """The words of a fund search that carry meaning: "&" reads as "and", and filler words ("and", "fund") are dropped
    because fund names write them differently ("Large & Mid Cap Fund", "Midcap Fund")."""
    words = []
    for word in re.split(r'[\s,/]+', text.lower().replace('&', ' and ')):
        word = word.strip('.()-')
        if not word or word in _FILLER_WORDS:
            continue
        match = _CAP_WORD.match(word)
        if split_caps and match:
            words.extend([match.group(1), 'cap'])
        else:
            words.append(word)
    return words


def fund_word_variants(word):
    """Spellings a fund name may use for one typed word: "midcap" is also written "Mid Cap" and "Mid-Cap"."""
    match = _CAP_WORD.match(word)
    if match:
        prefix = match.group(1)
        return [f'{prefix}cap', f'{prefix} cap', f'{prefix}-cap']
    return [word]


def is_growth_option(name):
    """Whether a scheme's name is that of a growth option: it says so, or it names no option that pays out."""
    lowered = name.lower()
    return any(w in lowered for w in GROWTH_WORDS) or not any(w in lowered for w in PAYOUT_WORDS)


def fund_name_matches(name, words):
    lowered = name.lower().replace('&', ' and ')
    return all(is_growth_option(name) if word == 'growth' else any(v in lowered for v in fund_word_variants(word))
               for word in words)


def fund_name_filter(words):
    """The same test as ``fund_name_matches``, for the database."""
    query = Q()
    for word in words:
        if word == 'growth':
            says_growth, pays_out = Q(), Q()
            for w in GROWTH_WORDS:
                says_growth |= Q(scheme_name__icontains=w)
            for w in PAYOUT_WORDS:
                pays_out |= Q(scheme_name__icontains=w)
            query &= says_growth | ~pays_out
        else:
            spellings = Q()
            for variant in fund_word_variants(word):
                spellings |= Q(scheme_name__icontains=variant)
            query &= spellings
    return query


def display_scheme_name(name):
    """AMFI's name with its "Cumulative" option written as "Growth", as every investment app writes it."""
    return _CUMULATIVE_OPTION.sub('Growth', name)

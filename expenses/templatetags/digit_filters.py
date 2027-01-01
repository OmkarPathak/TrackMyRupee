import math
import re
from decimal import Decimal, InvalidOperation

from django import template
from django.contrib.humanize.templatetags.humanize import intcomma
from django.utils.html import format_html
from django.utils.safestring import SafeData, mark_safe
from django.utils.translation import get_language

from ..utils import amount_unit, format_indian_number, whole_units
from ..utils import translate_digits as utils_translate_digits

register = template.Library()

_MARKUP_TAG = re.compile(r'(<[^>]+>)')
_SHOWN_IN_TAG = re.compile(r'(data-exact|aria-label)="([^"]*)"')


@register.filter
def translate_digits(value):
    """Digits in Devanagari for Hindi and Marathi. Markup that is already safe (an amount with its exact-value tooltip)
    stays markup: only the text between tags and the exact value in its attributes are translated, never the tags."""
    if isinstance(value, SafeData):
        if get_language() not in ('hi', 'mr'):
            return value
        parts = []
        for part in _MARKUP_TAG.split(str(value)):
            if part.startswith('<'):
                part = _SHOWN_IN_TAG.sub(lambda m: f'{m.group(1)}="{utils_translate_digits(m.group(2))}"', part)
            else:
                part = utils_translate_digits(part)
            parts.append(part)
        return mark_safe(''.join(parts))
    return utils_translate_digits(value)

@register.filter
def grouped_number(value, currency='₹'):
    """Commas in the whole part of an already formatted number, the decimals left as they are: 12500.5 is 12,500.5."""
    text = str(value)
    sign, digits = ('-', text[1:]) if text.startswith('-') else ('', text)
    whole, point, fraction = digits.partition('.')
    if not whole.isdigit():
        return value
    return f'{sign}{ind_comma(whole, currency)}{point}{fraction}'


@register.filter
def unsigned(value):
    """A number without its sign, for a template that writes the sign itself (before the currency symbol)."""
    return abs(value) if value is not None else value


@register.filter
def plain_decimal(value):
    """A number as plain digits without the zeros a decimal column pads it with: 2890.500000 is 2890.5, 10000.00 is 10000.
    For the value of an input field (never localised or grouped, so a form can read it back)."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return value
    if not number.is_finite():
        return value
    text = format(number, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def ind_comma(value, currency_symbol='₹'):
    """
    Formats a number with localized commas based on currency.
    ₹/INR: Indian Numbering System (3,2,2)
    Others: International Numbering System (3,3,3)
    """
    
    try:
        num = float(value)
    except (ValueError, TypeError):
        return value
    if not math.isfinite(num):
        return value
        
    if str(currency_symbol).upper() in ['INR', '₹']:
        return format_indian_number(num)
    
    # Default to international 3-digit comma grouping (integers only)
    whole = whole_units(num)
    return f"{'-' if num < 0 and whole else ''}{whole:,d}"

def _short(number, unit):
    """`number` to two decimals with the unit, without a zero at the end: 1.76L, 1.5L, 2L."""
    return f"{number:.2f}".rstrip('0').rstrip('.') + unit


def compact_amount(value, currency=''):
    """Plain text, for Python code that builds sentences (the template filter of the same name adds the tooltip)."""
    try:
        num = float(value)
    except (ValueError, TypeError):
        return value
    if not math.isfinite(num):
        return value

    from django.contrib.humanize.templatetags.humanize import intcomma

    abs_num = abs(num)
    # No "-0" for amounts that round to zero
    sign = "-" if num < 0 and whole_units(num) != 0 else ""

    # Only abbreviate if the absolute number is >= 100,000
    if abs_num < 100000:
        return f"{sign}{whole_units(num):,d}"

    # Currency-aware formatting. Two decimals, so 1,75,953 reads 1.76L (one decimal made it 1.8L, about 4,000 off); a zero
    # at the end is dropped (1.50L is 1.5L, 2.00L is 2L).
    if str(currency).upper() in ['INR', '₹']:
        # Indian Numbering System (Lakhs, Crores)
        if abs_num >= 10000000 or round(abs_num / 100000, 2) >= 100:  # 1 Crore
            res = _short(abs_num / 10000000, amount_unit('Cr'))
        elif abs_num >= 100000:  # 1 Lakh
            res = _short(abs_num / 100000, amount_unit('L'))
        else:
            res = intcomma(f"{abs_num:,.0f}")
    else:
        # International Numbering System (Thousands, Millions, Billions)
        if abs_num >= 1000000000 or round(abs_num / 1000000, 2) >= 1000:  # 1 Billion
            res = _short(abs_num / 1000000000, 'B')
        elif abs_num >= 1000000 or round(abs_num / 1000, 2) >= 1000:  # 1 Million
            res = _short(abs_num / 1000000, 'M')
        elif abs_num >= 1000:    # 1 Thousand
            res = _short(abs_num / 1000, 'k')
        else:
            res = intcomma(f"{abs_num:,.0f}")
    
    return f"{sign}{res}"


def compact_money(value, currency='₹'):
    """compact_amount with the currency symbol included and the sign in front of it: -₹59,772, ₹1.5L.

    Writing the symbol and then compact_amount's own sign gives "₹-59,772", which reads wrongly."""
    text = compact_amount(value, currency)
    if not isinstance(text, str) or text is value:
        return text                                  # not a number: handed back as it came
    if text.startswith('-'):
        return f"-{currency}{text[1:]}"
    return f"{currency}{text}"


def short_money(value, currency='₹'):
    """An amount rounded for a narrow place: lakhs and crores as compact_money does (₹1.76L), and thousands as 19.2K (INR) or
    19.2k (others), which compact_money leaves whole. Under a thousand it is shown whole."""
    try:
        num = float(value)
    except (ValueError, TypeError):
        return value
    if not math.isfinite(num):
        return value
    magnitude = abs(num)
    if magnitude >= 100000 or magnitude < 1000:
        return compact_money(value, currency)
    unit = 'K' if str(currency).upper() in ('INR', '₹') else 'k'
    sign = '-' if num < 0 else ''
    thousands = f"{magnitude / 1000:.1f}".rstrip('0').rstrip('.')           # 19.2, and 20 rather than 20.0
    return f"{sign}{currency}{thousands}{unit}"


@register.filter
def short_amount(value, currency='₹'):
    """short_money without the symbol, as plain text, for a place too narrow for one: 19.2K, 1.76L."""
    text = short_money(value, currency)
    return text.replace(str(currency), '', 1) if currency and isinstance(text, str) else text


def _paise_hidden(number: float) -> bool:
    """True when the amount has paise that a whole-rupee display leaves out."""
    return round(abs(number) * 100) % 100 != 0


def _is_rounded(number: float) -> bool:
    """True when the compact form hides part of the amount: it is abbreviated (1,00,000 and up) or has paise."""
    magnitude = abs(number)
    return magnitude >= 100000 or round(magnitude * 100) % 100 != 0


def with_exact_tip(text, value, currency='', whole_amount=False):
    """`text` (an amount as shown), wrapped so that a tap or click shows the exact amount, when `text` is rounded.

    `whole_amount` is for a display that always shows every digit but drops the paise (1,00,000 is already exact):
    it is wrapped only when there are paise. An amount that is shown in full stays plain text.
    static/js/exact_amounts.js shows the tooltip."""
    try:
        number = float(value)
    except (ValueError, TypeError):
        return text
    rounded = _paise_hidden(number) if whole_amount and math.isfinite(number) else (math.isfinite(number) and _is_rounded(number))
    if not rounded or not isinstance(text, str):
        return text
    exact = _exact_money(value, currency)
    if not isinstance(exact, str):
        return text
    return format_html(
        '<span class="tmr-amt" data-exact="{0}" aria-label="{1} ({0})" tabindex="0" role="button">{1}</span>', exact, text)


def compact_amount_tip(value, currency=''):
    return with_exact_tip(compact_amount(value, currency), value, currency)


def compact_money_tip(value, currency='₹'):
    return with_exact_tip(compact_money(value, currency), value, currency)


def short_money_tip(value, currency='₹'):
    """short_money, wrapped so that a tap or click shows the exact amount whenever the figure shown is not it."""
    text = short_money(value, currency)
    try:
        number = float(value)
    except (ValueError, TypeError):
        return text
    if not math.isfinite(number) or not isinstance(text, str) or abs(number) < 1000 and not _paise_hidden(number):
        return text
    exact = _exact_money(value, currency)
    if not isinstance(exact, str):
        return text
    return format_html('<span class="tmr-amt" data-exact="{0}" aria-label="{1} ({0})" tabindex="0" role="button">{1}</span>', exact, text)


def ind_comma_tip(value, currency_symbol='₹'):
    return with_exact_tip(ind_comma(value, currency_symbol), value, currency_symbol, whole_amount=True)


# In templates the amount filters give the tooltip form; Python code keeps the plain functions above.
# (ind_comma_plain is for the few places that cannot hold markup, such as the text of an <option>.)
register.filter('compact_amount', compact_amount_tip)
register.filter('compact_money', compact_money_tip)
register.filter('compact_money_plain', compact_money)
register.filter('short_money', short_money_tip)
register.filter('ind_comma', ind_comma_tip)
register.filter('ind_comma_plain', ind_comma)


def _exact_money(value, currency, plus=False, symbol=True):
    try:
        num = Decimal(str(value)).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError, TypeError):
        return value
    sign = '-' if num < 0 else ('+' if plus and num > 0 else '')
    whole, cents = divmod(abs(num), 1)
    body = ind_comma(int(whole), currency)
    if cents:
        body += f"{cents:.2f}"[1:]
    return f"{sign}{currency if symbol else ''}{body}"


@register.filter
def money_exact(value, currency='₹'):
    """Amount with the sign in front of the symbol and paise kept: -₹450, ₹1,234.50."""
    return utils_translate_digits(_exact_money(value, currency))


@register.filter
def exact_amount(value, currency='₹'):
    """money_exact without the symbol, for one entry in a list whose template writes the symbol: 12.50, 1,234.56, 450."""
    return utils_translate_digits(_exact_money(value, currency, symbol=False))


@register.filter
def entry_amount(value, currency='₹'):
    """One entry in a list, without the symbol: its cents or paise are kept (12.50) until the amount is long enough to be
    shortened (1.25L, which a tap spells out)."""
    try:
        long = abs(float(value)) >= 100000
    except (ValueError, TypeError):
        return value
    return compact_amount_tip(value, currency) if long else exact_amount(value, currency)


@register.filter
def money_whole(value, currency='₹'):
    """Amount rounded to whole rupees, sign in front of the symbol: -₹450, ₹1,235. For totals where paise are noise."""
    try:
        value = Decimal(str(value)).quantize(Decimal('1'), rounding='ROUND_HALF_UP')
    except (InvalidOperation, ValueError, TypeError):
        return value
    return utils_translate_digits(_exact_money(value, currency))


@register.filter
def money_exact_signed(value, currency='₹'):
    """Like money_exact, with an explicit + for positive amounts: +₹249."""
    return utils_translate_digits(_exact_money(value, currency, plus=True))


@register.filter
def is_just_now(moment):
    """True when `moment` is under a minute old (shown as "Just now" instead of "0 minutes ago")."""
    from django.utils import timezone
    return bool(moment) and (timezone.now() - moment).total_seconds() < 60


@register.filter
def short_ago(moment):
    """How long ago, short enough for the end of a phone's row: 5 min, 6 h, 3 d."""
    from django.utils import timezone
    from django.utils.translation import gettext as _
    minutes = max(0, int((timezone.now() - moment).total_seconds() // 60))
    if minutes < 1:
        return _('Now')
    if minutes < 60:
        text = _('%(n)s min') % {'n': minutes}
    elif minutes < 24 * 60:
        text = _('%(n)s h') % {'n': minutes // 60}
    else:
        text = _('%(n)s d') % {'n': minutes // (24 * 60)}
    return utils_translate_digits(text)


@register.filter
def whole_money(value, currency='₹'):
    """₹3,244 as plain text, for an amount inside a sentence."""
    from ..analytics.money import Money
    return Money(currency).full(value)

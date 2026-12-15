import math

from django import template
from django.contrib.humanize.templatetags.humanize import intcomma

from ..utils import amount_unit

register = template.Library()

@register.filter
def humanize_currency(value, currency_symbol='₹'):
    """
    Formats a number to a human-readable format based on currency.
    ₹ (Rupee): 
        >= 1Cr -> 1.25Cr
        >= 1L  -> 3.5L, 1.76L
        >= 1k  -> 35k
    Others: 
        >= 1B  -> 1.5B
        >= 1M  -> 1.5M
        >= 1k  -> 1.5k
    """
    try:
        value = float(value)
    except (ValueError, TypeError):
        return value
    if not math.isfinite(value):
        return value


    if value < 100000 and value > -100000:
        return intcomma(f"{value:.0f}")

    abs_value = abs(value)
    
    def format_num(num, divisor, suffix):
        # Two decimals (1.76L, not 1.8L), without a zero at the end, like compact_amount
        return f"{num / divisor:.2f}".rstrip('0').rstrip('.') + suffix

    # Promote when rounding would print 1000k / 100L: 999,999 reads as 1M, not 1000k
    if currency_symbol == '₹':
        if abs_value >= 10000000 or round(abs_value / 100000, 2) >= 100: # 1 Crore
            return format_num(value, 10000000, amount_unit('Cr'))
        elif abs_value >= 100000: # 1 Lakh
            return format_num(value, 100000, amount_unit('L'))
    else:
        if abs_value >= 1000000000 or round(abs_value / 1000000, 2) >= 1000: # 1 Billion
            return format_num(value, 1000000000, 'B')
        elif abs_value >= 1000000 or round(abs_value / 1000, 2) >= 1000: # 1 Million
            return format_num(value, 1000000, 'M')
        elif abs_value >= 1000:    # 1 Thousand
            return format_num(value, 1000, 'k')
    
    return intcomma(f"{value:.0f}")

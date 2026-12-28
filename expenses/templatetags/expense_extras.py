from datetime import date
from django.utils.translation import gettext as _
from django.utils.html import format_html
from django.urls import reverse
from django import template
from django.utils.formats import date_format

register = template.Library()

@register.simple_tag(takes_context=True)
def url_replace(context, **kwargs):
    """
    Updates the current request's query parameters with the provided kwargs.
    Usage: {% url_replace param1='val1' param2='val2' %}
    """
    query = context['request'].GET.copy()
    for key, value in kwargs.items():
        if value is None:
            query.pop(key, None)  # None clears the parameter instead of becoming "None"
        else:
            query[key] = value
    return query.urlencode()


@register.filter(name='sum_base_amounts')
def sum_base_amounts(expenses):
    """What a list of expenses really cost (base currency): each amount less anything refunded against it, so a day's
    total agrees with the page total."""
    return sum(((e.base_amount or 0) - (getattr(e, 'refunded_base', 0) or 0) for e in expenses), 0)


@register.simple_tag
def account_phrase(direction, account):
    """"To <account>" / "From <account>" with the name as a link, in the language's own word order."""
    link = format_html('<span class="text-muted tmr-tx-accounts"><a class="tmr-account-link" href="{}"><span class="tmr-account-name">{}</span></a></span>',
                       reverse('account-detail', args=[account.uuid]), account.name)
    phrase = _('To %(name)s') if direction == 'to' else _('From %(name)s')
    before, _sep, after = phrase.partition('%(name)s')
    return format_html('{}{}{}', format_html('<span>{}</span>', before.strip()) if before.strip() else '', link,
                       format_html('<span>{}</span>', after.strip()) if after.strip() else '')


@register.filter(name='is_recurring_title')
def is_recurring_title(text):
    """An entry a schedule posted carries a "(Recurring)" suffix."""
    return (text or '').strip().lower().endswith('(recurring)')


@register.filter(name='without_recurring_suffix')
def without_recurring_suffix(text):
    """The name alone, for a row that shows the repeat icon instead of the suffix."""
    text = (text or '').strip()
    return text[:-len('(recurring)')].strip() if is_recurring_title(text) else text


@register.filter(name='sum_converted_amounts')
def sum_converted_amounts(transfers):
    """What moved on one day, in the base currency."""
    return sum((t.converted_amount or t.amount or 0 for t in transfers), 0)


@register.filter(name='sum_amounts')
def sum_amounts(rows):
    return sum((row.amount or 0 for row in rows), 0)


@register.filter(name='capital_day_net')
def capital_day_net(events):
    """One day of big purchases in the base currency: money out is negative, a gift received is positive."""
    return sum(((e.base_amount or 0) * (1 if e.subtype == 'gift_received' else -1) for e in events), 0)


@register.filter(name='ledger_day_net')
def ledger_day_net(rows, currency):
    """One day's net change on an account, from the rows shown. None when a row is in another currency, as adding
    those up would give a wrong figure."""
    total = 0
    for row in rows:
        if row.display_currency != currency:
            return None
        if not row.row_is_neutral:
            total += row.amount if row.row_is_inflow else -row.amount
    return total


@register.filter(name='sum_net_unified_amounts')
def sum_net_unified_amounts(transactions):
    """Sum signed unified amounts for mixed transaction lists.

    INCOME is positive, EXPENSE/LOAN are negative, TRANSFER is neutral.
    Supports both dict-like items (values() querysets) and model-like objects.
    """
    total = 0
    for tx in transactions:
        if isinstance(tx, dict):
            tx_type = tx.get('type')
            amount = tx.get('unified_amount', 0) or 0
        else:
            tx_type = getattr(tx, 'type', None)
            amount = getattr(tx, 'unified_amount', 0) or 0

        if tx_type == 'INCOME':
            total += amount
        elif tx_type in ('EXPENSE', 'LOAN', 'CAPITAL_EVENT'):
            total -= amount

    return total


@register.simple_tag
def date_range_words(start, end):
    """A chosen range of dates as people say it: "16–24 Dec 2026", "28 Nov – 4 Dec 2026". The inputs are the address's
    YYYY-MM-DD text; one that is not a date is shown as it came."""
    def day(text):
        try:
            return date.fromisoformat(text)
        except (TypeError, ValueError):
            return None
    first, last = day(start), day(end)
    if first and last:
        if first == last:
            return date_format(first, 'j M Y')
        if (first.year, first.month) == (last.year, last.month):
            return f"{date_format(first, 'j')}–{date_format(last, 'j M Y')}"
        return f"{date_format(first, 'j M' if first.year == last.year else 'j M Y')} – {date_format(last, 'j M Y')}"
    return ' – '.join(date_format(day(text), 'j M Y') if day(text) else text for text in (start, end) if text)


@register.filter(name='sum_expenses')
def sum_expenses(transactions):
    """The expenses in a list of transaction rows. Loan repayments and big purchases are left out, as they are from the
    phone's large "Spent" figure, so the days and that figure count the same things."""
    return sum((tx.get('unified_amount') or 0) for tx in transactions if tx.get('type') == 'EXPENSE')


@register.filter(name='sum_day')
def sum_day(rows):
    """One day's total on the Expenses, Income and Transfers phone lists (each row says what it adds: phone_rows.py)."""
    return sum((row.get('day_amount') or 0) for row in rows)


@register.filter(name='payment_color')
def payment_color(method):
    """Returns an accessible color for a payment method."""
    colors = {
        'cash': '#0F7657',
        'credit card': '#1E65B5',
        'debit card': '#1E65B5',
        'upi': '#9C5400',
        'netbanking': '#0F7657',
    }
    return colors.get(str(method or '').strip().lower(), '#4A4A46')


@register.filter(name='payment_bg')
def payment_bg(method):
    """Returns a light background color for a payment method badge."""
    bgs = {
        'cash': '#E6F4EF',
        'credit card': '#EBF3FC',
        'debit card': '#EBF3FC',
        'upi': '#FDF4E7',
        'netbanking': '#E6F4EF',
    }
    return bgs.get(str(method or '').strip().lower(), '#F2F0EB')
 
 
@register.simple_tag(takes_context=True)
def category_icon(context, category_name, user=None):
    """Returns the bootstrap icon class for a category name and user."""
    # Use the context's request to store a per-request cache of category icons
    request = context.get('request')
    if not request or not request.user.is_authenticated:
        return 'bi-tag'
        
    if not hasattr(request, '_category_icon_map'):
        from django.core.cache import cache

        from expenses.models import Category
        # Per-user cache (invalidated with the dashboard cache on any Category write, see
        # signals.invalidate_dashboard_cache) so warm page loads don't pay a DB round trip.
        cache_key = f'category_icon_map_{request.user.id}'
        icon_map = cache.get(cache_key)
        if icon_map is None:
            icon_map = dict(Category.objects.filter(user=request.user).values_list('name', 'icon'))
            cache.set(cache_key, icon_map, 3600)
        request._category_icon_map = icon_map
    
    return request._category_icon_map.get(category_name) or 'bi-tag'



@register.filter(name='abs_val')
def abs_val(value):
    """Returns the absolute value of the input."""
    try:
        return abs(float(value))
    except (ValueError, TypeError):
        return value


@register.filter(name='get_dict_item')
def get_dict_item(dictionary, key):
    """Returns the value for a given key in a dictionary."""
    if dictionary:
        return dictionary.get(key)
    return None


@register.filter(name='bound_field')
def bound_field(form, field_name):
    """Return a bound form field by name."""
    try:
        return form[field_name]
    except Exception:
        return None


@register.filter(name='split_string')
def split_string(value, key):
    """
    Returns the value turned into a list.
    Usage: {{ "a,b,c"|split_string:"," }}
    """
    if value:
        return str(value).split(key)
    return []

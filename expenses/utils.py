import calendar
import logging
from datetime import date
from decimal import Decimal

import requests
from django.core.cache import cache
from django.db.models import Count, Sum
from django.db.models.functions import ExtractMonth
from django.utils.translation import get_language

logger = logging.getLogger(__name__)


def get_safe_date(year: int, month: int, day: int) -> date:
    """Get the last day of month if day exceeds month length."""
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day, last_day))



def get_exchange_rate(from_curr, to_curr):
    """
    Fetches the exchange rate between two currencies using Frankfurter API.
    Uses Django cache to avoid repeated external requests.
    """
    from django.utils import timezone

    from .models import FXRate
    if from_curr == to_curr:
        return Decimal('1.0')

    # Currency mappings (if symbols are used in DB)
    symbol_to_code = {
        '₹': 'INR',
        '$': 'USD',
        '€': 'EUR',
        '£': 'GBP',
        '¥': 'JPY',
        'A$': 'AUD',
        'C$': 'CAD',
        'CHF': 'CHF',
        '元': 'CNY',
        '₩': 'KRW',
    }

    from_code = symbol_to_code.get(from_curr, from_curr)
    to_code = symbol_to_code.get(to_curr, to_curr)

    if from_code == to_code:
        return Decimal('1.0')

    cache_key = f"xr_{from_code}_{to_code}"
    cached_rate = cache.get(cache_key)
    if cached_rate:
        return Decimal(str(cached_rate))

    # A stored rate is only used without asking the live service when it is from today. Using a row of
    # any age here froze every pair at the first rate ever fetched, because only a live fetch writes rows.
    latest_row = None
    try:
        latest_row = FXRate.objects.filter(
            from_currency=from_code, to_currency=to_code
        ).order_by('-as_of_date', '-created_at').first()
        if latest_row and latest_row.rate and latest_row.as_of_date >= timezone.localdate():
            cache.set(cache_key, float(latest_row.rate), 60 * 60 * 12)
            return Decimal(str(latest_row.rate))
    except Exception as db_exc:
        logger.warning("FXRate DB lookup failed: %s", db_exc)

    def record(rate, source):
        cache.set(cache_key, rate, 60 * 60 * 24)
        try:
            FXRate.objects.update_or_create(
                from_currency=from_code,
                to_currency=to_code,
                as_of_date=timezone.localdate(),
                defaults={'rate': Decimal(str(rate)), 'source': source}
            )
        except Exception as db_err:
            logger.warning("Failed to record FXRate: %s", db_err)
        return Decimal(str(rate))

    from django.conf import settings
    allratestoday_key = getattr(settings, 'ALLRATESTODAY_API_KEY', '')
    if allratestoday_key:
        try:
            # Optional: AllRatesToday, only used when ALLRATESTODAY_API_KEY is set
            art_response = requests.get(
                f"https://allratestoday.com/api/v1/rates?source={from_code}&target={to_code}",
                headers={'Authorization': f"Bearer {allratestoday_key}"},
                timeout=5,
            )
            art_response.raise_for_status()
            return record(art_response.json()[0]['rate'], 'AllRatesToday')
        except Exception as art_e:
            logger.warning("AllRatesToday API error: %s. Trying Frankfurter...", art_e)

    try:
        # Primary: Frankfurter API
        response = requests.get(f"https://api.frankfurter.app/latest?from={from_code}&to={to_code}", timeout=5)
        response.raise_for_status()
        return record(response.json()['rates'][to_code], 'Frankfurter')
    except Exception as e:
        logger.warning("Frankfurter API error: %s. Trying fallback...", e)

    try:
        # Fallback: ExchangeRate-API (v4 - free tier, no key needed for simple pairs)
        fb_response = requests.get(f"https://api.exchangerate-api.com/v4/latest/{from_code}", timeout=5)
        fb_response.raise_for_status()
        return record(fb_response.json()['rates'][to_code], 'ExchangeRate-API')
    except Exception as fb_e:
        logger.warning("Fallback API error: %s", fb_e)
        logger.warning("All exchange rate APIs failed for %s->%s.", from_code, to_code)
        if latest_row is not None and latest_row.rate:
            # Both services are down: an older stored rate beats failing the page. Remember it briefly so
            # the next requests do not each wait on two timeouts.
            logger.error("Using the stored %s->%s rate from %s because no live rate is available.",
                         from_code, to_code, latest_row.as_of_date)
            cache.set(cache_key, float(latest_row.rate), 60 * 15)
            return Decimal(str(latest_row.rate))
        raise RuntimeError(
            f"Exchange rate unavailable for {from_code}->{to_code}."
        ) from fb_e


def generate_year_in_review_data(user, year):
    """
    Aggregates financial data for a specific year to generate a 'Year in Review' summary.
    Returns a dictionary of statistics.
    """
    from django.utils import timezone

    from .models import CapitalEvent, Expense, Income, LoanRepayment, SavingsGoal
    from .savings import savings_from_querysets
    data = {}

    # The current year stops at today, so entries dated ahead (recurring ones posted in advance) are not
    # counted in a story about what has already happened.
    period = {'date__year': year}
    if year == timezone.localdate().year:
        period['date__lte'] = timezone.localdate()

    # Base querysets
    expenses = Expense.objects.filter(user=user, **period)
    incomes = Income.objects.filter(user=user, **period)
    # A goal belongs to the year it was finished (its last contribution), not the year it was created. One
    # with no contributions recorded falls back to the year it was created.
    from django.db.models import Max, Q
    goals = SavingsGoal.objects.filter(user=user, is_completed=True).annotate(
        finished_on=Max('contributions__date', filter=Q(contributions__is_deleted=False))
    ).filter(Q(finished_on__year=year) | Q(finished_on__isnull=True, created_at__year=year))
    
    # 1. Total Spend and Total Income (using base_amount to handle multi-currency)
    from .refunds import net_sum
    from .savings import income_totals, user_counts_loan_payments
    # (spent is what the expenses really cost, net of refunds; earned leaves out the entries that pay back an
    # expense or a capital event: the same definitions as the savings figure)
    total_spent = expenses.aggregate(total=net_sum())['total'] or Decimal('0.00')
    total_earned = income_totals(incomes)[0] or Decimal('0.00')
    
    data['total_spent'] = total_spent
    data['total_earned'] = total_earned
    # Saved and the savings rate come from the one definition (loan interest and capital events that
    # count are spending; loan principal is not), so they agree with Analytics and the Dashboard.
    savings = savings_from_querysets(
        incomes, expenses,
        LoanRepayment.objects.filter(loan__user=user, **period),
        CapitalEvent.objects.filter(user=user, **period),
        count_loan_payments=user_counts_loan_payments(user),
    )
    data['net_saved'] = savings.savings
    data['savings_rate'] = savings.rate_rounded(1)
    data['transaction_count'] = expenses.count()
    
    if data['transaction_count'] == 0:
        data['has_data'] = False
        return data
        
    data['has_data'] = True
    
    # 2. Top 3 Categories
    top_categories = expenses.values('category').annotate(
        total=net_sum(),
        count=Count('id')
    ).order_by('-total')[:3]
    data['top_categories'] = list(top_categories)
    
    # 3. Highest and Lowest Spend Month
    monthly_spends = expenses.annotate(month=ExtractMonth('date')).values('month').annotate(
        total=net_sum()
    ).order_by('-total')
    
    month_names = {
        1: 'January', 2: 'February', 3: 'March', 4: 'April', 
        5: 'May', 6: 'June', 7: 'July', 8: 'August', 
        9: 'September', 10: 'October', 11: 'November', 12: 'December'
    }
    
    if monthly_spends:
        highest_month = monthly_spends[0]
        lowest_month = monthly_spends.last()
        
        data['highest_month'] = {
            'name': month_names.get(highest_month['month'], 'Unknown'),
            'total': highest_month['total']
        }
        data['lowest_month'] = {
            'name': month_names.get(lowest_month['month'], 'Unknown'),
            'total': lowest_month['total']
        }
    else:
        data['highest_month'] = None
        data['lowest_month'] = None

    # 4. Favorite Payment Method
    top_payment_method = expenses.values('payment_method').annotate(
        count=Count('id')
    ).order_by('-count').first()
    
    if top_payment_method:
        data['favorite_payment_method'] = top_payment_method['payment_method']
        data['payment_method_count'] = top_payment_method['count']
    else:
        data['favorite_payment_method'] = 'Unknown'
        data['payment_method_count'] = 0
        
    # 5. Goals crushed
    data['goals_completed'] = goals.count()
    
    # 6. Biggest single purchase
    biggest_expense = expenses.order_by('-base_amount').first()
    if biggest_expense:
        data['biggest_expense'] = {
            'amount': biggest_expense.base_amount,
            'description': biggest_expense.description,
            'date': biggest_expense.date,
            'category': biggest_expense.category
        }
    else:
        data['biggest_expense'] = None

    # 7. Total Invested (Transfers to market-linked or deposit account types)
    from .account_types import deposit_codes, market_linked_codes
    from .models import Account, Transfer
    _investment_account_types = list(market_linked_codes() | deposit_codes())
    investments = Transfer.objects.filter(
        user=user, **period,
        to_account__account_type__in=_investment_account_types,
    )
    data['total_invested'] = investments.aggregate(total=Sum('converted_amount'))['total'] or Decimal('0.00')

    # 8. Accounts Used
    data['account_count'] = Account.objects.filter(user=user, is_active=True).count()

    return data


BOOTSTRAP_ICONS = [
    ('bi-tag', 'Tag (General)'),
    ('bi-egg-fried', 'Food'),
    ('bi-cart3', 'Groceries'),
    ('bi-car-front', 'Transport'),
    ('bi-receipt', 'Bills'),
    ('bi-arrow-repeat', 'Subscriptions'),
    ('bi-piggy-bank', 'Savings'),
    ('bi-film', 'Entertainment'),
    ('bi-house', 'Rent/Home'),
    ('bi-lightning', 'Electricity'),
    ('bi-droplet', 'Water'),
    ('bi-phone', 'Phone/Internet'),
    ('bi-suit-heart', 'Health'),
    ('bi-gift', 'Gifts'),
    ('bi-briefcase', 'Work/Business'),
    ('bi-mortarboard', 'Education'),
    ('bi-airplane', 'Travel'),
    ('bi-controller', 'Gaming'),
    ('bi-music-note', 'Music'),
    ('bi-shop', 'Shopping'),
    ('bi-tools', 'Maintenance'),
    ('bi-credit-card', 'Credit/Debt'),
    ('bi-cash-stack', 'Cash'),
    ('bi-cup-hot', 'Coffee/Cafe'),
    ('bi-tsunami', 'Insurance'),
    ('bi-capsule', 'Medicines'),
    ('bi-fuel-pump', 'Fuel'),
    ('bi-gem', 'Jewellery'),
    ('bi-basket', 'Vegetables'),
    ('bi-upc-scan', 'Groceries'),
    ('bi-handbag', 'Clothing'),
]


def format_indian_number(amount):
    """
    Formats a number according to the Indian Numbering System (Lakhs/Crores).
    Ex: 1234567 -> 12,34,567.00
    """
    try:
        # Handle sign
        is_negative = float(amount) < 0
        abs_amount = abs(float(amount))
        
        integer_part = str(int(round(abs_amount)))
        
        if len(integer_part) <= 3:
            result = integer_part
        else:
            last_three = integer_part[-3:]
            remaining = integer_part[:-3]
            
            groups = []
            while len(remaining) > 0:
                if len(remaining) > 2:
                    groups.append(remaining[-2:])
                    remaining = remaining[:-2]
                else:
                    groups.append(remaining)
                    remaining = ""
            groups.reverse()
            
            result = ",".join(groups) + "," + last_three
            
        return f"-{result}" if is_negative else result
    except (ValueError, TypeError):
        return amount

# Hindi and Marathi pages keep the digits 0-9 (one style on every screen, the same as the keyboard and the amount fields);
# only the lakh and crore words are localised (amount_unit). Set True to bring Devanagari digits back.
DEVANAGARI_DIGITS = False


def amount_unit(code):
    """The suffix of a compact amount: 'L' and 'Cr' in English, the local word (with a space before it) in Hindi and Marathi."""
    from django.utils.translation import pgettext
    context = {'L': 'amount suffix: lakh', 'Cr': 'amount suffix: crore', 'k': 'amount suffix: thousand',
               'M': 'amount suffix: million', 'B': 'amount suffix: billion'}[code]
    unit = pgettext(context, code)
    return code if unit == code else ' ' + unit


def translate_digits(value):
    if value is None:
        return ""

    lang = get_language()
    if lang not in ['mr', 'hi'] or not DEVANAGARI_DIGITS:
        return value
    
    value_str = str(value)
    arabic_to_devanagari = {
        '0': '०', '1': '१', '2': '२', '3': '३', '4': '४',
        '5': '५', '6': '६', '7': '७', '8': '८', '9': '९'
    }
    
    return ''.join(arabic_to_devanagari.get(char, char) for char in value_str)


def markdown_to_plain_text(md_text: str) -> str:
    """
    Converts Markdown text to clean plain text (e.g. for PWA Push Notifications & Plain Text Emails)
    by rendering HTML and stripping markup elements, leaving no raw Markdown syntax symbols (**bold**, *italic*, etc.).
    """
    if not md_text:
        return ""

    import html
    import re

    from blog.templatetags.blog_extras import markdown as render_markdown

    # Render Markdown to HTML first
    html_text = render_markdown(md_text)

    # Replace block HTML elements and line break tags with newlines
    html_text = re.sub(r'</p\s*>', '\n\n', html_text, flags=re.IGNORECASE)
    html_text = re.sub(r'<br\s*/?>', '\n', html_text, flags=re.IGNORECASE)
    html_text = re.sub(r'</(h[1-6]|li|div|tr)\s*>', '\n', html_text, flags=re.IGNORECASE)

    # Strip all remaining HTML tags
    clean_text = re.sub(r'<[^>]+>', '', html_text)

    # Unescape HTML entities (e.g. &amp; -> &, &#39; -> ')
    clean_text = html.unescape(clean_text)

    # Normalize excessive newlines and leading/trailing whitespace
    clean_text = re.sub(r'\n{3,}', '\n\n', clean_text).strip()
    return clean_text


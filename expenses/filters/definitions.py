from decimal import Decimal
from typing import Any, Dict, List, Optional
from django.core.cache import cache
from django.utils.translation import gettext
from django.db.models import Max, Q, QuerySet
from django.utils import timezone

from .schema import FilterDef, FilterSetConfig
from ..investments_sort import sort_groups as investments_sort_groups


# --- Dynamic Option Providers ---

def get_user_accounts(user=None, q: Optional[str] = None) -> List[Dict[str, Any]]:
    if not user or not user.is_authenticated:
        return []
    from ..models import Account
    
    active_qs = Account.objects.filter(user=user, is_active=True).order_by('name')
    inactive_qs = Account.objects.filter(user=user, is_active=False).order_by('name')
    
    if q and q.strip():
        search_term = q.strip()
        active_qs = active_qs.filter(name__icontains=search_term)
        if search_term.lower() in 'closed' or search_term.lower() in 'inactive':
            pass
        else:
            inactive_qs = inactive_qs.filter(name__icontains=search_term)

    active_opts = [
        {'value': str(acc.id), 'label': acc.name, 'is_active': True}
        for acc in active_qs
    ]
    inactive_opts = [
        {'value': str(acc.id), 'label': gettext('%(account)s (closed)') % {'account': acc.name}, 'is_active': False}
        for acc in inactive_qs
    ]
    return active_opts + inactive_opts


def get_user_accounts_with_none(user=None, q: Optional[str] = None) -> List[Dict[str, Any]]:
    """Account options plus "No account", to find rows saved before the account became mandatory."""
    options = list(get_user_accounts(user, q))
    if user and user.is_authenticated and (not q or not q.strip() or q.strip().lower() in 'no account'):
        # after the active accounts, before the inactive ones
        position = next((i for i, o in enumerate(options) if not o.get('is_active', True)), len(options))
        options.insert(position, {'value': 'none', 'label': 'No account', 'is_active': True})
    return options


def filter_account_or_none(queryset: QuerySet, values: List[str]) -> QuerySet:
    if not values:
        return queryset
    wants_none = 'none' in values
    ids = [v for v in values if v != 'none']
    q = Q(account_id__in=ids) if ids else Q()
    if wants_none:
        q |= Q(account__isnull=True)
    return queryset.filter(q)


def get_user_categories(user=None, q: Optional[str] = None) -> List[Dict[str, str]]:
    if not user or not user.is_authenticated:
        return []
    cache_key = f"filter_categories:{user.id}"
    cats = cache.get(cache_key)
    if cats is None:
        from ..models import Category, Expense
        user_expenses = Expense.objects.filter(user=user)
        raw_used = user_expenses.values_list('category', flat=True).distinct()
        raw_defined = Category.objects.filter(user=user).values_list('name', flat=True)
        
        all_cats = {c.strip() for c in raw_used if c and c.strip()} | {c.strip() for c in raw_defined if c and c.strip()}
        cats = sorted(list(all_cats), key=str.lower)
        cache.set(cache_key, cats, 600)
    
    if q and q.strip():
        query = q.strip().lower()
        cats = [c for c in cats if query in c.lower()]

    return [{'value': c, 'label': c} for c in cats]


def get_user_merchants(user=None, q: Optional[str] = None) -> List[Dict[str, str]]:
    if not user or not user.is_authenticated:
        return []
    cache_key = f"filter_merchants:{user.id}"
    sorted_merchants = cache.get(cache_key)
    if sorted_merchants is None:
        from ..models import Expense
        qs = Expense.objects.filter(user=user).values_list('description', flat=True).distinct()
        
        merchants = set()
        for desc in qs:
            if not desc:
                continue
            cleaned = desc.split('-')[0].split('(')[0].strip()
            if cleaned:
                first_word = cleaned.split(' ')[0].strip()
                if first_word:
                    merchants.add(first_word)
                merchants.add(cleaned)
                
        sorted_merchants = sorted(list(merchants), key=str.lower)
        cache.set(cache_key, sorted_merchants, 600)

    if q and q.strip():
        query = q.strip().lower()
        sorted_merchants = [m for m in sorted_merchants if query in m.lower()]
        
    return [{'value': m, 'label': m} for m in sorted_merchants]


def get_user_income_sources(user=None, q: Optional[str] = None) -> List[Dict[str, str]]:
    if not user or not user.is_authenticated:
        return []
    from ..models import Income
    sources = Income.objects.filter(user=user).values_list('source_type', flat=True).distinct()
    clean_sources = sorted([s for s in sources if s], key=str.lower)
    if q and q.strip():
        query = q.strip().lower()
        clean_sources = [s for s in clean_sources if query in s.lower()]
    return [{'value': s, 'label': s} for s in clean_sources]


def get_user_account_types(user=None, q: Optional[str] = None) -> List[Dict[str, str]]:
    from ..account_types import ACCOUNT_TYPES
    flat_choices = {}
    for group_name, choices in ACCOUNT_TYPES:
        for code, label in choices:
            flat_choices[code] = label

    if user and user.is_authenticated:
        from ..models import Account
        # Only what the list can actually show: archived accounts (kept for history) would otherwise
        # offer types the visible list has none of
        used_codes = set(Account.objects.filter(user=user, is_active=True).values_list('account_type', flat=True).distinct())
        types = [(code, flat_choices.get(code, code)) for code in used_codes if code]
    else:
        types = list(flat_choices.items())

    types.sort(key=lambda x: x[1].lower())
    # Whole groups (what the tiles on the Accounts page filter by) are offered too, ahead of single types
    groups = []
    if user and user.is_authenticated:
        import re
        used = {code for code, _label in types}
        for group_name, choices in ACCOUNT_TYPES:
            if any(code in used for code, _label in choices):
                group_id = re.sub(r'[^A-Z0-9_]', '_', group_name.upper())
                groups.append((group_id, gettext('%(group)s (all)') % {'group': gettext(str(group_name))}))
    types = groups + types
    if q and q.strip():
        query = q.strip().lower()
        types = [t for t in types if query in t[1].lower()]
    return [{'value': code, 'label': label} for code, label in types]


def get_user_investment_types(user=None, q: Optional[str] = None) -> List[Dict[str, str]]:
    """The kinds of investment the person holds (mutual funds, FDs, RDs, PPF...): the account types the Investments page lists."""
    from ..account_types import ACCOUNT_TYPES, investment_codes
    if not user or not user.is_authenticated:
        return []
    from ..models import Account
    labels = {code: str(label) for _group, choices in ACCOUNT_TYPES for code, label in choices}
    held = set(Account.objects.filter(user=user, is_active=True, account_type__in=investment_codes())
               .values_list('account_type', flat=True).distinct())
    types = sorted(((code, labels.get(code, code)) for code in held), key=lambda t: t[1].lower())
    if q and q.strip():
        query = q.strip().lower()
        types = [t for t in types if query in t[1].lower()]
    return [{'value': code, 'label': label} for code, label in types]


def get_user_recurring_categories(user=None, q: Optional[str] = None) -> List[Dict[str, str]]:
    if not user or not user.is_authenticated:
        return []
    from ..models import RecurringTransaction
    cats = (
        RecurringTransaction.objects.filter(user=user)
        .values_list('category', flat=True)
        .distinct()
    )
    clean_cats = sorted([c for c in cats if c and c.strip()], key=str.lower)
    if q and q.strip():
        query = q.strip().lower()
        clean_cats = [c for c in clean_cats if query in c.lower()]
    return [{'value': c, 'label': c} for c in clean_cats]


# --- What was used last ---

def recent_categories(user) -> List[str]:
    """Expense categories, the one used last first."""
    from ..models import Expense
    return _latest_first([Expense.objects.filter(user=user)], 'category')


def recent_accounts(user) -> List[str]:
    """Accounts (as option values), the one money last moved in or out of first."""
    from ..models import Expense, Income, Transfer
    moved = [Expense.objects.filter(user=user), Income.objects.filter(user=user)]
    transfers = Transfer.objects.filter(user=user)
    return _latest_first(moved, 'account_id', (transfers, 'from_account_id'), (transfers, 'to_account_id'))


def _latest_first(querysets, field, *others) -> List[str]:
    today = timezone.localdate()       # (something dated ahead has not been used yet)
    last = {}
    for queryset, name in [(qs, field) for qs in querysets] + list(others):
        for value, used in queryset.filter(date__lte=today).order_by().values_list(name).annotate(Max('date')):
            value = str(value).strip() if value is not None else ''
            if value and (value not in last or used > last[value]):
                last[value] = used
    return sorted(sorted(last), key=last.get, reverse=True)


RECENT_FIRST = {
    get_user_categories: recent_categories,
    get_user_accounts: recent_accounts,
    get_user_accounts_with_none: recent_accounts,
}


# --- Custom Filter Functions ---

AMOUNT_RANGE_OPTIONS = ["Under 500", "500 to 2,000", "2,000 to 10,000", "Over 10,000"]


def filter_amount_range(queryset: QuerySet, values: List[str]) -> QuerySet:
    if not values:
        return queryset
    
    amount_field = 'base_amount'
    model = getattr(queryset, 'model', None)
    if model:
        try:
            model._meta.get_field('base_amount')
            amount_field = 'base_amount'
        except Exception:
            try:
                model._meta.get_field('converted_amount')
                amount_field = 'converted_amount'
            except Exception:
                amount_field = 'amount'

    q_objects = Q()
    for val in values:
        # The buckets are in the user's own currency, so the labels carry no currency symbol.
        # Older links and bookmarks still say "₹500 to ₹2,000"; strip the symbol to accept both.
        key = str(val).replace('₹', '')
        if key == "Under 500":
            q_objects |= Q(**{f"{amount_field}__lt": Decimal('500')})
        elif key == "500 to 2,000":
            # Each bucket owns its lower edge, so an amount of exactly 2,000 is in one bucket, not two.
            q_objects |= Q(**{f"{amount_field}__gte": Decimal('500'), f"{amount_field}__lt": Decimal('2000')})
        elif key == "2,000 to 10,000":
            q_objects |= Q(**{f"{amount_field}__gte": Decimal('2000'), f"{amount_field}__lte": Decimal('10000')})
        elif key == "Over 10,000":
            q_objects |= Q(**{f"{amount_field}__gt": Decimal('10000')})

    return queryset.filter(q_objects)



def filter_recurring(queryset: QuerySet, values: List[str]) -> QuerySet:
    if not values:
        return queryset
    
    val = values[0] if isinstance(values, list) else values
    if val == "Recurring only":
        return queryset.filter(description__icontains='recurring')
    elif val == "One-time only":
        return queryset.exclude(description__icontains='recurring')
    return queryset


def filter_merchant(queryset: QuerySet, values: List[str]) -> QuerySet:
    if not values:
        return queryset
    q_objects = Q()
    for m in values:
        q_objects |= Q(description__icontains=m)
    return queryset.filter(q_objects)


def filter_income_groups(queryset: QuerySet, values: List[str]) -> QuerySet:
    if not values:
        return queryset
    
    from ..models import INCOME_GROUP_TYPES
    group_source_types = []
    for val in values:
        if val in INCOME_GROUP_TYPES:
            group_source_types.extend(INCOME_GROUP_TYPES[val])

    if group_source_types:
        return queryset.filter(source_type__in=group_source_types)
    return queryset


def filter_recurring_status(queryset: QuerySet, values: List[str]) -> QuerySet:
    if not values:
        return queryset
    val = values[0] if isinstance(values, list) else values
    if val == 'active':
        return queryset.filter(is_active=True)
    elif val == 'cancelled':
        return queryset.filter(is_active=False)
    return queryset


def filter_recurring_types(queryset: QuerySet, values: List[str]) -> QuerySet:
    """The type filter of the schedules: transfers are told apart by the accounts they move money between."""
    from ..transfer_kinds import investing
    if not values:
        return queryset
    kinds = set(values)
    plain = [v for v in values if v not in ('INVESTMENT', 'ACCOUNT_TRANSFER')]
    match = Q(transaction_type__in=plain)
    if 'TRANSFER' not in kinds:
        transfers = Q(transaction_type='TRANSFER')
        if 'INVESTMENT' in kinds:
            match |= transfers & investing()
        if 'ACCOUNT_TRANSFER' in kinds:
            match |= transfers & ~investing()
    return queryset.filter(match)


def filter_recurring_accounts(queryset: QuerySet, values: List[str]) -> QuerySet:
    if not values:
        return queryset
    return queryset.filter(
        Q(account_id__in=values) | Q(from_account_id__in=values) | Q(to_account_id__in=values)
    )


# --- Page Configurations ---

EXPENSE_FILTERS = FilterSetConfig(
    page_key="expenses",
    phone_sheet=True,
    sheet_sort=True,
    filters=[
        FilterDef(
            key="category",
            label="Category",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_categories,
            field_name="category",
            lookup_expr="in",
        ),
        FilterDef(
            key="payment_method",
            label="Payment Method",
            type="multi_select",
            source="static",
            options=[
                {"value": "Cash", "label": "Cash"},
                {"value": "Credit Card", "label": "Credit Card"},
                {"value": "Debit Card", "label": "Debit Card"},
                {"value": "UPI", "label": "UPI"},
                {"value": "NetBanking", "label": "NetBanking"},
            ],
            field_name="payment_method",
            lookup_expr="in",
        ),
        FilterDef(
            key="account",
            label="Account",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_accounts_with_none,
            custom_filter_fn=filter_account_or_none,
        ),
        FilterDef(
            key="amount_range",
            label="Amount",
            type="single_select",
            source="static",
            options=AMOUNT_RANGE_OPTIONS,
            custom_filter_fn=filter_amount_range,
        ),
        FilterDef(
            key="recurring",
            label="Recurring",
            type="single_select",
            source="static",
            options=["Recurring only", "One-time only"],
            custom_filter_fn=filter_recurring,
        ),
    ],
    sort_options=[
        {"key": "date_desc", "label": "Date, newest"},
        {"key": "date_asc", "label": "Date, oldest"},
        {"key": "amount_desc", "label": "Amount, highest"},
        {"key": "amount_asc", "label": "Amount, lowest"},
    ],
    default_sort="date_desc",
    default_time_range="this_month",
    supports_search=True,
    search_placeholder="Search description...",
)


INCOME_FILTERS = FilterSetConfig(
    page_key="income",
    phone_sheet=True,
    sheet_sort=True,
    filters=[
        FilterDef(
            key="source_type",
            label="Source Type",
            type="multi_select",
            source="static",
            options=[
                {"value": "Salary", "label": "Salary"},
                {"value": "Freelance / Consulting", "label": "Freelance / Consulting"},
                {"value": "Business", "label": "Business"},
                {"value": "Investment Returns", "label": "Investment Returns"},
                {"value": "Rental Income", "label": "Rental Income"},
                {"value": "Cashback & Rewards", "label": "Cashback & Rewards"},
                {"value": "Refund / Reimbursement", "label": "Refund / Reimbursement"},
                {"value": "Other", "label": "Other"},
            ],
            field_name="source_type",
            lookup_expr="in",
        ),
        FilterDef(
            key="income_group",
            label="Income Group",
            type="multi_select",
            source="static",
            options=[
                {"value": "EARNED", "label": "Earned (Salary, Freelance, Business)"},
                {"value": "PASSIVE", "label": "Passive (Investment, Rental)"},
                {"value": "ONE_OFF", "label": "One-off (Rewards, Refund, Other)"},
            ],
            custom_filter_fn=filter_income_groups,
        ),
        FilterDef(
            key="account",
            label="Account",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_accounts_with_none,
            custom_filter_fn=filter_account_or_none,
        ),
        FilterDef(
            key="amount_range",
            label="Amount",
            type="single_select",
            source="static",
            options=AMOUNT_RANGE_OPTIONS,
            custom_filter_fn=filter_amount_range,
        ),
    ],
    sort_options=[
        {"key": "date_desc", "label": "Date, newest"},
        {"key": "date_asc", "label": "Date, oldest"},
        {"key": "amount_desc", "label": "Amount, highest"},
        {"key": "amount_asc", "label": "Amount, lowest"},
    ],
    default_sort="date_desc",
    default_time_range="this_month",
    supports_search=True,
    search_placeholder="Search description...",
)


ALL_TRANSACTIONS_FILTERS = FilterSetConfig(
    page_key="transactions",
    phone_sheet=True,
    sheet_sort=True,
    filters=[
        FilterDef(
            key="type",
            label="Transaction Type",
            type="multi_select",
            source="static",
            options=[
                {"value": "EXPENSE", "label": "Expenses"},
                {"value": "INCOME", "label": "Income"},
                {"value": "INVESTMENT", "label": "Investments"},
                {"value": "ACCOUNT_TRANSFER", "label": "Account transfers"},
                {"value": "TRANSFER", "label": "All transfers"},
                {"value": "LOAN", "label": "Loan Repayments"},
                {"value": "LOAN_RECEIVED", "label": "Loan received"},
                {"value": "INVESTMENT_BUY", "label": "Investments bought"},
                {"value": "INVESTMENT_SALE", "label": "Investments sold"},
                {"value": "CAPITAL_EVENT", "label": "Big purchases"},
            ],
        ),
        FilterDef(
            key="account",
            label="Account",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_accounts,
            field_name="account_id",
            lookup_expr="in",
        ),
        FilterDef(
            key="category",
            label="Category",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_categories,
        ),
        FilterDef(
            key="amount_range",
            label="Amount",
            type="single_select",
            source="static",
            options=AMOUNT_RANGE_OPTIONS,
        ),
    ],
    sort_options=[
        {"key": "date_desc", "label": "Date, newest"},
        {"key": "date_asc", "label": "Date, oldest"},
        {"key": "amount_desc", "label": "Amount, highest"},
        {"key": "amount_asc", "label": "Amount, lowest"},
    ],
    default_sort="date_desc",
    default_time_range="this_month",
    supports_search=True,
    search_placeholder="Search transactions...",
)


ACCOUNT_LIST_FILTERS = FilterSetConfig(
    page_key="accounts",
    phone_sheet=True,
    filters=[
        FilterDef(
            key="type",
            label="Account Type",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_account_types,
            field_name="account_type",
            lookup_expr="in",
        ),
        FilterDef(
            key="status",
            label="Status",
            type="single_select",
            source="static",
            options=[
                {"value": "active", "label": "Active"},
                {"value": "inactive", "label": "Closed"},
            ],
        ),
        FilterDef(
            key="pinned",
            label="Pinned",
            type="single_select",
            source="static",
            options=[
                {"value": "pinned", "label": "Pinned only"},
            ],
        ),
        FilterDef(
            key="needs_update",
            label="Needs update",
            type="single_select",
            source="static",
            options=[
                {"value": "1", "label": "Needs update"},
            ],
        ),
    ],
    sort_options=[
        {"key": "balance_desc", "label": "Balance, highest"},
        {"key": "balance_asc", "label": "Balance, lowest"},
        {"key": "attention", "label": "Needs update first"},
        {"key": "name_asc", "label": "Name, A to Z"},
        {"key": "name_desc", "label": "Name, Z to A"},
    ],
    default_sort="balance_desc",
    supports_time_period=False,
    supports_search=True,
    search_placeholder="Search accounts...",
    search_field="name",
)


INVESTMENT_FILTERS = FilterSetConfig(
    page_key="investments",
    phone_sheet=True,
    sheet_sort=True,
    sheet_count=False,
    filters=[
        FilterDef(
            key="type",
            label="Investment type",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_investment_types,
            field_name="account_type",
            lookup_expr="in",
            searchable=False,
        ),
    ],
    sort_options=[],
    default_sort="",
    sort_groups=investments_sort_groups,
    supports_time_period=False,
    supports_search=False,
    supports_sort=False,
)


ACCOUNT_DETAIL_FILTERS = FilterSetConfig(
    page_key="account_detail",
    phone_sheet=True,
    sheet_sort=True,
    filters=[
        FilterDef(
            key="tx_type",
            label="Transaction Type",
            type="multi_select",
            source="static",
            options=[
                {"value": "EXPENSE", "label": "Expenses"},
                {"value": "INCOME", "label": "Income"},
                {"value": "INVESTMENT", "label": "Investments"},
                {"value": "ACCOUNT_TRANSFER", "label": "Account transfers"},
                {"value": "TRANSFER", "label": "All transfers"},
                {"value": "SAVINGS", "label": "Savings"},
                {"value": "LOAN", "label": "Loan Repayments"},
                {"value": "CAPITAL", "label": "Big purchases"},
            ],
        ),
        FilterDef(
            key="category",
            label="Category",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_categories,
        ),
        FilterDef(
            key="amount_range",
            label="Amount",
            type="single_select",
            source="static",
            options=AMOUNT_RANGE_OPTIONS,
            custom_filter_fn=filter_amount_range,
        ),
    ],
    sort_options=[
        {"key": "date_desc", "label": "Date, newest"},
        {"key": "date_asc", "label": "Date, oldest"},
        {"key": "amount_desc", "label": "Amount, highest"},
        {"key": "amount_asc", "label": "Amount, lowest"},
    ],
    default_sort="date_desc",
    default_time_range="all",
    supports_time_period=True,
    supports_search=True,
    search_placeholder="Search transactions...",
    search_field="description",
)


RECURRING_FILTERS = FilterSetConfig(
    page_key="recurring",
    phone_sheet=True,
    sheet_sort=True,
    filters=[
        FilterDef(
            key="category",
            label="Category",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_recurring_categories,
            field_name="category",
            lookup_expr="in",
        ),
        FilterDef(
            key="frequency",
            label="Billing Cycle",
            type="multi_select",
            source="static",
            options=[
                {"value": "DAILY", "label": "Daily"},
                {"value": "WEEKLY", "label": "Weekly"},
                {"value": "BIWEEKLY", "label": "Bi-weekly"},
                {"value": "MONTHLY", "label": "Monthly"},
                {"value": "BIMONTHLY", "label": "Bi-monthly"},
                {"value": "QUARTERLY", "label": "Quarterly"},
                {"value": "SEMIANNUALLY", "label": "Semi-annually"},
                {"value": "YEARLY", "label": "Yearly"},
            ],
            field_name="frequency",
            lookup_expr="in",
        ),
        FilterDef(
            key="status",
            label="Status",
            type="single_select",
            source="static",
            options=[
                {"value": "active", "label": "Active"},
                {"value": "cancelled", "label": "Cancelled"},
            ],
            custom_filter_fn=filter_recurring_status,
        ),
        FilterDef(
            key="account",
            label="Account",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_accounts,
            custom_filter_fn=filter_recurring_accounts,
        ),
        FilterDef(
            key="transaction_type",
            label="Type",
            type="multi_select",
            source="static",
            options=[
                {"value": "EXPENSE", "label": "Expense"},
                {"value": "INVESTMENT", "label": "Investment"},
                {"value": "ACCOUNT_TRANSFER", "label": "Account transfer"},
                {"value": "TRANSFER", "label": "All transfers"},
                {"value": "INCOME", "label": "Income"},
                {"value": "LOAN", "label": "Loan"},
                {"value": "CAPITAL", "label": "Big purchase"},
                {"value": "INSURANCE_PREMIUM", "label": "Insurance Premium"},
            ],
            custom_filter_fn=filter_recurring_types,
        ),
    ],
    sort_options=[
        {"key": "next_date_asc", "label": "Renewal, soonest"},
        {"key": "amount_desc", "label": "Amount, highest"},
        {"key": "amount_asc", "label": "Amount, lowest"},
        {"key": "name_asc", "label": "Name, A to Z"},
    ],
    default_sort="next_date_asc",
    supports_time_period=False,
    supports_search=True,
    search_placeholder="Search subscriptions...",
    search_field="description",
    search_fields=["description", "category"],
)


CAPITAL_EVENT_FILTERS = FilterSetConfig(
    page_key="capital_events",
    phone_sheet=True,
    sheet_sort=True,
    filters=[
        FilterDef(
            key="subtype",
            label="Event Type",
            type="multi_select",
            source="static",
            options=[
                {"value": "loan_down_payment", "label": "Loan Down Payment"},
                {"value": "loan_prepayment", "label": "Loan Prepayment"},
                {"value": "large_purchase", "label": "Large Purchase"},
                {"value": "medical_lump_sum", "label": "Medical Lump Sum"},
                {"value": "gift_given", "label": "Gift Given"},
                {"value": "gift_received", "label": "Gift Received"},
                {"value": "investment_lump_sum", "label": "Investment Lump Sum"},
                {"value": "investment_loss", "label": "Investment loss"},
                {"value": "other", "label": "Other"},
            ],
            field_name="subtype",
            lookup_expr="in",
        ),
        FilterDef(
            key="category",
            label="Category",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_categories,
            field_name="category",
            lookup_expr="in",
        ),
        FilterDef(
            key="account",
            label="Account",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_accounts_with_none,
            custom_filter_fn=filter_account_or_none,
        ),
        FilterDef(
            key="amount_range",
            label="Amount",
            type="single_select",
            source="static",
            options=AMOUNT_RANGE_OPTIONS,
            custom_filter_fn=filter_amount_range,
        ),
    ],
    sort_options=[
        {"key": "date_desc", "label": "Date, newest"},
        {"key": "date_asc", "label": "Date, oldest"},
        {"key": "amount_desc", "label": "Amount, highest"},
        {"key": "amount_asc", "label": "Amount, lowest"},
    ],
    default_sort="date_desc",
    default_time_range="this_month",
    supports_time_period=True,
    supports_search=True,
    search_placeholder="Search big purchases...",
    search_field="note",
)


TRANSFER_FILTERS = FilterSetConfig(
    page_key="transfers",
    phone_sheet=True,
    sheet_sort=True,
    filters=[
        FilterDef(
            key="from_account",
            label="From Account",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_accounts,
            field_name="from_account_id",
            lookup_expr="in",
        ),
        FilterDef(
            key="to_account",
            label="To Account",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_accounts,
            field_name="to_account_id",
            lookup_expr="in",
        ),
        FilterDef(
            key="amount_range",
            label="Amount",
            type="single_select",
            source="static",
            options=AMOUNT_RANGE_OPTIONS,
            custom_filter_fn=filter_amount_range,
        ),
    ],
    sort_options=[
        {"key": "date_desc", "label": "Date, newest"},
        {"key": "date_asc", "label": "Date, oldest"},
        {"key": "amount_desc", "label": "Amount, highest"},
        {"key": "amount_asc", "label": "Amount, lowest"},
    ],
    default_sort="date_desc",
    default_time_range="all",
    supports_time_period=True,
    supports_search=True,
    search_placeholder="Search transfers...",
    search_field="description",
    search_fields=["description", "from_account__name", "to_account__name"],
)


DASHBOARD_FILTERS = FilterSetConfig(
    page_key="dashboard",
    phone_sheet=True,
    sheet_count=False,
    filters=[
        FilterDef(
            key="category",
            label="Category",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_categories,
            field_name="category",
            lookup_expr="in",
        ),
        FilterDef(
            key="payment_method",
            label="Payment Method",
            type="multi_select",
            source="static",
            options=[
                {"value": "Cash", "label": "Cash"},
                {"value": "Credit Card", "label": "Credit Card"},
                {"value": "Debit Card", "label": "Debit Card"},
                {"value": "UPI", "label": "UPI"},
                {"value": "NetBanking", "label": "NetBanking"},
            ],
            field_name="payment_method",
            lookup_expr="in",
        ),
        FilterDef(
            key="account",
            label="Account",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_accounts,
            field_name="account_id",
            lookup_expr="in",
        ),
    ],
    sort_options=[],
    default_sort="",
    default_time_range="this_month",
    supports_time_period=True,
    supports_search=False,
    supports_sort=False,
    external_chip_row=True,
)


ANALYTICS_FILTERS = FilterSetConfig(
    page_key="analytics",
    phone_sheet=True,
    sheet_count=False,
    filters=[
        FilterDef(
            key="category",
            label="Category",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_categories,
            field_name="category",
            lookup_expr="in",
        ),
        FilterDef(
            key="account",
            label="Account",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_accounts,
            field_name="account_id",
            lookup_expr="in",
        ),
        FilterDef(
            key="capital_events",
            label="Big purchases",
            type="single_select",
            source="static",
            options=[{"value": "include", "label": "Include in spending"}],
        ),
    ],
    sort_options=[],
    default_sort="",
    default_time_range="this_year",
    supports_time_period=True,
    supports_search=False,
    supports_sort=False,
)


GOAL_DETAIL_FILTERS = FilterSetConfig(
    page_key="goal_detail",
    phone_sheet=True,
    sheet_sort=True,
    filters=[
        FilterDef(
            key="account",
            label="Account",
            type="multi_select",
            source="dynamic",
            options_fn=get_user_accounts,
            field_name="account_id",
            lookup_expr="in",
        ),
        FilterDef(
            key="amount_range",
            label="Amount",
            type="single_select",
            source="static",
            options=AMOUNT_RANGE_OPTIONS,
            custom_filter_fn=filter_amount_range,
        ),
    ],
    sort_options=[
        {"key": "date_desc", "label": "Date, newest"},
        {"key": "date_asc", "label": "Date, oldest"},
        {"key": "amount_desc", "label": "Amount, highest"},
        {"key": "amount_asc", "label": "Amount, lowest"},
    ],
    default_sort="date_desc",
    default_time_range="all",
    supports_time_period=True,
    supports_search=True,
    search_placeholder="Search contributions...",
    search_field="account__name",
)


def filter_category_budget_status(queryset: QuerySet, values: List[str]) -> QuerySet:
    if not values:
        return queryset
    from expenses.budget_resolver import annotate_current_limit

    val = values[0] if isinstance(values, list) else values
    if val == "budgeted":
        return annotate_current_limit(queryset).filter(cur_limit__isnull=False, cur_limit__gt=0)
    elif val == "unbudgeted":
        return annotate_current_limit(queryset).filter(Q(cur_limit__isnull=True) | Q(cur_limit=0))
    return queryset


CATEGORY_LIST_FILTERS = FilterSetConfig(
    page_key="category",
    phone_sheet=True,
    sheet_sort=True,
    filters=[
        FilterDef(
            key="budget_status",
            label="Budget",
            type="single_select",
            source="static",
            options=[
                {"value": "budgeted", "label": "With budget limit"},
                {"value": "unbudgeted", "label": "Without budget limit"},
            ],
            custom_filter_fn=filter_category_budget_status,
        ),
    ],
    sort_options=[
        {"key": "name_asc", "label": "Name, A to Z"},
        {"key": "name_desc", "label": "Name, Z to A"},
        {"key": "limit_desc", "label": "Monthly limit, highest"},
        {"key": "limit_asc", "label": "Monthly limit, lowest"},
    ],
    default_sort="name_asc",
    supports_time_period=False,
    supports_search=True,
    search_placeholder="Search categories...",
    search_field="name",
)

CATEGORY_FILTERS = CATEGORY_LIST_FILTERS



def filter_activity_about(queryset: QuerySet, values: List[str]) -> QuerySet:
    from ..activity_page import KINDS
    return queryset.filter(kind__in=[name for name, kind in KINDS.items() if kind.group in values])


ACTIVITY_FILTERS = FilterSetConfig(
    page_key="activity",
    filters=[
        FilterDef(
            key="action",
            label="Action",
            type="multi_select",
            source="static",
            field_name="action",
            options=[
                {"value": "ADD", "label": "Added"},
                {"value": "CHANGE", "label": "Changed"},
                {"value": "DELETE", "label": "Deleted"},
                {"value": "CLOSE", "label": "Closed"},
                {"value": "REOPEN", "label": "Reopened"},
                {"value": "SIGNIN", "label": "Signed in"},
            ],
        ),
        FilterDef(
            key="about",
            label="Item",
            type="multi_select",
            source="static",
            options=[
                {"value": "entries", "label": "Entries"},
                {"value": "accounts", "label": "Accounts"},
                {"value": "loans", "label": "Loans"},
                {"value": "budgets", "label": "Budgets and categories"},
                {"value": "schedules", "label": "Subscriptions"},
                {"value": "goals", "label": "Goals"},
                {"value": "settings", "label": "Settings and sign-ins"},
            ],
            custom_filter_fn=filter_activity_about,
        ),
    ],
    sort_options=[
        {"key": "date_desc", "label": "Date, newest"},
        {"key": "date_asc", "label": "Date, oldest"},
    ],
    default_sort="date_desc",
    default_time_range="all",
    supports_search=True,
    search_placeholder="Search activity...",
    search_field="title",
)


def filter_budget_status(queryset: QuerySet, values: List[str]) -> QuerySet:
    """Status depends on the month's spend, so the Budget view narrows its rows by it after the
    payload is built; the category queryset (search) is left alone."""
    return queryset


BUDGET_FILTERS = FilterSetConfig(
    page_key="budget",
    phone_sheet=True,
    sheet_sort=True,
    filters=[
        FilterDef(
            key="status",
            label="Status",
            type="multi_select",
            source="static",
            options=[
                {"value": "over", "label": "Over budget"},
                {"value": "limit", "label": "At limit"},
                {"value": "ontrack", "label": "On track"},
                {"value": "nolimit", "label": "No limit set"},
            ],
            custom_filter_fn=filter_budget_status,
        ),
    ],
    sort_options=[
        {"key": "urgent", "label": "Most urgent"},
        {"key": "spent", "label": "Amount spent"},
        {"key": "limit", "label": "Limit, highest"},
        {"key": "name", "label": "Name, A to Z"},
    ],
    default_sort="urgent",
    default_time_range="this_month",
    supports_time_period=True,
    time_periods=["this_month", "last_month", "custom"],
    date_field=None,
    calendar_months_only=True,
    supports_search=True,
    search_placeholder="Search categories...",
    search_field="name",
)


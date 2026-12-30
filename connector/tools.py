"""What an assistant can ask for: the tools here only read, and only the signed-in person's own records. Those that add are in
writes.py, which puts them on the same list.

A tool is a function of the person (never a user id from the request) and its arguments, returning the data and
how many rows it holds. ``scopes`` names what the person must have ticked (any one of them); none needs no tick.
Figures come from the same code as the app's pages, so the two agree.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Callable

from django.db.models import Count, Sum
from django.db.models.functions import TruncMonth
from django.http import QueryDict
from django.utils import timezone

from expenses.account_types import STRATEGY, deposit_codes, strategy_for
from expenses.account_valuation import DepositMovements
from expenses.budget_cycle import current_budget_month
from expenses.budget_page import build_budget_page
from expenses.cache_utils import user_cached
from expenses.dashboard_simple import cycle_of
from expenses.ledger_read_service import LedgerReadService, _compute_deposit_value
from expenses.models import CAPITAL_INFLOW_SUBTYPES, Account, Category, Income
from expenses.periods import resolve_period
from expenses.refunds import net_sum
from expenses.savings import LINKED_REFUND, savings_from_querysets, user_counts_loan_payments
from expenses.utils import get_exchange_rate
from expenses.views.all_transactions import _say_in_the_users_language, combined, filtered_querysets

PAGE_SIZE = 50
MAX_DAYS = 731
MAX_PAGE = 200
MAX_TEXT = 100


class ArgumentError(Exception):
    """What was asked cannot be answered; the sentence is safe to show the assistant."""


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    run: Callable
    scopes: tuple = ()
    properties: dict = field(default_factory=dict)
    required: tuple = ()
    writes: bool = False            # it is also given the app's name, and is offered only where adding is allowed
    destructive: bool = False

    def allowed(self, granted):
        return not self.scopes or any(s in granted for s in self.scopes)

    def describe(self):
        schema = {'type': 'object', 'properties': self.properties, 'additionalProperties': False}
        if self.required:
            schema['required'] = list(self.required)
        hints = {'title': self.title, 'readOnlyHint': not self.writes, 'openWorldHint': False}
        if self.writes:
            hints['destructiveHint'] = self.destructive
        return {'name': self.name, 'title': self.title, 'description': self.description, 'inputSchema': schema, 'annotations': hints}


# ── Arguments ────────────────────────────────────────────────────────────────────────────────────

PERIODS = ('this_month', 'last_month', 'last_3_months', 'this_year', 'custom')
TYPES = ('EXPENSE', 'INCOME', 'TRANSFER', 'LOAN', 'LOAN_RECEIVED', 'CAPITAL_EVENT', 'INVESTMENT_SALE', 'INVESTMENT_BUY')
SORTS = ('date_desc', 'date_asc', 'amount_desc', 'amount_asc')

PERIOD_PROPERTIES = {
    'period': {'type': 'string', 'enum': list(PERIODS),
               'description': "Default this_month, which is the person's budget month. custom needs both dates."},
    'start_date': {'type': 'string', 'description': 'YYYY-MM-DD'},
    'end_date': {'type': 'string', 'description': 'YYYY-MM-DD, at most two years after start_date'},
}


def _only(arguments, properties):
    unknown = sorted(set(arguments) - set(properties))
    if unknown:
        raise ArgumentError(f'Unknown argument: {", ".join(unknown)[:80]}')


def _choice(arguments, name, choices, default):
    value = arguments.get(name, default)
    if value not in choices:
        raise ArgumentError(f'{name} must be one of: {", ".join(choices)}')
    return value


def _texts(arguments, name, limit=20):
    value = arguments.get(name) or []
    if not isinstance(value, list) or len(value) > limit or not all(isinstance(v, str) and len(v) <= 255 for v in value):
        raise ArgumentError(f'{name} must be a list of up to {limit} names')
    return value


def _date(value, name):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ArgumentError(f'{name} must be a date as YYYY-MM-DD') from None
    if not 2000 <= parsed.year <= 2100:
        raise ArgumentError(f'{name} is out of range')
    return parsed


def _period(user, arguments):
    """(the page's filter values, first day, last day)."""
    start, end = arguments.get('start_date'), arguments.get('end_date')
    period = _choice(arguments, 'period', PERIODS, 'custom' if start or end else 'this_month')
    params = QueryDict(mutable=True)
    params['time_period'] = period
    if period == 'custom':
        first, last = _date(start, 'start_date'), _date(end, 'end_date')
        if not 0 <= (last - first).days <= MAX_DAYS:
            raise ArgumentError('end_date must be on or after start_date, and within two years of it')
        params['start_date'], params['end_date'] = first.isoformat(), last.isoformat()
    elif start or end:
        raise ArgumentError('start_date and end_date only go with period custom')
    resolved = resolve_period(user=user, time_period=period, start_date=params.get('start_date'),
                              end_date=params.get('end_date'))
    return params, resolved.start, resolved.end


def _number(value):
    return round(float(value or 0), 2)


def _short(text):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + '…'


# ── Tools ────────────────────────────────────────────────────────────────────────────────────────

def get_context(user, arguments):
    _only(arguments, ())
    today = timezone.localtime().date()
    start, end = cycle_of(user, today)
    return {
        'today': today.isoformat(),
        'currency': user.profile.currency,
        'budget_month': {'start': start.isoformat(), 'end': end.isoformat()},
    }, 1


def list_accounts(user, arguments):
    """Each active account with the balance the Accounts page shows for it, in the account's own currency."""
    _only(arguments, ())
    # Valuing every account is the costliest answer, so it is kept for a minute. Saving anything retires it at once.
    rows = user_cached(user.id, 'connector_accounts', (str(timezone.localdate()), user.profile.currency), 60,
                       lambda: _account_rows(user))
    return {'accounts': rows, 'note': 'A negative balance is money owed.'}, len(rows)


def _account_rows(user):
    accounts = list(Account.objects.filter(user=user, is_active=True).order_by('-is_pinned', 'created_at', 'id'))
    try:
        _, balances = LedgerReadService.get_net_worth(user, as_of=timezone.localdate())
    except Exception:
        balances = {}
    movements = DepositMovements.load([a for a in accounts if a.account_type in deposit_codes()])
    rows = []
    for account in accounts:
        try:
            rate = Decimal(str(get_exchange_rate(account.currency, user.profile.currency))) or Decimal('1')
        except Exception:
            rate = Decimal('1')
        if account.id in balances:
            value = Decimal(str(balances[account.id]))
            if strategy_for(account.account_type) == STRATEGY.LOAN_OUTSTANDING:
                value = -abs(value)
            balance = value if account.currency == user.profile.currency else (value / rate).quantize(Decimal('0.01'))
        else:
            balance = Decimal(str(account.balance))
        row = {'name': account.name, 'type': str(account.get_account_type_display()), 'currency': account.currency,
               'balance': _number(balance)}
        if account.account_type in deposit_codes() and account.show_accrued_balance:
            accrued = _compute_deposit_value(account, Decimal(str(balance)), movements=movements)
            principal = account.deposit_principal if account.deposit_principal is not None else balance
            if accrued != principal or account.deposit_rate is not None:
                row['value_with_interest'] = _number(accrued)
        rows.append(row)
    return rows


def list_categories(user, arguments):
    _only(arguments, ())
    names = list(Category.objects.filter(user=user).order_by('name').values_list('name', flat=True)[:500])
    return {
        'expense_categories': names,
        'income_types': [str(label) for _, label in Income.SOURCE_TYPE_CHOICES],
    }, len(names)


SEARCH_PROPERTIES = {
    **PERIOD_PROPERTIES,
    'search': {'type': 'string', 'description': 'Words in the description or category'},
    'types': {'type': 'array', 'items': {'type': 'string', 'enum': list(TYPES)},
              'description': 'Default all. LOAN is a loan repayment, CAPITAL_EVENT a big one-off purchase.'},
    'accounts': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Account names from list_accounts'},
    'categories': {'type': 'array', 'items': {'type': 'string'},
                   'description': 'Expense category names from list_categories; leaves only spending'},
    'sort': {'type': 'string', 'enum': list(SORTS), 'description': 'Default date_desc (newest first)'},
    'page': {'type': 'integer', 'minimum': 1, 'maximum': MAX_PAGE, 'description': f'{PAGE_SIZE} rows a page'},
}


def search_transactions(user, arguments):
    _only(arguments, SEARCH_PROPERTIES)
    params, start, end = _period(user, arguments)
    search = arguments.get('search') or ''
    if not isinstance(search, str) or len(search) > 100:
        raise ArgumentError('search must be text of up to 100 characters')
    params['search'] = search
    types = _texts(arguments, 'types')
    if set(types) - set(TYPES):
        raise ArgumentError(f'types must be from: {", ".join(TYPES)}')
    wanted = {n.strip().lower() for n in _texts(arguments, 'accounts')}
    if wanted:
        mine = [(a.pk, a.name) for a in Account.objects.filter(user=user).only('pk', 'name')]
        ids = [str(pk) for pk, name in mine if name.strip().lower() in wanted]
        if not ids:
            raise ArgumentError('No account has that name. Call list_accounts for the names.')
        params.setlist('account', ids)
    params.setlist('category', _texts(arguments, 'categories'))
    page = arguments.get('page', 1)
    if type(page) is not int or not 1 <= page <= MAX_PAGE:
        raise ArgumentError(f'page must be a whole number from 1 to {MAX_PAGE}')
    sort = _choice(arguments, 'sort', SORTS, 'date_desc')

    found = combined(filtered_querysets(user, params, search_notes=False), types, sort)
    total = found.count()
    rows = []
    for tx in found[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]:
        _say_in_the_users_language(tx)
        row = {'date': tx['date'].isoformat(), 'type': tx['type'], 'amount': _number(tx['unified_amount'])}
        # For a big purchase the query's description is the person's private note: the kind alone is given
        if tx['type'] != 'CAPITAL_EVENT' and tx['tx_description']:
            row['description'] = _short(tx['tx_description'])
        for key, value in (('category', tx['cat']), ('account', tx['acc'])):
            if value:
                row[key] = _short(value)
        rows.append(row)
    return {
        'from': start.isoformat() if start else None, 'to': end.isoformat() if end else None,
        'currency': user.profile.currency, 'total_rows': total, 'page': page,
        'has_more': total > page * PAGE_SIZE, 'transactions': rows,
    }, len(rows)


SUMMARY_PROPERTIES = {
    **PERIOD_PROPERTIES,
    'group_by': {'type': 'string', 'enum': ['category', 'month', 'account'],
                 'description': 'How to break the spending down. Default category.'},
}


def spending_summary(user, arguments):
    """The totals the All Transactions page shows, with the spending broken down."""
    _only(arguments, SUMMARY_PROPERTIES)
    params, start, end = _period(user, arguments)
    group_by = _choice(arguments, 'group_by', ('category', 'month', 'account'), 'category')

    def build():
        found = filtered_querysets(user, params)
        expenses, incomes = found['expenses'], found['incomes']
        income = incomes.aggregate(total=Sum('base_amount'), linked=Sum('base_amount', filter=LINKED_REFUND))
        saved = savings_from_querysets(incomes, expenses, found['loan_repayments'], found['capital_events'],
                                       count_loan_payments=user_counts_loan_payments(user))
        if group_by == 'month':
            grouped = expenses.order_by().annotate(key=TruncMonth('date')).values_list('key')
        else:
            grouped = expenses.order_by().values_list({'category': 'category', 'account': 'account__name'}[group_by])
        groups = [
            {group_by: key.strftime('%Y-%m') if group_by == 'month' else (key or 'None'), 'spent': _number(total),
             'entries': count}
            for key, total, count in grouped.annotate(total=net_sum(), count=Count('pk'))
        ]
        groups.sort(key=(lambda g: g['month']) if group_by == 'month' else (lambda g: -g['spent']))
        big = found['capital_events'].exclude(subtype__in=CAPITAL_INFLOW_SUBTYPES)
        return {
            'from': start.isoformat() if start else None, 'to': end.isoformat() if end else None,
            'currency': user.profile.currency,
            'spent': _number(expenses.aggregate(total=net_sum())['total']),
            'income': _number((income['total'] or 0) - (income['linked'] or 0)),
            'big_purchases': _number(big.aggregate(total=Sum('base_amount'))['total']),
            'loan_repayments': _number(found['loan_repayments'].aggregate(total=Sum('base_amount'))['total']),
            'saved': _number(saved.savings),
            'savings_rate_percent': float(saved.rate_rounded(1)),
            f'spent_by_{group_by}': groups[:100],
            'note': 'spent is everyday spending net of refunds; big_purchases are listed apart.',
        }

    data = user_cached(user.id, 'connector_summary', (params.urlencode(), group_by, str(timezone.localdate())), 60, build)
    return data, len(data[f'spent_by_{group_by}'])


BUDGET_PROPERTIES = {'month': {'type': 'string', 'description': "YYYY-MM. Default: the current budget month."}}


def get_budget_status(user, arguments):
    """The Budgets page's figures for one month."""
    _only(arguments, BUDGET_PROPERTIES)
    today = timezone.localtime().date()
    month = arguments.get('month')
    if month is None:
        month = current_budget_month(user, today)
    else:
        month = _date(f'{month}-01' if isinstance(month, str) else month, 'month (YYYY-MM)')
    page = build_budget_page(user, month, today)
    keep = ('month', 'start', 'end', 'phase', 'total', 'spent', 'remaining', 'over_by', 'percent', 'unbudgeted_spent',
            'days_left', 'safe_to_spend_per_day', 'pace_state')
    data = {key: page[key] for key in keep}
    data['currency'] = user.profile.currency
    data['categories'] = [
        {key: row[key] for key in ('name', 'limit', 'spent', 'remaining', 'over_by', 'percent', 'status')}
        for row in page['categories'][:150]
    ]
    return data, len(data['categories'])


TOOLS = [
    Tool('get_context', 'Today, currency and budget month',
         "Today's date, the person's currency and the first and last day of their current budget month (it follows "
         'their salary day). Call this first when a question says "this month".', get_context),
    Tool('list_accounts', 'Accounts and balances',
         'The active accounts with their current balances.', list_accounts, ('accounts',)),
    Tool('list_categories', 'Categories',
         'The names of the expense categories and income types.', list_categories, ('transactions', 'budgets')),
    Tool('search_transactions', 'Search transactions',
         'Individual transactions, newest first, filtered by dates, words, type, account or category. For totals use '
         'spending_summary instead of adding up rows.', search_transactions, ('transactions',), SEARCH_PROPERTIES),
    Tool('spending_summary', 'Spending, income and savings',
         'Totals of spending, income and savings for a period, with spending broken down by category, month or '
         'account.', spending_summary, ('transactions',), SUMMARY_PROPERTIES),
    Tool('get_budget_status', 'Budget status',
         "Each category's budget, what has been spent and what is left, for one month.", get_budget_status,
         ('budgets',), BUDGET_PROPERTIES),
]


def available(granted, may_write=False):
    return [t for t in TOOLS if t.allowed(granted) and (may_write or not t.writes)]


def find(name):
    return next((t for t in TOOLS if t.name == name), None)

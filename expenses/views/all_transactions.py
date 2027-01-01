from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import (
    BigIntegerField,
    Case,
    CharField,
    DecimalField,
    F,
    Max,
    Min,
    Q,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Cast, Concat
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.generic import ListView

from connector.added import mark

from .. import holdings_service as hs
from ..cache_utils import user_cached
from ..ledger_read_service import LedgerReadService
from ..models import CAPITAL_INFLOW_SUBTYPES, Account, CapitalEvent, capital_account_sign, Expense, HoldingTransaction, Income, LoanDisbursement, LoanRepayment, Transfer
from ..refunds import net_sum
from ..savings import LINKED_REFUND, savings_from_querysets, user_counts_loan_payments
from ..transfer_kinds import investing, kind_annotation
from ..utils import get_exchange_rate
from ..filters.definitions import ALL_TRANSACTIONS_FILTERS
from ..periods import get_cycle_context, resolve_period
from .mixins import FilterSheetCountMixin, HtmxPartialTemplateMixin
from .utils import apply_date_filters


def _say_in_the_users_language(tx):
    """Words the database query builds in English (it also searches them) are translated for showing."""
    kind = tx.get('type')
    if kind == 'INCOME':
        tx['cat'] = str(dict(Income.SOURCE_TYPE_CHOICES).get(tx['cat'], tx['cat']))
    elif kind == 'LOAN':
        tx['tx_description'] = _('Loan repayment - %(name)s') % {'name': tx['cat']}
    elif kind == 'LOAN_RECEIVED':
        tx['tx_description'] = _('Loan received - %(name)s') % {'name': tx['cat']}
    elif kind in ('INVESTMENT_SALE', 'INVESTMENT_BUY'):
        sold = kind == 'INVESTMENT_SALE'
        name = tx['tx_description'].removeprefix('Sold ' if sold else 'Bought ')
        tx['tx_description'] = (_('Sold %(name)s') if sold else _('Bought %(name)s')) % {'name': name}
        tx['cat'] = _('Investment sale') if sold else _('Investment purchase')


def _says(query, *words):
    """Is the search in one of these words the page shows, in English or in the person's language?"""
    query = query.lower()
    return any(query in str(w).lower() for w in words)


def loan_rows_matching(query, *words):
    """Loan rows are titled "Loan repayment - Car Loan": both halves can be searched, together or on their own."""
    if _says(query, *words):
        return ~Q(pk__in=[])
    names = [query] + [query[len(str(w)):].lstrip(' -') for w in words if query.lower().startswith(str(w).lower())]
    match = Q()
    for name in names:
        match |= Q(loan__name__icontains=name)
    return match


def capital_rows_matching(query):
    """Big purchases of a type whose name, as shown on the row, has the search in it."""
    from django.utils.translation import override
    with override('en'):
        english = {code: str(label) for code, label in CapitalEvent.SUBTYPE_CHOICES}
    codes = [code for code, label in CapitalEvent.SUBTYPE_CHOICES if _says(query, code, label, english[code])]
    return Q(subtype__in=codes)


def filtered_querysets(user, params, search_notes=True):
    """One queryset per kind of money movement, narrowed by the page's filters (``params`` reads like request.GET).

    Shared with the assistant connector (connector/tools.py), so both find the same rows. The connector passes
    ``search_notes=False``: it never sends private notes, so a search must not reveal what is in them either."""
    # 1. Normalize Expenses
    expenses = Expense.objects.filter(user=user).annotate(
        uuid_str=Cast(F('uuid'), output_field=CharField()),
        type=Cast(Value('EXPENSE'), output_field=CharField()),
        cat=Cast(F('category'), output_field=CharField()),
        acc=Cast(F('account__name'), output_field=CharField()),
        unified_amount=Cast(F('base_amount'), output_field=DecimalField(max_digits=15, decimal_places=2)),
        tx_description=Cast(F('description'), output_field=CharField()),
        loan_pk=Cast(Value(None), output_field=CharField()),
        source_account_id=Cast(F('account_id'), output_field=BigIntegerField()),
        target_account_id=Cast(Value(None), output_field=BigIntegerField()),
        transfer_kind=Cast(Value(''), output_field=CharField()),
    )

    # 2. Normalize Incomes
    incomes = Income.objects.filter(user=user).annotate(
        uuid_str=Cast(F('uuid'), output_field=CharField()),
        type=Cast(Value('INCOME'), output_field=CharField()),
        cat=Cast(F('source_type'), output_field=CharField()),
        acc=Cast(F('account__name'), output_field=CharField()),
        unified_amount=Cast(F('base_amount'), output_field=DecimalField(max_digits=15, decimal_places=2)),
        tx_description=Cast(F('description'), output_field=CharField()),
        loan_pk=Cast(Value(None), output_field=CharField()),
        source_account_id=Cast(F('account_id'), output_field=BigIntegerField()),
        target_account_id=Cast(Value(None), output_field=BigIntegerField()),
        transfer_kind=Cast(Value(''), output_field=CharField()),
    )

    # 3. Normalize Transfers
    transfers = Transfer.objects.filter(user=user).annotate(
        uuid_str=Cast(F('uuid'), output_field=CharField()),
        type=Cast(Value('TRANSFER'), output_field=CharField()),
        cat=Cast(Value('Transfer'), output_field=CharField()),
        acc=Cast(Concat(F('from_account__name'), Value(' → '), F('to_account__name'), output_field=CharField()), output_field=CharField()),
        unified_amount=Cast(F('converted_amount'), output_field=DecimalField(max_digits=15, decimal_places=2)),
        tx_description=Cast(F('description'), output_field=CharField()),
        loan_pk=Cast(Value(None), output_field=CharField()),
        source_account_id=Cast(F('from_account_id'), output_field=BigIntegerField()),
        target_account_id=Cast(F('to_account_id'), output_field=BigIntegerField()),
        transfer_kind=kind_annotation(),
    )

    # 4. Normalize Loan Repayments
    loan_repayments = LoanRepayment.objects.filter(loan__user=user).annotate(
        uuid_str=Cast(F('uuid'), output_field=CharField()),
        type=Cast(Value('LOAN'), output_field=CharField()),
        cat=Cast(F('loan__name'), output_field=CharField()),
        acc=Cast(F('from_account__name'), output_field=CharField()),
        unified_amount=Cast(F('base_amount'), output_field=DecimalField(max_digits=15, decimal_places=2)),
        tx_description=Cast(Concat(Value('Loan repayment - '), F('loan__name'), output_field=CharField()), output_field=CharField()),
        loan_pk=Cast(F('loan__uuid'), output_field=CharField()),
        source_account_id=Cast(F('from_account_id'), output_field=BigIntegerField()),
        target_account_id=Cast(Value(None), output_field=BigIntegerField()),
        transfer_kind=Cast(Value(''), output_field=CharField()),
    )

    # 4b. Loan amounts received: money in for an account that is neither income nor spending (never in the totals)
    loan_received = LoanDisbursement.active.filter(loan__user=user).annotate(
        uuid_str=Cast(F('uuid'), output_field=CharField()),
        type=Cast(Value('LOAN_RECEIVED'), output_field=CharField()),
        cat=Cast(F('loan__name'), output_field=CharField()),
        acc=Cast(F('account__name'), output_field=CharField()),
        unified_amount=Cast(F('base_amount'), output_field=DecimalField(max_digits=15, decimal_places=2)),
        tx_description=Cast(Concat(Value('Loan received - '), F('loan__name'), output_field=CharField()), output_field=CharField()),
        loan_pk=Cast(F('loan__uuid'), output_field=CharField()),
        source_account_id=Cast(F('account_id'), output_field=BigIntegerField()),
        target_account_id=Cast(Value(None), output_field=BigIntegerField()),
        transfer_kind=Cast(Value(''), output_field=CharField()),
    )

    # 4c. Investments sold or bought: units turned into cash, or a purchase noted without money moving from an account.
    #     Not income and not spending, so (like loan amounts received) they never enter the totals. A purchase paid by a
    #     transfer is that transfer's row already, and an opening position is only what the holding started with.
    #     (loan_pk carries the holding to link to)
    # An account kept in another currency shows its amounts in the user's own, like every other row here.
    base_currency = getattr(getattr(user, 'profile', None), 'currency', None) or '₹'
    other_currencies = set(Account.objects.filter(user=user).exclude(currency=base_currency)
                           .values_list('currency', flat=True).distinct())
    rate_cases = []
    for code in other_currencies:
        try:
            rate_cases.append(When(holding__account__currency=code, then=Value(get_exchange_rate(code, base_currency))))
        except Exception:
            continue            # no rate to be had: that account's rows show their own amounts

    def converted(field):
        if not rate_cases:
            return Cast(F(field), output_field=DecimalField(max_digits=15, decimal_places=2))
        return Cast(F(field) * Case(*rate_cases, default=Value(Decimal('1')), output_field=DecimalField(max_digits=18, decimal_places=8)),
                    output_field=DecimalField(max_digits=15, decimal_places=2))

    def holding_rows(queryset, kind, label):
        return queryset.annotate(
            uuid_str=Cast(F('id'), output_field=CharField()),
            type=Cast(Value(kind), output_field=CharField()),
            cat=Cast(Value(label), output_field=CharField()),
            acc=Cast(F('holding__account__name'), output_field=CharField()),
            unified_amount=converted('amount'),
            tx_description=Cast(Concat(Value('Sold ' if kind == 'INVESTMENT_SALE' else 'Bought '), F('holding__instrument_name'),
                                       output_field=CharField()), output_field=CharField()),
            loan_pk=Cast(F('holding_id'), output_field=CharField()),
            source_account_id=Cast(F('holding__account_id'), output_field=BigIntegerField()),
            target_account_id=Cast(Value(None), output_field=BigIntegerField()),
            transfer_kind=Cast(Value(''), output_field=CharField()),
        )

    mine = HoldingTransaction.objects.filter(holding__account__user=user)
    holding_sales = holding_rows(mine.filter(kind=HoldingTransaction.SELL), 'INVESTMENT_SALE', 'Investment sale')
    holding_buys = holding_rows(
        mine.filter(kind=HoldingTransaction.BUY, transfer__isnull=True).exclude(note__in=hs.opening_notes()),
        'INVESTMENT_BUY', 'Investment purchase')

    # 5. Normalize Capital Events
    capital_events = CapitalEvent.objects.filter(user=user).annotate(
        uuid_str=Cast(F('uuid'), output_field=CharField()),
        type=Cast(Value('CAPITAL_EVENT'), output_field=CharField()),
        cat=Cast(
            Case(
                *[When(subtype=k, then=Value(str(v))) for k, v in CapitalEvent.SUBTYPE_CHOICES],
                default=Value('Other'),
                output_field=CharField()
            ),
            output_field=CharField()
        ),
        acc=Cast(F('account__name'), output_field=CharField()),
        unified_amount=Cast(F('base_amount'), output_field=DecimalField(max_digits=15, decimal_places=2)),
        tx_description=Cast(F('note'), output_field=CharField()),
        loan_pk=Cast(F('linked_loan__uuid'), output_field=CharField()),
        source_account_id=Cast(F('account_id'), output_field=BigIntegerField()),
        target_account_id=Cast(Value(None), output_field=BigIntegerField()),
        # (the one column left empty for a big purchase carries whether it brought money in: a gift received)
        transfer_kind=Case(When(subtype__in=CAPITAL_INFLOW_SUBTYPES, then=Value('INFLOW')),
                           When(subtype='investment_loss', then=Value('INVESTMENT_LOSS')), default=Value(''),
                           output_field=CharField()),
    )

    # Handle filtering
    search_query = (params.get('search') or '').strip()
    asked_accounts = [a for a in params.getlist('account') if a]
    selected_accounts = [a for a in asked_accounts if a.isdecimal()]      # (an account that is no number is ignored, as on the other lists)
    selected_amounts = [a for a in params.getlist('amount_range') if a]
    if not selected_amounts and params.get('amount_range'):
        selected_amounts = [params.get('amount_range')]

    # Apply time period filters
    asked = SimpleNamespace(user=user, GET=params)
    expenses = apply_date_filters(expenses, asked)
    incomes = apply_date_filters(incomes, asked)
    transfers = apply_date_filters(transfers, asked)
    loan_repayments = apply_date_filters(loan_repayments, asked)
    loan_received = apply_date_filters(loan_received, asked)
    capital_events = apply_date_filters(capital_events, asked)
    holding_sales = apply_date_filters(holding_sales, asked)
    holding_buys = apply_date_filters(holding_buys, asked)

    # Filter querysets individually before union if possible, or filter the union
    # Filtering individual querysets is more efficient
    if search_query:
        expenses = expenses.filter(Q(description__icontains=search_query) | Q(category__icontains=search_query))
        incomes = incomes.filter(Q(description__icontains=search_query) | Q(source__icontains=search_query) | Q(source_type__icontains=search_query))
        transfers = transfers.filter(Q(description__icontains=search_query) | Q(from_account__name__icontains=search_query)
                                     | Q(to_account__name__icontains=search_query))
        loan_repayments = loan_repayments.filter(loan_rows_matching(search_query, 'Loan repayment', (_('Loan repayment - %(name)s') % {'name': ''}).strip(' -')))
        in_note = Q(note__icontains=search_query) if search_notes else Q(pk__in=[])
        loan_received = loan_received.filter(loan_rows_matching(search_query, 'Loan received', (_('Loan received - %(name)s') % {'name': ''}).strip(' -')) | in_note)
        capital_events = capital_events.filter(capital_rows_matching(search_query) | in_note)
        holding_sales = holding_sales.filter(Q(tx_description__icontains=search_query) | in_note)
        holding_buys = holding_buys.filter(Q(tx_description__icontains=search_query) | in_note)

    if selected_accounts:
        expenses = expenses.filter(account_id__in=selected_accounts)
        incomes = incomes.filter(account_id__in=selected_accounts)
        transfers = transfers.filter(Q(from_account_id__in=selected_accounts) | Q(to_account_id__in=selected_accounts))
        loan_repayments = loan_repayments.filter(from_account_id__in=selected_accounts)
        loan_received = loan_received.filter(account_id__in=selected_accounts)
        capital_events = capital_events.filter(account_id__in=selected_accounts)
        holding_sales = holding_sales.filter(holding__account_id__in=selected_accounts)
        holding_buys = holding_buys.filter(holding__account_id__in=selected_accounts)

    # Only expenses and capital events have a category, so a category filter leaves just those two
    selected_categories = [c for c in params.getlist('category') if c]
    if selected_categories:
        expenses = expenses.filter(category__in=selected_categories)
        capital_events = capital_events.filter(category__in=selected_categories)
        incomes = incomes.none()
        transfers = transfers.none()
        loan_repayments = loan_repayments.none()
        loan_received = loan_received.none()
        holding_sales = holding_sales.none()
        holding_buys = holding_buys.none()

    if selected_amounts:
        from ..filters.definitions import filter_amount_range
        expenses = filter_amount_range(expenses, selected_amounts)
        incomes = filter_amount_range(incomes, selected_amounts)
        transfers = filter_amount_range(transfers, selected_amounts)
        loan_repayments = filter_amount_range(loan_repayments, selected_amounts)
        loan_received = filter_amount_range(loan_received, selected_amounts)
        capital_events = filter_amount_range(capital_events, selected_amounts)
        holding_sales = filter_amount_range(holding_sales, selected_amounts)
        holding_buys = filter_amount_range(holding_buys, selected_amounts)

    return {
        'expenses': expenses,
        'incomes': incomes,
        'transfers': transfers,
        'loan_repayments': loan_repayments,
        'loan_received': loan_received,
        'capital_events': capital_events,
        'holding_sales': holding_sales,
        'holding_buys': holding_buys,
    }


def combined(filtered_qs, selected_types, sort_by):
    """The chosen kinds as one sorted list of rows."""
    expenses = filtered_qs['expenses']
    incomes = filtered_qs['incomes']
    transfers = filtered_qs['transfers']
    loan_repayments = filtered_qs['loan_repayments']
    loan_received = filtered_qs['loan_received']
    capital_events = filtered_qs['capital_events']
    holding_sales = filtered_qs['holding_sales']
    holding_buys = filtered_qs['holding_buys']

    # Filter by Transaction Type
    active_qs = []
    if not selected_types:
        active_qs = [expenses, incomes, transfers, loan_repayments, loan_received, capital_events, holding_sales, holding_buys]
    else:
        if 'EXPENSE' in selected_types: active_qs.append(expenses)
        if 'INCOME' in selected_types: active_qs.append(incomes)
        # "Transfers" is both kinds; the two kinds can be asked for on their own
        if 'TRANSFER' in selected_types or {'INVESTMENT', 'ACCOUNT_TRANSFER'} <= set(selected_types):
            active_qs.append(transfers)
        elif 'INVESTMENT' in selected_types:
            active_qs.append(transfers.filter(investing()))
        elif 'ACCOUNT_TRANSFER' in selected_types:
            active_qs.append(transfers.exclude(investing()))
        if 'LOAN' in selected_types: active_qs.append(loan_repayments)
        if 'LOAN_RECEIVED' in selected_types: active_qs.append(loan_received)
        if 'CAPITAL_EVENT' in selected_types: active_qs.append(capital_events)
        if 'INVESTMENT_SALE' in selected_types: active_qs.append(holding_sales)
        if 'INVESTMENT_BUY' in selected_types:
            # money put into investments is the transfer that paid for it; a purchase noted without one is its own row
            active_qs.append(holding_buys)
            if not ({'TRANSFER', 'INVESTMENT'} & set(selected_types)):
                active_qs.append(transfers.filter(investing()))

    if not active_qs:
        return Expense.objects.none()

    # Combine using Union
    # Django union() requires all querysets to have exactly the same fields in the same order.
    # SQLite disallows ORDER BY inside UNION subqueries, so clear ordering first.
    normalized_qs = [
        qs.values(
            'date', 'created_at', 'tx_description', 'type', 'cat', 'acc', 
            'unified_amount', 'loan_pk', 'source_account_id', 'target_account_id', 'transfer_kind', 
            pk=F('uuid_str')
        ).order_by() 
        for qs in active_qs
    ]

    queryset = normalized_qs[0].union(*normalized_qs[1:])

    # Apply sorting
    if sort_by == 'date_asc':
        queryset = queryset.order_by('date', 'created_at', 'pk')      # (a fixed order for ties: pages would otherwise repeat and skip rows)
    elif sort_by == 'amount_desc':
        queryset = queryset.order_by('-unified_amount', '-date', '-created_at', 'pk')
    elif sort_by == 'amount_asc':
        queryset = queryset.order_by('unified_amount', '-date', '-created_at', 'pk')
    else:
        queryset = queryset.order_by('-date', '-created_at', 'pk')

    return queryset


class AllTransactionsListView(FilterSheetCountMixin, HtmxPartialTemplateMixin, LoginRequiredMixin, ListView):
    template_name = 'expenses/all_transactions.html'
    htmx_template_name = 'expenses/partials/_transaction_list.html'
    context_object_name = 'transactions'
    paginate_by = 25

    def _build_filtered_querysets(self):
        return filtered_querysets(self.request.user, self.request.GET)

    def _get_filtered_querysets(self):
        """Builds the five per-type querysets (expenses, incomes, transfers, loan_repayments, capital_events)
        with search/account/amount/date filters applied. Single source of truth, called by both
        get_queryset() (for the unioned/paginated list) and get_context_data() (for the summary stats),
        so the two can never diverge again. Cached on self per request."""
        if not hasattr(self, '_cached_filtered_querysets'):
            self._cached_filtered_querysets = self._build_filtered_querysets()
        return self._cached_filtered_querysets

    def get_queryset(self):
        filtered_qs = self._get_filtered_querysets()
        selected_types = [t for t in self.request.GET.getlist('type') if t]
        return combined(filtered_qs, selected_types, self.request.GET.get('sort', 'date_desc'))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        
        context['filter_config'] = ALL_TRANSACTIONS_FILTERS
        search_query = self.request.GET.get('search') or ''
        selected_types = [t for t in self.request.GET.getlist('type') if t]
        selected_accounts = [a for a in self.request.GET.getlist('account') if a]
        if not selected_accounts and self.request.GET.get('account'):
            selected_accounts = [self.request.GET.get('account')]
        selected_amounts = [a for a in self.request.GET.getlist('amount_range') if a]
        if not selected_amounts and self.request.GET.get('amount_range'):
            selected_amounts = [self.request.GET.get('amount_range')]

        time_period = self.request.GET.get('time_period', 'this_month')
        start_date = self.request.GET.get('start_date') or ''
        end_date = self.request.GET.get('end_date') or ''

        applied_filters = {}
        if selected_types:
            applied_filters['type'] = selected_types
        if selected_accounts:
            applied_filters['account'] = selected_accounts
        selected_categories = [c for c in self.request.GET.getlist('category') if c]
        if selected_categories:
            applied_filters['category'] = selected_categories
        if selected_amounts:
            applied_filters['amount_range'] = selected_amounts

        period = resolve_period(
            user=user,
            time_period=time_period,
            start_date=start_date,
            end_date=end_date,
        )
        cycle_ctx = get_cycle_context(user=user)

        context['applied_state'] = {
            'search': search_query,
            'time_period': time_period,
            'start_date': start_date,
            'end_date': end_date,
            'sort': self.request.GET.get('sort', 'date_desc'),
            'filters': applied_filters,
            'cycle_active': cycle_ctx['cycle_active'],
            'salary_date': cycle_ctx['salary_date'],
            'cycle_range': cycle_ctx['cycle_range'],
            'prev_cycle_range': cycle_ctx['prev_cycle_range'],
            'calendar_month_range': cycle_ctx['calendar_month_range'],
            'last_month_range': cycle_ctx['last_month_range'],
            'last_3_months_range': cycle_ctx['last_3_months_range'],
            'today_range': cycle_ctx['today_range'],
            'this_year_range': cycle_ctx['this_year_range'],
            'cycle_day': cycle_ctx['cycle_day'],
            'cycle_total_days': cycle_ctx['cycle_total_days'],
            'cycle_pct': cycle_ctx['cycle_pct'],
            'is_current_period_cycle': period.is_cycle,
        }
        context['salary_cycle_active'] = cycle_ctx['cycle_active']
        context['salary_cycle_range'] = cycle_ctx['cycle_range']
        context['salary_date'] = cycle_ctx['salary_date']


        def build_figures():
            figures = {}
            filtered_qs = self._get_filtered_querysets()
            expenses = filtered_qs['expenses']
            incomes = filtered_qs['incomes']
            transfers = filtered_qs['transfers']
            loan_repayments = filtered_qs['loan_repayments']
            capital_events = filtered_qs['capital_events']
            from django.db.models import Count

            # (spent is net of refunds; income leaves out the entries that pay back an expense or a capital event: the
            # same definition the savings figure below uses)
            exp_stats = expenses.aggregate(cnt=Count('uuid'), total=net_sum())
            inc_stats = incomes.aggregate(cnt=Count('uuid'), total=Sum('base_amount'),
                                          linked=Sum('base_amount', filter=LINKED_REFUND))
            inc_stats['total'] = (inc_stats['total'] or 0) - (inc_stats['linked'] or 0)
            trf_stats = transfers.aggregate(cnt=Count('uuid'), total=Sum('converted_amount'))
            # the two kinds of transfer apart: money put into investments, and money moved between a person's own accounts
            kinds = transfers.order_by().aggregate(
                invest_cnt=Count('uuid', filter=investing()), invest_total=Sum('converted_amount', filter=investing()),
                account_cnt=Count('uuid', filter=~investing()), account_total=Sum('converted_amount', filter=~investing()))
            loan_stats = loan_repayments.aggregate(cnt=Count('uuid'), total=Sum('base_amount'))
            cap_stats = capital_events.aggregate(cnt=Count('uuid'), total=Sum('base_amount', filter=~Q(subtype__in=CAPITAL_INFLOW_SUBTYPES)))

            figures['expense_count'] = exp_stats['cnt'] or 0
            figures['income_count'] = inc_stats['cnt'] or 0
            figures['transfer_count'] = trf_stats['cnt'] or 0
            figures['loan_count'] = loan_stats['cnt'] or 0
            figures['capital_event_count'] = cap_stats['cnt'] or 0

            figures['expense_amount'] = exp_stats['total'] or 0
            figures['income_amount'] = inc_stats['total'] or 0
            figures['transfer_amount'] = trf_stats['total'] or 0
            figures['investment_count'] = kinds['invest_cnt'] or 0
            figures['investment_amount'] = kinds['invest_total'] or 0
            figures['account_transfer_count'] = kinds['account_cnt'] or 0
            figures['account_transfer_amount'] = kinds['account_total'] or 0
            figures['loan_amount'] = loan_stats['total'] or 0
            figures['capital_event_amount'] = cap_stats['total'] or 0

            # Net remaining and its rate come from the single savings definition (expenses/savings.py),
            # applied to whatever the active filters left on the page.
            savings_result = savings_from_querysets(incomes, expenses, loan_repayments, capital_events,
                                                    count_loan_payments=user_counts_loan_payments(user))
            net_remaining = savings_result.savings
            figures['net_remaining'] = net_remaining
            # what Home and Analytics call spent: the cost of loans is in it
            figures['spent_amount'] = savings_result.spending
            figures['spent_loans'] = (savings_result.loan_interest + savings_result.debt_repaid if savings_result.count_loan_payments
                                      else savings_result.loan_interest)
            figures['spent_loan_payments'] = savings_result.count_loan_payments
            figures['net_saved'] = net_remaining
            figures['savings_rate'] = float(savings_result.rate_rounded(1))
            return figures

        # The counts, totals and savings of everything the filters let through take a handful of queries; they only change
        # when the person saves something, so they are kept until then (and for at most ten minutes).
        context.update(user_cached(user.id, 'alltx_figures_2',
                                   (sorted(self.request.GET.lists()), str(timezone.localdate())), 600, build_figures))

        # What stands over the list, on a phone and on a computer, is about what the list shows, so a type filter leaves out
        # the other kinds (the figures above are of everything the other filters let through).
        kinds_shown = {
            'expense': {'EXPENSE'}, 'income': {'INCOME'}, 'investment': {'TRANSFER', 'INVESTMENT', 'INVESTMENT_BUY'},
            'account_transfer': {'TRANSFER', 'ACCOUNT_TRANSFER'}, 'loan': {'LOAN'}, 'capital_event': {'CAPITAL_EVENT'},
        }
        phone = {}
        for kind, types in kinds_shown.items():
            shown = not selected_types or bool(types & set(selected_types))
            for part in ('count', 'amount'):
                phone[f'{kind}_{part}'] = context[f'{kind}_{part}'] if shown else 0
        # (with a type chosen, only that type is shown, and the figure is about what is shown)
        loans = context['spent_loans'] if not selected_types and context['spent_loans'] >= 1 else 0
        phone['spent_amount'] = context['spent_amount'] if not selected_types else phone['expense_amount']
        phone['spent_loans'], phone['spent_loan_payments'] = loans, context['spent_loan_payments']
        phone['has_figure'] = not selected_types or any(phone[f'{kind}_count'] for kind in kinds_shown)
        # The kinds with no figure of their own (a loan's money coming in, units bought or sold) are rows of the list too, so
        # they belong in the total: it is the number of entries.
        context['filtered_count'] = context['paginator'].count
        phone['other_count'] = max(context['filtered_count'] - sum(phone[f'{kind}_count'] for kind in kinds_shown), 0)
        context['phone'] = phone

        # Convert transactions to list and calculate CC running balance
        tx_list = list(context.get('transactions', []))

        # The accounts the rows name, so the list can link each one to its page (one query for the whole page)
        account_ids = {tx.get(key) for tx in tx_list for key in ('source_account_id', 'target_account_id') if tx.get(key)}
        accounts_by_id = {
            row['id']: row for row in Account.objects.filter(user=user, id__in=account_ids).values('id', 'uuid', 'name')
        }
        for tx in tx_list:
            tx['source_account'] = accounts_by_id.get(tx.get('source_account_id'))
            tx['target_account'] = accounts_by_id.get(tx.get('target_account_id'))
            _say_in_the_users_language(tx)
        
        # 1. Identify CREDIT_CARD accounts of this user
        cc_accounts = Account.objects.filter(user=user, account_type='CREDIT_CARD')
        cc_account_ids = set(cc_accounts.values_list('id', flat=True))
        cc_accounts_dict = {acc.id: acc for acc in cc_accounts}
        
        # 2. Check if there are any transfers to credit card accounts in the page's transactions
        target_cc_ids = set()
        for tx in tx_list:
            if tx.get('type') == 'TRANSFER' and tx.get('target_account_id') in cc_account_ids:
                target_cc_ids.add(tx.get('target_account_id'))
                
        # 3. Calculate running balances for those credit card accounts in bulk
        if target_cc_ids:
            cc_balances_map = {}
            target_cc_accounts = cc_accounts.filter(id__in=target_cc_ids)
            current_balances = LedgerReadService.get_account_balances(target_cc_accounts)
            
            # Fetch all transactions for target CCs in bulk
            acc_expenses = Expense.objects.filter(user=user, account_id__in=target_cc_ids).values('uuid', 'date', 'created_at', 'amount', 'currency', 'account_id')
            acc_incomes = Income.objects.filter(user=user, account_id__in=target_cc_ids).values('uuid', 'date', 'created_at', 'amount', 'currency', 'account_id')
            acc_transfers_out = Transfer.objects.filter(user=user, from_account_id__in=target_cc_ids).values('uuid', 'date', 'created_at', 'amount', 'from_account_id')
            acc_transfers_in = Transfer.objects.filter(user=user, to_account_id__in=target_cc_ids).select_related('from_account')
            acc_loan_repayments = LoanRepayment.objects.filter(loan__user=user, from_account_id__in=target_cc_ids).select_related('loan')
            acc_capital_events = CapitalEvent.objects.filter(user=user, account_id__in=target_cc_ids, include_in_net_worth=True).values('uuid', 'date', 'created_at', 'amount', 'currency', 'account_id', 'subtype')
            
            # Group transactions by CC account in memory
            tx_by_cc = {cc_id: [] for cc_id in target_cc_ids}
            
            for e in acc_expenses:
                cc_id = e['account_id']
                cc_account = cc_accounts_dict[cc_id]
                amt = e['amount']
                if e['currency'] != cc_account.currency:
                    rate = get_exchange_rate(e['currency'], cc_account.currency)
                    amt = (amt * rate).quantize(Decimal('0.01'))
                tx_by_cc[cc_id].append({
                    'pk': str(e['uuid']).replace('-', ''),
                    'type': 'EXPENSE',
                    'date': e['date'],
                    'created_at': e['created_at'],
                    'net_change': -amt
                })
                
            for i in acc_incomes:
                cc_id = i['account_id']
                cc_account = cc_accounts_dict[cc_id]
                amt = i['amount']
                if i['currency'] != cc_account.currency:
                    rate = get_exchange_rate(i['currency'], cc_account.currency)
                    amt = (amt * rate).quantize(Decimal('0.01'))
                tx_by_cc[cc_id].append({
                    'pk': str(i['uuid']).replace('-', ''),
                    'type': 'INCOME',
                    'date': i['date'],
                    'created_at': i['created_at'],
                    'net_change': amt
                })
                
            for t in acc_transfers_out:
                cc_id = t['from_account_id']
                tx_by_cc[cc_id].append({
                    'pk': str(t['uuid']).replace('-', ''),
                    'type': 'TRANSFER_OUT',
                    'date': t['date'],
                    'created_at': t['created_at'],
                    'net_change': -t['amount']
                })
                
            for t in acc_transfers_in:
                cc_id = t.to_account_id
                cc_account = cc_accounts_dict[cc_id]
                amt = t.amount
                if t.from_account.currency != cc_account.currency:
                    rate = get_exchange_rate(t.from_account.currency, cc_account.currency)
                    amt = (amt * rate).quantize(Decimal('0.01'))
                tx_by_cc[cc_id].append({
                    'pk': str(t.uuid).replace('-', ''),
                    'type': 'TRANSFER',
                    'date': t.date,
                    'created_at': t.created_at,
                    'net_change': amt
                })
                
            for lr in acc_loan_repayments:
                cc_id = lr.from_account_id
                cc_account = cc_accounts_dict[cc_id]
                amt = lr.amount
                if lr.loan.currency != cc_account.currency:
                    rate = get_exchange_rate(lr.loan.currency, cc_account.currency)
                    amt = (amt * rate).quantize(Decimal('0.01'))
                tx_by_cc[cc_id].append({
                    'pk': str(lr.uuid).replace('-', ''),
                    'type': 'LOAN',
                    'date': lr.date,
                    'created_at': lr.created_at,
                    'net_change': -amt
                })
                
            for ce in acc_capital_events:
                cc_id = ce['account_id']
                cc_account = cc_accounts_dict[cc_id]
                amt = ce['amount']
                if ce['currency'] != cc_account.currency:
                    rate = get_exchange_rate(ce['currency'], cc_account.currency)
                    amt = (amt * rate).quantize(Decimal('0.01'))
                tx_by_cc[cc_id].append({
                    'pk': str(ce['uuid']).replace('-', ''),
                    'type': 'CAPITAL_EVENT',
                    'date': ce['date'],
                    'created_at': ce['created_at'],
                    'net_change': capital_account_sign(ce['subtype']) * amt
                })
                
            # Calculate running balances chronologically backward for each account
            for cc_id in target_cc_ids:
                current_balance = current_balances.get(cc_id, Decimal('0.00'))
                all_cc_tx = tx_by_cc[cc_id]
                
                # Sort chronologically descending
                all_cc_tx.sort(key=lambda x: (x['date'], x['created_at'] or x['date'], x['pk']), reverse=True)
                
                running = current_balance
                for tx_item in all_cc_tx:
                    cc_balances_map[(cc_id, tx_item['type'], tx_item['pk'])] = running
                    running -= tx_item['net_change']
            
            # Enrich tx_list with running balances
            for tx in tx_list:
                if tx.get('type') == 'TRANSFER' and tx.get('target_account_id') in target_cc_ids:
                    cc_id = tx.get('target_account_id')
                    cc_account = cc_accounts_dict.get(cc_id)
                    if cc_account:
                        balance_key = (cc_id, 'TRANSFER', str(tx.get('pk')).replace('-', ''))
                        if balance_key in cc_balances_map:
                            tx['cc_balance_after_payment'] = cc_balances_map[balance_key]
                            tx['to_account_name'] = cc_account.name
                            tx['to_account_currency'] = cc_account.currency
                            
        # A phone's transaction sheet says how an expense was paid (one query for the page)
        expense_ids = [tx['pk'] for tx in tx_list if tx.get('type') == 'EXPENSE']
        if expense_ids:
            names = dict(Expense._meta.get_field('payment_method').flatchoices)
            paid = {uid.hex: str(names.get(method, method)) for uid, method in Expense.objects.filter(user=user, uuid__in=expense_ids).values_list('uuid', 'payment_method')}
            for tx in tx_list:
                if tx.get('type') == 'EXPENSE':
                    tx['payment_method'] = paid.get(str(tx['pk']).replace('-', ''))

        # ...and which funds a transfer bought (one query for the page)
        transfer_ids = [tx['pk'] for tx in tx_list if tx.get('type') == 'TRANSFER']
        if transfer_ids:
            funds = {}
            for part in HoldingTransaction.objects.filter(transfer__user=user, transfer__uuid__in=transfer_ids).select_related('holding', 'transfer').order_by('pk'):
                funds.setdefault(part.transfer.uuid.hex, []).append(part)
            for tx in tx_list:
                if tx.get('type') == 'TRANSFER':
                    tx['funds'] = funds.get(str(tx['pk']).replace('-', ''))

        context['transactions'] = mark(user, tx_list)            # (which ones a connected AI added)
        context['today'] = timezone.localdate()
        context['yesterday'] = context['today'] - timedelta(days=1)
        context['phone_filter_count'] = len(applied_filters) + (self.request.GET.get('sort', 'date_desc') != 'date_desc')

        # Total amount (Base Currency) - reuse pre-calculated section sums to save 5 DB queries
        context['filtered_amount'] = (
            context['expense_amount'] +
            context['income_amount'] +
            context['transfer_amount'] +
            context['loan_amount'] +
            context['capital_event_amount']
        )


        # Selected values
        context['selected_types'] = selected_types
        context['search_query'] = search_query or ''
        context['time_period'] = time_period
        context['start_date'] = start_date or ''
        context['end_date'] = end_date or ''
        sort_by = self.request.GET.get('sort', 'date_desc')
        context['sort_by'] = sort_by
        context['current_sort'] = sort_by

        # Calculate active filters count
        active_filters = 0
        if search_query:
            active_filters += 1
        if time_period != 'this_month':
            active_filters += 1
        if selected_types:
            active_filters += 1
        if selected_accounts:
            active_filters += 1
        if selected_amounts:
            active_filters += 1
        if sort_by and sort_by != 'date_desc':
            active_filters += 1
        context['active_filters_count'] = active_filters


        # Prev/Next month logic removed since we are moving to relative pills

        return context

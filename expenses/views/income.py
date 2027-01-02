import calendar
from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Case, Count, DecimalField, F, Sum, Value, When
from django.db.models.functions import TruncMonth
from django.http import Http404
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from expenses.views.utils import get_safe_redirect_url

from ..forms import IncomeForm
from ..models import INCOME_GROUP_TYPES, Income, RecurringTransaction
from ..money_sheet import from_query
from ..posthog_utils import ph_capture
from ..savings import LINKED_REFUND
from ..services_recurring import RecurringService, ScheduleLimitReached, schedule_limit_message
from ..phone_rows import income_rows
from .mixins import (PhoneListMixin, 
    FilterSheetCountMixin,
    HtmxPartialTemplateMixin,
    RecurringTransactionMixin,
    UUIDOrIntLookupMixin,
)
from ..filters import INCOME_FILTERS, apply_filter_config
from .utils import apply_date_filters, one_off_description, own_entry


class IncomeListView(PhoneListMixin, FilterSheetCountMixin, HtmxPartialTemplateMixin, LoginRequiredMixin, RecurringTransactionMixin, ListView):
    model = Income
    template_name = 'expenses/income_list.html'
    htmx_template_name = 'expenses/partials/_income_list.html'
    phone_rows = staticmethod(income_rows)
    context_object_name = 'incomes'
    paginate_by = 20

    def get_queryset(self):
        base_qs = Income.objects.filter(user=self.request.user).select_related('account', 'refund_for_capital_event', 'refund_for_expense')
        queryset, self.applied_state = apply_filter_config(base_qs, self.request, INCOME_FILTERS)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['filter_config'] = INCOME_FILTERS
        context['applied_state'] = getattr(self, 'applied_state', {})

        from ..models import CURRENCY_CHOICES, Account
        context['currency_choices'] = CURRENCY_CHOICES
        context['accounts'] = Account.objects.filter(user=self.request.user, is_active=True)
        
        # Get active recurring sources and their frequencies for this user
        recurring_data = {
            rt.source: rt.frequency 
            for rt in RecurringTransaction.objects.filter(
                user=self.request.user,
                transaction_type='INCOME',
                is_active=True
            )
        }
        context['recurring_data'] = recurring_data
        
        # Calculate stats and totals by group type for the filtered queryset in a single DB query
        filtered_queryset = self.object_list
        earned_types = INCOME_GROUP_TYPES['EARNED']
        passive_types = INCOME_GROUP_TYPES['PASSIVE']
        one_off_types = INCOME_GROUP_TYPES['ONE_OFF']

        # (money that pays back an expense or a capital event is not income: it is left out of these totals, as on the
        # dashboard and the all-transactions page)
        stats = filtered_queryset.aggregate(
            count=Count('id'),
            total=Sum('base_amount', filter=~LINKED_REFUND),
            earned=Sum(Case(When(source_type__in=earned_types, then=F('base_amount')), default=Value(Decimal('0.00')), output_field=DecimalField()), filter=~LINKED_REFUND),
            passive=Sum(Case(When(source_type__in=passive_types, then=F('base_amount')), default=Value(Decimal('0.00')), output_field=DecimalField()), filter=~LINKED_REFUND),
            one_off=Sum(Case(When(source_type__in=one_off_types, then=F('base_amount')), default=Value(Decimal('0.00')), output_field=DecimalField()), filter=~LINKED_REFUND),
        )
        context['filtered_count'] = stats['count']
        context['filtered_amount'] = stats['total'] or Decimal('0.00')
        context['earned_total'] = stats['earned'] or Decimal('0.00')
        context['passive_total'] = stats['passive'] or Decimal('0.00')
        context['one_off_total'] = stats['one_off'] or Decimal('0.00')

        # Calculate monthly earned income for the last 6 months (chronological)
        current_date = timezone.localdate()
        months = []
        y, m = current_date.year, current_date.month
        for _ in range(6):
            months.append((y, m))
            m -= 1
            if m == 0:
                m = 12
                y -= 1
        months.reverse()
        
        start_year, start_month = months[0]
        end_year, end_month = months[-1]
        start_dt = date(start_year, start_month, 1)
        end_dt = date(end_year, end_month, calendar.monthrange(end_year, end_month)[1])

        monthly_totals_qs = Income.objects.filter(
            user=self.request.user,
            source_type__in=INCOME_GROUP_TYPES['EARNED'],
            date__gte=start_dt,
            date__lte=end_dt
        ).annotate(
            month_trunc=TruncMonth('date')
        ).values('month_trunc').annotate(
            total=Sum('base_amount')
        )
        
        monthly_totals_map = {}
        for item in monthly_totals_qs:
            dt = item['month_trunc'].date() if hasattr(item['month_trunc'], 'date') else item['month_trunc']
            monthly_totals_map[(dt.year, dt.month)] = item['total'] or Decimal('0.00')

        sparkline_data = []
        for year, month in months:
            total = monthly_totals_map.get((year, month), Decimal('0.00'))
            month_name = calendar.month_name[month][:3]
            sparkline_data.append({
                'month_name': f"{month_name} '{str(year)[2:]}",
                'amount': float(total)
            })
            
        width = 120
        height = 30
        max_amount = max(item['amount'] for item in sparkline_data)
        min_amount = min(item['amount'] for item in sparkline_data)
        
        points = []
        for idx, item in enumerate(sparkline_data):
            x = idx * (width / 5.0)
            if max_amount == min_amount:
                y = height / 2.0
            else:
                y = height - ((item['amount'] - min_amount) / (max_amount - min_amount)) * (height - 4) - 2
            points.append((x, y))
            item['x'] = x
            item['y'] = y
            
        path_d = ""
        if points:
            path_d = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in points)
            
        # Set filter context values
        context['source_types'] = self.request.GET.getlist('source_type')
        context['income_groups'] = self.request.GET.getlist('income_group')
        context['time_period'] = self.request.GET.get('time_period', 'this_month')
        context['start_date'] = self.request.GET.get('start_date', '')
        context['end_date'] = self.request.GET.get('end_date', '')
        context['search_query'] = self.request.GET.get('search', '')
        
        sort_by = self.request.GET.get('sort', 'date_desc')
        context['sort_by'] = sort_by
        context['current_sort'] = sort_by
        
        # Calculate active filters count
        active_filters = 0
        if context['search_query']:
            active_filters += 1
        if context['time_period'] != 'this_month':
            active_filters += 1
        if context['source_types']:
            active_filters += 1
        if context['income_groups']:
            active_filters += 1
        if sort_by and sort_by != 'date_desc':
            active_filters += 1
        context['active_filters_count'] = active_filters
            
        context['sparkline_path'] = path_d
        context['sparkline_data'] = sparkline_data

        context['filter_form'] = {
            'date_from': getattr(self, 'date_from', ''),
            'date_to': getattr(self, 'date_to', ''),
            'source_types': self.request.GET.getlist('source_type'),
            'income_groups': self.request.GET.getlist('income_group'),
        }
        # An empty list means "nothing matches" unless there is no income at all
        context['has_income'] = bool(context['object_list']) or Income.objects.filter(user=self.request.user).exists()
        return context

def _create_recurring_from_income(request, form):
    """
    Helper to create an active recurring transaction from an income form if requested.
    Emits appropriate info message whether newly created or already existing.
    """
    if not form.cleaned_data.get('add_to_recurring'):
        return None

    # Keep one active recurring INCOME schedule per source and refresh its details.
    existing = RecurringTransaction.objects.filter(
        user=request.user,
        transaction_type='INCOME',
        source=form.instance.source,
        is_active=True,
    ).first()
    duplicate_warning = _(
        "Your income was saved, but a recurring schedule with the same amount, description and "
        "start date already exists, so no new schedule was created."
    )
    if existing:
        existing.amount = form.instance.amount
        existing.currency = form.instance.currency
        existing.account = form.instance.account
        existing.description = form.instance.description
        existing.frequency = form.cleaned_data.get('frequency')
        existing.start_date = form.instance.date
        existing.last_processed_date = RecurringService.last_due_before_today(
            form.instance.date,
            form.cleaned_data.get('frequency'),
        )
        try:
            with transaction.atomic():
                existing.save(update_fields=[
                    'amount',
                    'currency',
                    'account',
                    'description',
                    'frequency',
                    'start_date',
                    'last_processed_date',
                    'updated_at',
                ])
        except IntegrityError:
            messages.warning(request, duplicate_warning)
            return None
        messages.info(request, _("Recurring income schedule updated."))
        return existing

    try:
        with transaction.atomic():
            rt = RecurringService.make_recurring(
                request.user,
                'INCOME',
                form.instance.amount,
                form.instance.currency,
                form.instance.account,
                form.instance.description,
                form.cleaned_data.get('frequency'),
                form.instance.date,
                source=form.instance.source,
            )
    except ScheduleLimitReached:
        messages.warning(request, schedule_limit_message())
        return None
    except IntegrityError:
        # The schedule uniqueness rule ignores `source`, so another source can collide.
        messages.warning(request, duplicate_warning)
        return None
    messages.info(request, _("A recurring income subscription has also been created."))
    return rt


class IncomeCreateView(LoginRequiredMixin, CreateView):
    model = Income
    form_class = IncomeForm
    template_name = 'expenses/income_form.html'
    success_url = reverse_lazy('income-list')

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs(); kwargs['user'] = self.request.user
        return kwargs

    def get_initial(self):
        """The "Add refund" action on a capital event links here with ?refund_for=<event>: open the form as a refund
        for that event, in its currency and account. Anything that is not the user's own event is ignored."""
        initial = super().get_initial()
        past = own_entry(Income, self.request)          # "Add again": the same details, with today's date
        if past is not None:
            initial.update({'amount': past.amount, 'currency': past.currency, 'account': past.account_id, 'source_type': past.source_type, 'description': one_off_description(past.description)})
        raw = self.request.GET.get('refund_for')
        if raw:
            from ..models import CapitalEvent
            from .utils import get_object_by_uuid_or_pk
            try:
                event = get_object_by_uuid_or_pk(CapitalEvent, raw, user=self.request.user)
            except (Http404, ValueError, ValidationError):
                event = None
            if event is not None and not event.is_deleted:
                initial.update({'source_type': 'Refund / Reimbursement', 'refund_for_capital_event': event.pk,
                                'currency': event.currency, 'account': event.account_id})
                if event.note:
                    initial['description'] = event.note[:200]
        sent = from_query(self.request, 'income')
        initial.update(sent)       # what was filled in on the Add income sheet
        # "Add the interest you earned" on a deposit that has matured links with ?account=<account>&source_type=...
        raw_account = self.request.GET.get('account')
        if raw_account and 'refund_for_capital_event' not in initial:
            from ..models import Account
            from .utils import get_object_by_uuid_or_pk
            try:
                account = get_object_by_uuid_or_pk(Account, raw_account, user=self.request.user)
            except (Http404, ValueError, ValidationError):
                account = None
            if account is not None:
                initial.update({'account': account.pk, 'currency': sent.get('currency', account.currency)})
            wanted = self.request.GET.get('source_type')
            if wanted in dict(Income.SOURCE_TYPE_CHOICES):
                initial['source_type'] = wanted
            if account is not None and wanted == 'Investment Returns' and 'description' not in initial:
                initial['description'] = str(_('Interest earned on %(account)s') % {'account': account.name})[:200]
        # ...and "Add refund" on an expense links with ?refund_for_expense=<expense>
        raw_expense = self.request.GET.get('refund_for_expense')
        if raw_expense and 'refund_for_capital_event' not in initial:
            from ..models import Expense
            from .utils import get_object_by_uuid_or_pk
            try:
                expense = get_object_by_uuid_or_pk(Expense, raw_expense, user=self.request.user)
            except (Http404, ValueError, ValidationError):
                expense = None
            if expense is not None and not expense.is_deleted:
                initial.update({'source_type': 'Refund / Reimbursement', 'refund_for_expense': expense.pk,
                                'currency': expense.currency, 'account': expense.account_id})
                if expense.description:
                    initial['description'] = expense.description[:200]
        return initial

    def form_valid(self, form):
        form.instance.user = self.request.user
        try:
            response = super().form_valid(form)
        except IntegrityError:
            messages.error(self.request, _("This income entry already exists for the same date, amount, currency, and source."))
            return self.form_invalid(form)
        except (RuntimeError, ValidationError):
            messages.error(self.request, _("Unable to save income because currency conversion failed or data is invalid."))
            return self.form_invalid(form)

        ph_capture(self.request.user, 'income_created', {
            'currency': self.object.currency,
            'source_type': self.object.source_type or '',
            'has_account': bool(self.object.account_id),
        })
        messages.success(self.request, _("Income record added successfully!"), extra_tags='art-income')
        
        _create_recurring_from_income(self.request, form)
            
        return response

    def get_success_url(self):
        next_url = self.request.POST.get('next') or self.request.GET.get('next')
        if next_url:
            return get_safe_redirect_url(self.request, next_url, super().get_success_url())
        return super().get_success_url()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['next_url'] = self.request.POST.get('next') or self.request.GET.get('next') or ''
        return context

class IncomeUpdateView(LoginRequiredMixin, UUIDOrIntLookupMixin, UpdateView):
    model = Income
    form_class = IncomeForm
    template_name = 'expenses/income_form.html'
    success_url = reverse_lazy('income-list')

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs(); kwargs['user'] = self.request.user
        return kwargs

    def get_queryset(self): return Income.objects.filter(user=self.request.user)

    def get_success_url(self):
        next_url = self.request.POST.get('next') or self.request.GET.get('next')
        if next_url:
            return get_safe_redirect_url(self.request, next_url, super().get_success_url())
        return super().get_success_url()

    def form_valid(self, form):
        try:
            response = super().form_valid(form)
            ph_capture(self.request.user, 'income_updated', {
                'currency': self.object.currency,
            })
            messages.success(self.request, _("Income record updated successfully!"))
            _create_recurring_from_income(self.request, form)
            return response
        except IntegrityError:
            messages.error(self.request, _("This income entry already exists."))
            return self.form_invalid(form)
        except (RuntimeError, ValidationError):
            messages.error(self.request, _("Unable to update income because currency conversion failed or data is invalid."))
            return self.form_invalid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['next_url'] = self.request.POST.get('next') or self.request.GET.get('next') or ''
        return context

class IncomeDeleteView(LoginRequiredMixin, UUIDOrIntLookupMixin, DeleteView):
    model = Income
    def get_queryset(self): return Income.objects.filter(user=self.request.user)

    def form_valid(self, form):
        messages.success(self.request, _("Income record deleted successfully."))
        ph_capture(self.request.user, 'income_deleted', {})
        return super().form_valid(form)

    def get_success_url(self):
        next_url = self.request.GET.get('next') or self.request.POST.get('next')
        return get_safe_redirect_url(self.request, next_url, str(reverse_lazy('income-list')))

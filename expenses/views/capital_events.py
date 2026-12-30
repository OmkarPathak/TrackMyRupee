
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, DecimalField, F, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.generic import DeleteView, ListView, View

from expenses.views.utils import get_safe_redirect_url

from ..filters.definitions import CAPITAL_EVENT_FILTERS
from ..filters.engine import apply_filter_config
from ..forms import CapitalEventForm
from ..models import Account, CapitalEvent, Category, Expense, Income, Loan, still_there
from ..services import LoanService
from ..templatetags.digit_filters import ind_comma
from ..plan_locks import open_loans
from ..posthog_utils import ph_capture
from .mixins import FilterSheetCountMixin, HtmxPartialTemplateMixin, UUIDOrIntLookupMixin, phone_filter_count
from .utils import (
    apply_date_filters,
    get_object_by_uuid_or_pk,
    redirect_to_uuid_url_if_needed,
)


def _find_source_expense(user, raw_id):
    """The user's expense behind a "?from_expense=" link (numeric id or uuid), else None.

    Junk values from a hand-edited URL must not crash the page.
    """
    if not raw_id:
        return None
    try:
        return get_object_by_uuid_or_pk(Expense, raw_id, user=user)
    except (Http404, ValueError, ValidationError):
        return None


def refunded_total_subquery():
    """What has been paid back against each capital event (base currency): the income entries linked to it. A
    subquery, not a join, so the list's own totals are never multiplied by the number of refunds."""
    refunds = (Income.objects.filter(refund_for_capital_event=OuterRef('pk'), is_deleted=False)
               .order_by().values('refund_for_capital_event').annotate(total=Sum('base_amount')).values('total'))
    return Coalesce(Subquery(refunds, output_field=DecimalField(max_digits=15, decimal_places=2)),
                    Value(0), output_field=DecimalField(max_digits=15, decimal_places=2))


class CapitalEventListView(FilterSheetCountMixin, HtmxPartialTemplateMixin, LoginRequiredMixin, ListView):
    model = CapitalEvent
    template_name = 'expenses/capital_event_list.html'
    htmx_template_name = 'expenses/partials/_capital_event_list.html'
    context_object_name = 'events'
    paginate_by = 20

    def get_queryset(self):
        base_qs = (CapitalEvent.objects.filter(user=self.request.user).select_related('account', 'linked_loan')
                   .annotate(refunded_total=refunded_total_subquery())
                   .annotate(net_total=F('base_amount') - F('refunded_total')))
        queryset, self.applied_state = apply_filter_config(base_qs, self.request, CAPITAL_EVENT_FILTERS)
        return queryset

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        
        filtered_queryset = self.object_list
        stats = filtered_queryset.aggregate(count=Count('id'), total=Sum('base_amount'))
        ctx['filtered_count'] = stats['count']
        ctx['filtered_amount'] = stats['total'] or 0

        applied_state = getattr(self, 'applied_state', {})
        ctx['filter_config'] = CAPITAL_EVENT_FILTERS
        ctx['applied_state'] = applied_state


        time_period = applied_state.get('time_period') or self.request.GET.get('time_period', 'this_month')
        start_date = applied_state.get('start_date') or self.request.GET.get('start_date', '')
        end_date = applied_state.get('end_date') or self.request.GET.get('end_date', '')
        search_query = applied_state.get('search') or self.request.GET.get('search', '')

        selected_filters = applied_state.get('filters', {})
        selected_subtypes = selected_filters.get('subtype')
        if selected_subtypes is None:
            raw_subtypes = self.request.GET.getlist('subtype')
            if not raw_subtypes and self.request.GET.get('subtype'):
                raw_subtypes = [self.request.GET.get('subtype')]
            selected_subtypes = [s for s in raw_subtypes if s]

        ctx['time_period'] = time_period
        ctx['start_date'] = start_date or ''
        ctx['end_date'] = end_date or ''
        ctx['search_query'] = search_query
        ctx['selected_subtypes'] = selected_subtypes
        ctx['selected_subtype'] = selected_subtypes[0] if selected_subtypes else ''
        ctx['subtype_choices'] = CapitalEvent.SUBTYPE_CHOICES

        active_filters = len(selected_filters)
        if search_query:
            active_filters += 1
        if time_period != 'this_month':
            active_filters += 1
        ctx['active_filters_count'] = active_filters
        ctx['today'] = timezone.localdate()
        ctx['yesterday'] = ctx['today'] - timedelta(days=1)
        ctx['phone_filter_count'] = phone_filter_count(applied_state)

        return ctx


def _prefill_from_query(request):
    """What the New Expense form carries over when someone logs a big purchase as a Capital Event instead: the
    date, currency, account, note and category they had entered. Anything that does not check out is left out."""
    from datetime import date as _date

    out = {}
    raw_date = request.GET.get('date')
    if raw_date:
        try:
            out['date'] = _date.fromisoformat(raw_date)
        except ValueError:
            pass
    if request.GET.get('currency') in dict(CapitalEvent._meta.get_field('currency').choices):
        out['currency'] = request.GET['currency']
    account = request.GET.get('account', '')
    if account.isdigit() and Account.objects.filter(pk=int(account), user=request.user).exists():
        out['account'] = int(account)
    note = (request.GET.get('note') or '').strip()
    if note:
        out['note'] = note[:500]
    category = (request.GET.get('category') or '').strip()
    if category and Category.objects.filter(user=request.user, name=category).exists():
        out['category'] = category
    return out


class CapitalEventCreateView(LoginRequiredMixin, View):
    template_name = 'expenses/capital_event_form.html'

    def _get_form(self, request, data=None):
        return CapitalEventForm(data, user=request.user)

    def get(self, request):
        # Support pre-fill from "convert expense" flow
        initial = {}
        expense_id = request.GET.get('from_expense')
        src = _find_source_expense(request.user, expense_id)
        if src:
            initial = {
                'amount': src.amount,
                'date': src.date,
                'currency': src.currency,
                'account': src.account_id,
                'note': src.description,
                'subtype': 'other',
            }
        
        if 'amount' in request.GET:
            initial['amount'] = request.GET.get('amount')
        if 'subtype' in request.GET:
            initial['subtype'] = request.GET.get('subtype')
        wanted_loan = request.GET.get('loan', '')
        if wanted_loan:
            try:
                loan = get_object_by_uuid_or_pk(Loan, wanted_loan, user=request.user)
            except Http404:
                loan = None
            if loan and loan.is_active and not request.user.profile.is_loan_locked(loan):
                initial['linked_loan'] = loan.pk
        initial.update(_prefill_from_query(request))

        form = CapitalEventForm(initial=initial, user=request.user)
        return render(request, self.template_name, {
            'form': form,
            'from_expense_id': expense_id,
            'user_loans': open_loans(request.user),
        })

    def post(self, request):
        form = CapitalEventForm(request.POST, user=request.user)
        from_expense_id = request.POST.get('from_expense_id')
        if form.is_valid():
            try:
                with transaction.atomic():
                    event = form.save(commit=False)
                    event.user = request.user
                    event.save()
                    _apply_prepayment(request, event)

                    # Optionally delete the original expense after conversion
                    if from_expense_id and request.POST.get('delete_source_expense') == '1':
                        source_expense = _find_source_expense(request.user, from_expense_id)
                        if source_expense:
                            source_expense.delete()
                            messages.info(request, _("Original expense deleted after conversion."))

                messages.success(request, _("Big purchase recorded successfully."))
                ph_capture(request.user, 'capital_event_created', {'subtype': getattr(event, 'subtype', '')})
                return redirect('capital-event-list')
            except (RuntimeError, ValidationError):
                messages.error(request, _("Unable to save big purchase because currency conversion failed or data is invalid."))
                return render(request, self.template_name, {
                    'form': form,
                    'from_expense_id': from_expense_id,
                    'user_loans': open_loans(request.user),
                })

        return render(request, self.template_name, {
            'form': form,
            'from_expense_id': from_expense_id,
            'user_loans': open_loans(request.user),
        })


def _apply_prepayment(request, event, was=None):
    """Carry out the choice made on a loan prepayment (the loan's end, or its EMI) and say what changed. ``was`` is the event
    as it stood before an edit: what it had done is put back first."""
    if was is not None:
        LoanService.revert_prepayment_effect(was)
    plan = LoanService.apply_prepayment_effect(event)
    event.save(update_fields=['prepay_months_cut', 'prepay_emi_before', 'prepay_emi_after'])
    if not plan:
        return
    cur = event.linked_loan.currency
    if event.prepay_effect == 'term':
        messages.info(request, ngettext(
            'Your EMI stays %(currency)s%(emi)s and the loan now ends %(months)s month sooner.',
            'Your EMI stays %(currency)s%(emi)s and the loan now ends %(months)s months sooner.', plan['cut']) % {
            'currency': cur, 'emi': ind_comma(plan['new_emi'], cur), 'months': plan['cut']} if plan['cut'] else
            _("Your EMI stays %(currency)s%(emi)s. This payment is too small to bring the end date forward by a month.") % {
                'currency': cur, 'emi': ind_comma(plan['new_emi'], cur)})
    else:
        messages.info(request, _("Your EMI is now %(currency)s%(emi)s (it was %(currency)s%(before)s) and the loan ends when it did.") % {
            'currency': cur, 'emi': ind_comma(plan['new_emi'], cur), 'before': ind_comma(plan['emi_before'], cur)})


def _event_refund_context(event):
    """The refunds linked to one capital event (newest first) with what they add up to, for its edit page."""
    refunds = list(Income.objects.filter(refund_for_capital_event=event, is_deleted=False)
                   .select_related('account').order_by('-date', '-id'))
    refunded = sum((r.base_amount for r in refunds), Decimal('0'))
    return {'refunds': refunds, 'refunded_total': refunded, 'net_total': event.base_amount - refunded}


class CapitalEventUpdateView(LoginRequiredMixin, View):
    template_name = 'expenses/capital_event_form.html'

    def get_object(self, pk, user):
        return get_object_by_uuid_or_pk(CapitalEvent, pk, user=user)

    def get(self, request, pk):
        event = self.get_object(pk, request.user)
        redirect_response = redirect_to_uuid_url_if_needed(request, event)
        if redirect_response:
            return redirect_response
        form = CapitalEventForm(instance=event, user=request.user)
        next_url = request.GET.get('next', '')
        return render(request, self.template_name, {
            'form': form,
            'event': event,
            **_event_refund_context(event),
            'user_loans': open_loans(request.user),
            'next_url': next_url,
        })

    def post(self, request, pk):
        event = self.get_object(pk, request.user)
        form = CapitalEventForm(request.POST, instance=event, user=request.user)
        if form.is_valid():
            try:
                with transaction.atomic():
                    was = None
                    CapitalEvent.objects.select_related(None).select_for_update().get(pk=event.pk)      # (one change at a time)
                    if {'amount', 'linked_loan', 'prepay_effect', 'subtype'} & set(form.changed_data):
                        was = CapitalEvent.objects.get(pk=event.pk)                 # (as it stands now: what it did is put back before it is saved again)
                    form.save()
                    if was is not None and (event.prepay_effect or was.prepay_months_cut or was.prepay_emi_after is not None):
                        _apply_prepayment(request, event, was=was)
                messages.success(request, _("Big purchase updated."))
                ph_capture(request.user, 'capital_event_updated', {})
                next_url = request.POST.get('next') or request.GET.get('next')
                return redirect(get_safe_redirect_url(request, next_url, reverse_lazy('capital-event-list')))
            except (RuntimeError, ValidationError):
                messages.error(request, _("Unable to update big purchase because currency conversion failed or data is invalid."))
                next_url = request.POST.get('next') or request.GET.get('next') or ''
                return render(request, self.template_name, {
                    'form': form,
                    'event': event,
                    **_event_refund_context(event),
                    'user_loans': open_loans(request.user),
                    'next_url': next_url,
                })

        next_url = request.POST.get('next') or request.GET.get('next') or ''
        return render(request, self.template_name, {
            'form': form,
            'event': event,
            **_event_refund_context(event),
            'user_loans': open_loans(request.user),
            'next_url': next_url,
        })


class CapitalEventDeleteView(LoginRequiredMixin, UUIDOrIntLookupMixin, DeleteView):
    model = CapitalEvent
    template_name = 'expenses/capital_event_confirm_delete.html'
    success_url = reverse_lazy('capital-event-list')

    def get_queryset(self):
        return CapitalEvent.objects.filter(user=self.request.user)

    def form_valid(self, form):
        # Django 4+ deletes through form_valid on POST; a custom delete() is never called.
        with transaction.atomic():
            if not still_there(self.object):
                return redirect(self.get_success_url())              # (sent twice: the loan must not get its months back twice)
            messages.success(self.request, _("Big purchase deleted."))
            ph_capture(self.request.user, 'capital_event_deleted', {})
            LoanService.revert_prepayment_effect(self.object)        # (a prepayment that moved the loan's end or EMI puts them back)
            return super().form_valid(form)

    def get_success_url(self):
        next_url = self.request.GET.get('next') or self.request.POST.get('next')
        if next_url:
            return get_safe_redirect_url(self.request, next_url, reverse_lazy('capital-event-list'))
        return reverse_lazy('capital-event-list')


class CapitalEventConvertToExpenseView(LoginRequiredMixin, View):
    """Convert a CapitalEvent back to a regular Expense (type conversion without data loss)."""

    def post(self, request, pk):
        event = get_object_by_uuid_or_pk(CapitalEvent, pk, user=request.user)
        if event.account_sign > 0:
            # A gift received brought money in; as an expense it would take the same amount out.
            messages.error(request, _("A gift you received brought money in, so it cannot be turned into an expense."))
            return redirect('capital-event-list')
        if not (event.account_id and event.include_in_net_worth):
            # An expense must always be charged to an account; this event never moved one.
            messages.error(request, _("Choose an account and turn on 'Include in Cash Flow / Net Worth' for this purchase first, so the expense is charged to an account."))
            return redirect('capital-event-list')
        if not request.user.profile.can_add_expense(event.date):
            messages.error(request, _("You have reached the monthly expense limit for your plan, so this purchase cannot be converted to an expense. Upgrade to add more."))
            return redirect('capital-event-list')
        try:
            with transaction.atomic():
                if not still_there(event):
                    return redirect('expense-list')                  # (sent twice: the first one made the expense)
                expense = Expense(
                    user=request.user,
                    date=event.date,
                    amount=event.amount,
                    currency=event.currency,
                    description=event.note or event.get_subtype_display(),
                    category=event.category or event.get_subtype_display(),
                    account=event.account,
                )
                expense.save()
                LoanService.revert_prepayment_effect(event)
                event.delete()
            messages.success(request, _("Big purchase converted to a regular expense."))
            ph_capture(request.user, 'capital_event_converted_to_expense', {})
            return redirect('expense-list')
        except (RuntimeError, ValidationError):
            messages.error(request, _("Unable to convert big purchase because currency conversion failed or data is invalid."))
            next_url = request.POST.get('next') or request.GET.get('next') or request.META.get('HTTP_REFERER')
            if next_url:
                return redirect(get_safe_redirect_url(request, next_url, reverse_lazy('capital-event-list')))
            return redirect('capital-event-list')


def capital_event_loans_ajax(request):
    """AJAX endpoint: return the user's active loans as JSON for dynamic loan dropdown."""
    if not request.user.is_authenticated:
        return JsonResponse({'loans': []})
    loans = open_loans(request.user).values('id', 'name', 'loan_type')
    return JsonResponse({'loans': list(loans)})

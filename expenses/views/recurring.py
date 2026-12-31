from datetime import date, timedelta

from django.http import JsonResponse
from django.utils import timezone

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from expenses.views.utils import get_safe_redirect_url

from ..filters import RECURRING_FILTERS, apply_filter_config
from ..forms import RecurringTransactionForm
from ..models import RecurringTransaction
from ..plan_locks import Waiting
from ..posthog_utils import ph_capture
from ..recurring_prefill import prefill
from ..recurring_utils import FIXED_COST_TYPES, calculate_recurring_equivalents
from finance_tracker.plans import get_limit
from .mixins import (
    phone_filter_count,
    HtmxPartialTemplateMixin,
    RecurringTransactionMixin,
    UUIDOrIntLookupMixin,
    process_user_recurring_transactions,
)


# Everything that takes money out on a schedule gets a "renewing soon" heads-up (income does not).
RENEWING_TYPES = ('EXPENSE', 'TRANSFER', 'CAPITAL', 'LOAN', 'INSURANCE_PREMIUM')
# Types that count as a running cost on the list totals (and where deleting "saves" money).
COST_TYPES_EXCLUDED = ('TRANSFER', 'INCOME')


class RecurringTransactionListView(HtmxPartialTemplateMixin, LoginRequiredMixin, RecurringTransactionMixin, ListView):
    model = RecurringTransaction
    template_name = 'expenses/recurring_transaction_list.html'
    htmx_template_name = 'expenses/partials/_recurring_transaction_list.html'
    context_object_name = 'recurring_transactions'
    filter_expenses_only = False

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return RecurringTransaction.objects.none()
        base_qs = RecurringTransaction.objects.filter(user=self.request.user).select_related(
            'account',
            'from_account',
            'to_account',
            'loan',
        ).prefetch_related('fund_splits__holding')
        if self.filter_expenses_only:
            base_qs = base_qs.filter(transaction_type__in=['EXPENSE', 'TRANSFER', 'LOAN', 'CAPITAL'])
        base_qs = base_qs.order_by('-created_at')

        queryset, self.applied_state = apply_filter_config(base_qs, self.request, RECURRING_FILTERS)
        return queryset

    def get(self, request, *args, **kwargs):
        if request.GET.get('count_only'):        # the phone's filter sheet counts what the first tab would list
            rows = self.get_queryset()
            if not request.GET.get('status'):
                rows = rows.filter(is_active=True)
            return JsonResponse({'count': rows.count()})
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        all_transactions = self.object_list
        today = timezone.localdate()
        context['today'] = today
        context['tomorrow'] = today + timedelta(days=1)
        
        # Split into Active and Cancelled
        # We sort active subs by creation date to determine which ones are locked
        active_subs = [t for t in all_transactions if t.is_active]
        active_subs.sort(key=lambda x: (x.created_at or today, x.id or 0)) # Fallback to ID if created_at is null
        
        profile = self.request.user.profile
        limit = get_limit(profile.active_tier, 'recurring_transactions')
        if limit == -1:
            for sub in active_subs:
                sub.is_locked, sub.waiting_for = False, None
        else:
            # One on an account or a loan the plan has locked records nothing: the list says so, and it can be moved to another
            # account. It does not count towards the plan's number.
            waiting, counted = Waiting(self.request.user), 0
            for sub in active_subs:
                sub.waiting_for = waiting.on(sub)
                sub.is_locked = sub.waiting_for is None and counted >= limit
                counted += sub.waiting_for is None

        cancelled_subs = [t for t in all_transactions if not t.is_active]

        # Calculate Totals (Monthly & Yearly): only running costs, the same set the "fixed costs" insight uses
        total_monthly = 0
        total_yearly = 0
        
        for sub in active_subs:
            if sub.transaction_type not in FIXED_COST_TYPES:
                continue
            total_monthly += sub.monthly_equivalent
            total_yearly += sub.yearly_equivalent

        # Identify "Renewing Soon" (This Month)
        renewing_soon = []
        renewals_count = 0
        
        for sub in active_subs:
            next_date = sub.next_due_date
            if next_date:
                sub.annotated_next_date = next_date
                sub.annotated_days_until = (next_date - today).days
            else:
                sub.annotated_next_date = None
                sub.annotated_days_until = 999999
            
            # Determine urgency
            is_renewing = False
            if sub.annotated_next_date and sub.transaction_type in RENEWING_TYPES:
                if sub.annotated_days_until <= 30: # Show mostly anything coming up soon
                     is_renewing = True
            
            if is_renewing:
                renewing_soon.append(sub)
                renewals_count += 1
            
        renewing_soon.sort(key=lambda x: x.annotated_days_until)

        # Sort active and cancelled subs
        applied_state = getattr(self, 'applied_state', {})
        sort_by = applied_state.get('sort', 'next_date_asc')
        if sort_by == 'amount_desc':
            active_subs.sort(key=lambda x: x.base_amount or x.amount, reverse=True)
            cancelled_subs.sort(key=lambda x: x.base_amount or x.amount, reverse=True)
        elif sort_by == 'amount_asc':
            active_subs.sort(key=lambda x: x.base_amount or x.amount)
            cancelled_subs.sort(key=lambda x: x.base_amount or x.amount)
        elif sort_by == 'name_asc':
            active_subs.sort(key=lambda x: (x.description or '').lower())
            cancelled_subs.sort(key=lambda x: (x.description or '').lower())
        else: # next_date_asc
            active_subs.sort(key=lambda x: x.annotated_days_until)
            cancelled_subs.sort(key=lambda x: (x.next_due_date or date.max))

        applied_filters = applied_state.get('filters', {})
        selected_status = applied_filters.get('status', [None])[0] if 'status' in applied_filters else None

        context['filter_config'] = RECURRING_FILTERS
        context['applied_state'] = applied_state
        context['current_status'] = selected_status
        context['phone_filter_count'] = phone_filter_count(applied_state, RECURRING_FILTERS.default_sort)

        context.update({
            'active_subs': active_subs,
            'cancelled_subs': cancelled_subs,
            'renewing_soon': renewing_soon,
            'renewals_count': renewals_count,
            'total_monthly_cost': total_monthly,
            'total_yearly_cost': total_yearly,
            'total_daily_cost': total_yearly / 365 if total_yearly else 0,
        })
        
        # Nudge context for upgrade banner (use is_plus/is_pro to respect subscription expiry)
        active_count = len(active_subs)
        
        if limit != -1:
            if profile.active_tier == 'PLUS':
                upgrade_tier = 'PRO'
            else:
                upgrade_tier = 'PLUS'
            context['nudge_current'] = active_count
            context['nudge_limit'] = limit
            context['nudge_feature_name'] = 'recurring transactions'
            context['nudge_upgrade_tier'] = upgrade_tier
            context['nudge_at_limit'] = active_count >= limit
            # Free users: always show nudge (they have 0 limit)
            # Plus users: show when >= 60% of limit
            if limit == 0:
                context['show_nudge'] = True
            else:
                context['show_nudge'] = active_count >= max(1, int(limit * 0.6))
        
        context['is_limit_reached'] = not profile.can_add_recurring()
        context['current_limit'] = float('inf') if limit == -1 else limit
        
        return context



class RecurringTransactionCreateView(LoginRequiredMixin, CreateView):
    model = RecurringTransaction
    form_class = RecurringTransactionForm
    template_name = 'expenses/recurring_transaction_form.html'
    success_url = reverse_lazy('recurring-list')
    
    def get_initial(self):
        initial = super().get_initial()
        description = self.request.GET.get('description')
        amount = self.request.GET.get('amount')
        if description:
            initial['description'] = description
        if amount:
            initial['amount'] = amount
        # "Make recurring" in a transaction's menu: start from that transaction
        from_transaction, self.prefill_note = prefill(self.request.user, self.request.GET)
        if from_transaction:
            initial.update(from_transaction)
        return initial

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.profile.can_add_recurring():
            messages.error(request, _("Subscription limit reached. Please upgrade."))
            return redirect('pricing')
        return super().dispatch(request, *args, **kwargs)
    
    def form_valid(self, form):
        form.instance.user = self.request.user
        # Prevent exact duplicate recurring transactions
        dup = RecurringTransaction.objects.filter(
            user=self.request.user,
            transaction_type=form.instance.transaction_type,
            amount=form.instance.amount,
            currency=form.instance.currency,
            description=form.instance.description,
            frequency=form.instance.frequency,
            start_date=form.instance.start_date,
            account=form.instance.account,
            from_account=form.instance.from_account,
            to_account=form.instance.to_account,
            category=form.instance.category,
            source=form.instance.source,
            loan=form.instance.loan,
            is_active=True,
        ).exists()

        if dup:
            messages.warning(self.request, _("A recurring transaction with the same details already exists."))
            return self.form_invalid(form)

        try:
            with transaction.atomic():
                response = super().form_valid(form)
        except IntegrityError:
            # Lost a race against the database uniqueness rule
            messages.warning(self.request, _("A recurring transaction with the same details already exists."))
            return self.form_invalid(form)
        messages.success(self.request, _("Recurring transaction created successfully!"))
        process_user_recurring_transactions(self.request.user, force=True)
        ph_capture(self.request.user, 'recurring_created', {'transaction_type': self.object.transaction_type, 'frequency': self.object.frequency})
        return response
    
    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs(); kwargs['user'] = self.request.user
        return kwargs

    def get_success_url(self):
        next_url = self.request.POST.get('next') or self.request.GET.get('next')
        if next_url:
            return get_safe_redirect_url(self.request, next_url, super().get_success_url())
        return super().get_success_url()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['next_url'] = self.request.POST.get('next') or self.request.GET.get('next') or ''
        context['prefill_note'] = getattr(self, 'prefill_note', None) if self.request.method == 'GET' else None
        return context

class RecurringTransactionUpdateView(LoginRequiredMixin, UUIDOrIntLookupMixin, UpdateView):
    model = RecurringTransaction
    form_class = RecurringTransactionForm
    template_name = 'expenses/recurring_transaction_form.html'
    success_url = reverse_lazy('recurring-list')
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
        obj = self.get_object()
        if request.user.profile.is_recurring_locked(obj):
            messages.error(request, _("This subscription is locked."))
            return redirect('recurring-list')
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        form.instance.user = self.request.user
        try:
            with transaction.atomic():
                response = super().form_valid(form)
        except IntegrityError:
            messages.warning(self.request, _("A recurring transaction with the same details already exists."))
            return self.form_invalid(form)
        messages.success(self.request, _("Recurring transaction updated successfully!"))
        process_user_recurring_transactions(self.request.user, force=True)
        ph_capture(self.request.user, 'recurring_updated', {'frequency': self.object.frequency})
        return response

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs(); kwargs['user'] = self.request.user
        return kwargs

    def get_initial(self):
        # "Update amount" on an alert that the price went up: the new amount, to be saved by the person
        from ..money_sheet import from_query
        return {**super().get_initial(), **{k: v for k, v in from_query(self.request, 'move').items() if k == 'amount'}}

    def get_success_url(self):
        next_url = self.request.POST.get('next') or self.request.GET.get('next')
        if next_url:
            return get_safe_redirect_url(self.request, next_url, super().get_success_url())
        return super().get_success_url()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['next_url'] = self.request.POST.get('next') or self.request.GET.get('next') or ''
        from ..holdings_service import sip_instalment_count, sip_instalments
        funded = self.object.fund_splits.exists()
        context['sip_instalments'] = sip_instalments(self.object) if funded else []
        context['sip_instalment_total'] = sip_instalment_count(self.object) if funded else 0
        return context

    def get_queryset(self):
        # We need to import RecurringTransaction if not already in scope, but it's in models.
        # This view already defines model=RecurringTransaction, so it's in scope.
        if not self.request.user.is_authenticated:
            return super().get_queryset().none()
        return super().get_queryset().filter(user=self.request.user)

class RecurringTransactionDeleteView(LoginRequiredMixin, UUIDOrIntLookupMixin, DeleteView):
    model = RecurringTransaction
    template_name = 'expenses/recurring_transaction_confirm_delete.html'
    success_url = reverse_lazy('recurring-list')
    def get_queryset(self): 
        if not self.request.user.is_authenticated:
            return RecurringTransaction.objects.none()
        return RecurringTransaction.objects.filter(user=self.request.user)

    def form_valid(self, form):
        # Calculate savings in base currency
        obj = self.object
        yearly_saving = obj.yearly_equivalent
            
        currency = '₹'
        if hasattr(self.request.user, 'profile'):
            currency = self.request.user.profile.currency
            
        if obj.transaction_type in COST_TYPES_EXCLUDED:
            # Deleting income or a transfer does not save the user anything.
            messages.success(self.request, _("Recurring transaction deleted."))
        else:
            messages.success(self.request, _("You just saved %(currency)s%(amount)s/year 🎉") % {'currency': currency, 'amount': f"{yearly_saving:,.0f}"})
        ph_capture(self.request.user, 'recurring_deleted', {})
        return super().form_valid(form)


def _entries_of(user):
    """How many ledger entries a run could have added (for telling "posted" from "was already there")."""
    from ..models import CapitalEvent, Expense, Income, LoanRepayment, Transfer
    return (Expense.objects.filter(user=user).count() + Income.objects.filter(user=user).count()
            + Transfer.objects.filter(user=user).count() + CapitalEvent.objects.filter(user=user).count()
            + LoanRepayment.objects.filter(loan__user=user).count())


@login_required
@require_POST
def recurring_run_now(request, pk):
    """Post this schedule's latest due entry on request: today's, or the most recent date that has come.

    Nothing is posted twice: the same posting rules that guard the automatic run skip an entry that already exists
    (same date, amount, account and description), so pressing this again, or after a hand-made entry, adds nothing."""
    from .utils import get_object_by_uuid_or_pk
    from ..services_recurring import RecurringService
    rt = get_object_by_uuid_or_pk(RecurringTransaction.objects.filter(user=request.user), pk)
    back = get_safe_redirect_url(request, request.POST.get('next'), reverse_lazy('recurring-list'))
    if request.user.profile.is_recurring_locked(rt):
        messages.error(request, _("This subscription is locked."))
        return redirect(back)
    if not rt.is_active:
        messages.warning(request, _("This schedule is paused. Resume it to run it."))
        return redirect(back)
    waiting_for = Waiting(request.user).on(rt)
    if waiting_for and waiting_for == rt.loan:
        messages.error(request, _("This loan is locked on your plan. Upgrade to open it. Its records are kept."))
        return redirect(back)
    if waiting_for:
        messages.error(request, _("%(account)s is locked on your plan. Choose another account for this schedule, or upgrade.") % {'account': waiting_for.name})
        return redirect(back)
    today = timezone.localdate()
    # (a schedule last processed today may have today's entry missing: that is what "Run now" checks, never the next cycle)
    if (request.POST.get('mode') == 'early' and rt.next_due_date and rt.next_due_date > today
            and rt.last_processed_date != today):
        if rt.transaction_type in ('EXPENSE', 'INSURANCE_PREMIUM') and not request.user.profile.can_add_expense():
            messages.error(request, _("Your plan's expenses for that month are used up. Upgrade to add more."))
            return redirect(back)
        return _run_next_early(request, rt, back)
    latest = RecurringService.last_due_on_or_before(
        today, rt.start_date, rt.frequency, rt.is_last_day_of_month, rt.is_last_working_day)
    if latest is None or (rt.end_date and latest > rt.end_date):
        messages.info(request, _("Nothing is due yet: this schedule starts on %(date)s.") % {'date': rt.start_date.strftime('%b %d, %Y')})
        return redirect(back)
    # The schedule thinks that date is done (or nothing is recorded): go back one step so it is checked again
    if rt.last_processed_date and rt.last_processed_date >= latest:
        rt.last_processed_date = RecurringService.last_due_on_or_before(
            latest - timedelta(days=1), rt.start_date, rt.frequency, rt.is_last_day_of_month, rt.is_last_working_day)
        rt.save(update_fields=['last_processed_date'])
    before = _entries_of(request.user)
    process_user_recurring_transactions(request.user, force=True, only=rt.pk)
    if _still_waiting(rt, latest):
        messages.warning(request, _still_waiting_message(rt))
        ph_capture(request.user, 'recurring_run_now', {'posted': _entries_of(request.user) > before, 'waiting': True})
    elif _entries_of(request.user) > before:
        messages.success(request, _("Done: the entry for %(date)s was added.") % {'date': latest.strftime('%b %d, %Y')})
        ph_capture(request.user, 'recurring_run_now', {'posted': True})
    else:
        messages.info(request, _("Nothing to add: the entry for %(date)s already exists.") % {'date': latest.strftime('%b %d, %Y')})
        ph_capture(request.user, 'recurring_run_now', {'posted': False})
    return redirect(back)


def _still_waiting(rt, due):
    """After a run: is the entry due on ``due`` still not made (and the schedule still on)?"""
    rt.refresh_from_db()
    return rt.is_active and (rt.last_processed_date is None or rt.last_processed_date < due)


def _still_waiting_message(rt):
    if rt.transaction_type == 'TRANSFER' and rt.from_account:
        return _("Not added yet: %(account)s does not have enough money. It is added by itself once the money is there.") % {
            'account': rt.from_account.name}
    return _("The entry could not be added. Open the schedule and check its details.")


def _run_next_early(request, rt, back):
    """Post the next entry now, dated today, and count that cycle as paid: the schedule keeps its own dates (the cycle
    after it is next). Where an entry like it already exists today, nothing is posted and nothing is skipped."""
    due = rt.next_due_date
    previous = rt.last_processed_date
    before = _entries_of(request.user)
    process_user_recurring_transactions(request.user, force=True, only=rt.pk, early=True)
    if _entries_of(request.user) > before:
        rt.refresh_from_db()
        messages.success(request, _("Done: the entry due on %(date)s was added today. The schedule goes on from %(next)s.") % {
            'date': due.strftime('%b %d, %Y'), 'next': rt.next_due_date.strftime('%b %d, %Y') if rt.next_due_date else '-'})
        ph_capture(request.user, 'recurring_run_now', {'posted': True, 'early': True})
    elif _still_waiting(rt, due):
        messages.warning(request, _still_waiting_message(rt))
        ph_capture(request.user, 'recurring_run_now', {'posted': False, 'early': True, 'waiting': True})
    else:
        # The same entry was already there: put the schedule back, or the cycle would be skipped with nothing posted
        RecurringTransaction.objects.filter(pk=rt.pk).update(last_processed_date=previous)
        rt.refresh_from_db()
        rt.save(update_fields=['last_processed_date'])
        messages.info(request, _("Nothing to add: an entry like it already exists today."))
        ph_capture(request.user, 'recurring_run_now', {'posted': False, 'early': True})
    return redirect(back)

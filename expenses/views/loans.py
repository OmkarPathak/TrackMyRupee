from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.generic import CreateView, DeleteView, ListView, UpdateView, View

from expenses.views.utils import get_safe_redirect_url
from finance_tracker.plans import get_limit

from ..capital_kinds import LOAN_PAYDOWN_SUBTYPES
from ..form_defaults import default_payer_account
from ..forms import (LOAN_TYPE_ICONS, LoanDisbursementForm, LoanForm, LoanInterestRateForm, LoanPreEmiRecordForm, LoanPreEmiSetupForm,
                     LoanRepaymentForm, LoanTopUpForm)
from ..models import (
    Account,
    CapitalEvent,
    Loan,
    LoanDisbursement,
    LoanInterestRate,
    LoanRepayment,
    LoanTopUp,
    Notification,
    RecurringTransaction,
)
from ..plan_locks import open_loans
from ..posthog_utils import ph_capture
from ..pre_emi import PreEmiService
from ..services import LoanService, annotate_loan_principal_totals
from ..templatetags.digit_filters import ind_comma
from ..services_recurring import RecurringService, ScheduleLimitReached, schedule_limit_message
from .mixins import HtmxPartialTemplateMixin, UUIDOrIntLookupMixin
from .utils import get_object_by_uuid_or_pk, redirect_to_uuid_url_if_needed


class LoanFeatureGateMixin:
    """Loans need a plan that has them, and a loan beyond the plan's number is locked: every page that opens or changes one
    goes through here. ``open_when_locked`` is for the list, which shows what is locked, and for deleting a loan."""
    open_when_locked = False

    def _loan_asked_for(self, request, pk):
        """The loan this address is about: the loan itself, or the one a repayment, payout or top-up belongs to."""
        model = getattr(self, 'model', None) or Loan
        if model is Loan:
            return get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        return get_object_by_uuid_or_pk(model.objects.select_related('loan'), pk, loan__user=request.user).loan

    def dispatch(self, request, *args, **kwargs):
        limit = get_limit(request.user.profile.active_tier, 'loans') if request.user.is_authenticated else -1
        if limit == 0 and not (self.open_when_locked and Loan.objects.filter(user=request.user).exists()):
            messages.info(request, _("Loan tracking is available on Plus and Pro plans. Please upgrade to unlock this feature."))
            return redirect('pricing')
        if 'pk' in kwargs and not self.open_when_locked and limit != -1:
            if request.user.profile.is_loan_locked(self._loan_asked_for(request, kwargs['pk'])):
                messages.error(request, _("This loan is locked on your plan. Upgrade to open it. Its records are kept."))
                return redirect('pricing')
        return super().dispatch(request, *args, **kwargs)


class LoanListView(HtmxPartialTemplateMixin, LoginRequiredMixin, LoanFeatureGateMixin, ListView):
    model = Loan
    template_name = 'expenses/loan_list.html'
    open_when_locked = True
    htmx_template_name = 'expenses/partials/_loan_list_partial.html'
    context_object_name = 'loans'

    def get_queryset(self):
        status_filter = self.request.GET.get('status', 'active').lower()
        queryset = Loan.objects.filter(user=self.request.user)
        if status_filter == 'inactive':
            return queryset.filter(is_active=False).order_by('-start_date')
        elif status_filter == 'all':
            return queryset.order_by('-start_date')
        else:
            return queryset.filter(is_active=True).order_by('-start_date')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        status_filter = self.request.GET.get('status', 'active').lower()
        if status_filter not in ('active', 'inactive', 'all'):
            status_filter = 'active'

        from decimal import Decimal
        from django.db.models import Sum
        from ..models import CapitalEvent, LoanRepayment

        repayment_totals = (
            LoanRepayment.objects
            .filter(loan__user=self.request.user)
            .values('loan_id')
            .annotate(
                total_principal=Sum('principal_portion'),
                total_interest=Sum('interest_portion'),
                total_amount=Sum('amount'),
            )
        )
        repayment_map = {r['loan_id']: r for r in repayment_totals}
        topup_map = {
            row['loan_id']: row['total'] or Decimal('0.00')
            for row in LoanTopUp.objects.filter(loan__user=self.request.user).values('loan_id').annotate(total=Sum('amount')).order_by()
        }

        capital_prepayment_totals = (
            CapitalEvent.objects
            .filter(linked_loan__user=self.request.user, subtype__in=LOAN_PAYDOWN_SUBTYPES)
            .values('linked_loan_id')
            .annotate(total_prepaid=Sum('amount'))
        )
        capital_prepayment_map = {
            r['linked_loan_id']: r['total_prepaid'] or Decimal('0.00')
            for r in capital_prepayment_totals
        }

        all_loans = list(Loan.objects.filter(user=self.request.user))
        for loan in all_loans:
            r = repayment_map.get(loan.id, {})
            loan.paid_principal = r.get('total_principal') or Decimal('0.00')
            loan.capital_prepaid = capital_prepayment_map.get(loan.id) or Decimal('0.00')
            loan.topped_up_principal = topup_map.get(loan.id, Decimal('0.00'))      # (else remaining_principal asks the database, once per loan)

        active_count = sum(1 for l in all_loans if l.is_active)
        inactive_count = sum(1 for l in all_loans if not l.is_active)
        all_count = len(all_loans)

        filtered_loans = self.object_list

        limit = get_limit(self.request.user.profile.active_tier, 'loans')
        within = None if limit == -1 else set(open_loans(self.request.user).values_list('pk', flat=True))
        loan_summaries = []
        for loan in filtered_loans:
            loan.is_locked = limit == 0 or (within is not None and loan.is_active and loan.pk not in within)
            r = repayment_map.get(loan.id, {})
            principal_paid = r.get('total_principal') or Decimal('0.00')
            interest_paid = r.get('total_interest') or Decimal('0.00')
            total_paid = r.get('total_amount') or Decimal('0.00')
            capital_prepaid = capital_prepayment_map.get(loan.id) or Decimal('0.00')

            loan.paid_principal = principal_paid
            loan.capital_prepaid = capital_prepaid
            loan.topped_up_principal = topup_map.get(loan.id, Decimal('0.00'))
            remaining_principal = loan.remaining_principal
            opening_paid = Decimal(str(loan.opening_paid_principal or 0))

            initial = loan.drawn_principal          # (of a loan paid out in stages, what has been paid out so far)
            progress = min((Decimal('1') - remaining_principal / initial) * Decimal('100'), Decimal('100')) if initial > 0 else Decimal('100')
            summary = {
                'loan': loan,
                'icon': LOAN_TYPE_ICONS.get(loan.loan_type, 'bi-bank'),
                'principal_paid': float(principal_paid),
                'capital_prepaid': float(capital_prepaid),
                'opening_paid': float(opening_paid),
                'interest_paid': float(interest_paid),
                'total_paid': float(total_paid),
                'remaining_principal': float(remaining_principal),
                'progress': float(progress),
            }
            loan_summaries.append(summary)

        # Portfolio numbers add loans together, so they are converted to the user's own currency
        # first (each loan card keeps showing its own currency).
        fx = {}
        def to_base(loan, value):
            if loan.currency not in fx:
                fx[loan.currency] = LoanService.base_rate(self.request.user, loan.currency)
            return float(Decimal(str(value)) * fx[loan.currency])

        # Total remaining debt across all active loans for top summary card
        total_debt = float(sum(
            to_base(l, l.remaining_principal)
            for l in all_loans if l.is_active
        ))

        # Portfolio Chart Data
        tot_principal_paid = sum(to_base(s['loan'], s['principal_paid'] + s['capital_prepaid'] + s['opening_paid']) for s in loan_summaries)
        tot_interest_paid = sum(to_base(s['loan'], s['interest_paid']) for s in loan_summaries)
        tot_remaining_debt = sum(to_base(s['loan'], s['remaining_principal']) for s in loan_summaries)
        tot_total_portfolio = tot_principal_paid + tot_remaining_debt

        paid_pct = round((tot_principal_paid / tot_total_portfolio) * 100, 1) if tot_total_portfolio > 0 else 0.0
        remaining_pct = round((tot_remaining_debt / tot_total_portfolio) * 100, 1) if tot_total_portfolio > 0 else 0.0

        portfolio_totals = {
            'tot_principal_paid': round(tot_principal_paid, 2),
            'tot_interest_paid': round(tot_interest_paid, 2),
            'tot_remaining_debt': round(tot_remaining_debt, 2),
            'paid_pct': paid_pct,
            'remaining_pct': remaining_pct,
        }

        portfolio_breakdown_chart = {
            'labels': [_('Principal Paid'), _('Interest Paid'), _('Remaining Debt')],
            'values': [round(tot_principal_paid, 2), round(tot_interest_paid, 2), round(tot_remaining_debt, 2)],
        }

        loan_comparison_chart = {
            'labels': [s['loan'].name for s in loan_summaries],
            'principal_paid': [round(s['principal_paid'] + s['capital_prepaid'] + s['opening_paid'], 2) for s in loan_summaries],
            'remaining_principal': [round(s['remaining_principal'], 2) for s in loan_summaries],
        }

        context['loan_summaries'] = loan_summaries
        context['total_debt'] = total_debt
        context['status_filter'] = status_filter
        context['active_count'] = active_count
        context['inactive_count'] = inactive_count
        context['all_count'] = all_count
        context['portfolio_totals'] = portfolio_totals
        context['portfolio_breakdown_chart'] = portfolio_breakdown_chart
        context['loan_comparison_chart'] = loan_comparison_chart
        return context

class ConversionSafeDeleteMixin:
    """Deleting a loan record can need a currency rate (the account is put right again): when that cannot be had, say so
    and leave everything as it was, instead of an error page."""

    def post(self, request, *args, **kwargs):
        try:
            with transaction.atomic():
                return super().post(request, *args, **kwargs)
        except (RuntimeError, ValidationError):
            messages.error(request, _("This could not be deleted right now because a currency rate could not be fetched. Please try again in a moment."))
            return self.get(request, *args, **kwargs)


class LoanCreateView(LoginRequiredMixin, LoanFeatureGateMixin, CreateView):
    model = Loan
    form_class = LoanForm
    template_name = 'expenses/loan_form.html'
    success_url = reverse_lazy('loan-list')

    def get(self, request, *args, **kwargs):
        # New loans go through the guided setup (schedule, past EMIs, pre-EMI); ?quick=1 keeps the one-screen form
        if not request.GET.get('quick'):
            return redirect('flow-detail', key='loan')
        return super().get(request, *args, **kwargs)

    def form_valid(self, form):
        if not self.request.user.profile.can_add_loan():
            limit = get_limit(self.request.user.profile.active_tier, 'loans')
            messages.error(self.request, _("You have reached your current plan limit of %(limit)s tracked loans. Please upgrade to add more.") % {'limit': limit})
            return redirect('pricing')

        try:
            with transaction.atomic():
                form.instance.user = self.request.user
                self.object = form.save()
                self._create_rate_and_payout(form)
        except (RuntimeError, ValidationError):
            messages.error(self.request, _("The loan could not be saved because a currency rate could not be fetched. Please try again in a moment."))
            return self.form_invalid(form)
        received_in = form.cleaned_data.get('received_account') if (form.cleaned_data.get('record_received') or form.staged) else None
        messages.success(self.request, _("Loan created successfully!"))
        return self._after_create(form, received_in)

    def _create_rate_and_payout(self, form):
        LoanInterestRate.objects.create(
            loan=self.object, interest_rate=form.cleaned_data['interest_rate'], effective_date=self.object.start_date)
        received_in = form.cleaned_data.get('received_account') if (form.cleaned_data.get('record_received') or form.staged) else None
        if received_in:
            LoanDisbursement.objects.create(
                loan=self.object, account=received_in, amount=form.payout_amount(),
                date=self.object.start_date, note=_('Loan amount received'))

    def _after_create(self, form, received_in):
        if self.object.start_date < timezone.localdate() - timedelta(days=45) and not form.staged:
            messages.info(self.request, _("This loan started on %(date)s. This form does not add the EMIs paid since then: record them with Record Repayment on the loan page, or use the \"I took a loan\" guided setup, which can add them for you.") % {'date': self.object.start_date})
        if form.staged:
            posted = PreEmiService.post_due(self.object)
            if posted:
                messages.info(self.request, _("Added %(count)s month(s) of pre-EMI interest that were already due.") % {'count': posted})
        if received_in:
            messages.info(self.request, _("The loan amount was added to %(account)s. It is not counted as income.") % {'account': received_in.name})
        ph_capture(self.request.user, 'loan_created', {'loan_type': getattr(self.object, 'loan_type', ''), 'currency': self.object.currency, 'tenure_months': self.object.duration_months})
        return redirect(self.success_url)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

class LoanUpdateView(LoginRequiredMixin, LoanFeatureGateMixin, UUIDOrIntLookupMixin, UpdateView):
    model = Loan
    form_class = LoanForm
    template_name = 'expenses/loan_form.html'
    success_url = reverse_lazy('loan-list')

    def get_queryset(self):
        return Loan.objects.filter(user=self.request.user)

    def form_valid(self, form):
        with transaction.atomic():
            self.object = form.save()
            # Update initial interest rate if it changed and is the only one
            rates = self.object.interest_rates.all()
            if rates.count() == 1:
                rate = rates.first()
                rate.interest_rate = form.cleaned_data['interest_rate']
                rate.effective_date = self.object.start_date   # the first rate always starts with the loan
                rate.save()
            # A new principal or term can reopen a closed loan or close a fully-paid one
            LoanService.sync_loan_active_status(self.object)
        messages.success(self.request, _("Loan updated successfully!"))
        ph_capture(self.request.user, 'loan_updated', {})
        return redirect(self.success_url)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # What was made along with the loan, so the edit page can point at it
        context['loan_schedule'] = _loan_schedule(self.object)
        context['loan_account'] = Account.objects.filter(user=self.request.user, linked_loan=self.object, is_active=True).order_by('id').first()
        return context


class LoanDeleteView(ConversionSafeDeleteMixin, LoginRequiredMixin, LoanFeatureGateMixin, UUIDOrIntLookupMixin, DeleteView):
    model = Loan
    success_url = reverse_lazy('loan-list')
    open_when_locked = True

    def get_queryset(self):
        return Loan.objects.filter(user=self.request.user)

    def get(self, request, *args, **kwargs):
        # There is no confirmation page: deleting is a confirmed POST from the loan screens.
        return redirect('loan-detail', pk=self.get_object().uuid)

    def form_valid(self, form):
        # Django 4+ deletes through form_valid on POST; a custom delete() is never called.
        response = super().form_valid(form)
        messages.success(self.request, _("Loan deleted successfully."))
        ph_capture(self.request.user, 'loan_deleted', {})
        return response

def _loan_schedule(loan):
    """The recurring EMI schedule made for this loan (an active one first), or None."""
    return (RecurringTransaction.objects.filter(loan=loan, transaction_type='LOAN')
            .order_by('-is_active', '-id').first())


def _attach_posted_emi(loan):
    """Tell the loan what its recurring schedule posts, so its schedule and savings figures use that EMI. Returns the schedule."""
    schedule = _loan_schedule(loan)
    monthly = bool(schedule and schedule.is_active and schedule.frequency == 'MONTHLY')
    loan._emi_override = schedule.amount if monthly else None
    return schedule


def _emi_card(loan, *, has_topups, schedule=False):
    """What the loan page says about the EMI schedule: what it posts now and, after a top-up, what the EMI would be
    for the balance and term the loan has now. The person decides whether to update it. None with no schedule."""
    if schedule is False:                # (not given: look it up)
        schedule = _loan_schedule(loan)
    if schedule is None:
        return None
    # (a loan paid out in stages is offered its EMI once the full EMI has started: before that, later payouts are still due)
    staged_started = PreEmiService.is_on(loan) and loan.emi_start_date <= timezone.localdate()
    suggestion = LoanService.suggest_emi(loan) if (has_topups or staged_started) else None
    differs = bool(suggestion) and abs(Decimal(str(schedule.amount)) - suggestion['emi']) >= Decimal('1')
    stopped = (not schedule.is_active) and bool(suggestion)          # (a paid-off loan that a top-up reopened)
    return {'schedule': schedule, 'suggestion': suggestion, 'differs': differs, 'stopped': stopped,
            'offer': bool(suggestion) and (differs or stopped)}


class LoanDetailView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    template_name = 'expenses/loan_detail.html'

    def get(self, request, pk):
        loan = get_object_by_uuid_or_pk(
            # (the top-up totals come with the loan, not one query for each place that reads them)
            annotate_loan_principal_totals(Loan.objects.prefetch_related('interest_rates', 'repayments')),
            pk,
            user=request.user
        )
        redirect_response = redirect_to_uuid_url_if_needed(request, loan)
        if redirect_response:
            return redirect_response
        PreEmiService.post_due(loan)            # (the months of interest whose bill day has come)
        if LoanService.apply_pending_rate_changes(loan):     # (a rate dated ahead that has now started)
            loan.refresh_from_db()
        posted_schedule = _attach_posted_emi(loan)
        summary = LoanService.get_loan_summary(loan)
        schedule = LoanService.generate_amortization_schedule(loan)
        repayments = loan.repayments.select_related('from_account').order_by('-date')
        pre_emi = PreEmiService.summary(loan)
        pre_emi_setup_form = LoanPreEmiSetupForm(user=request.user, loan=loan)
        pre_emi_record_form = LoanPreEmiRecordForm(user=request.user, loan=loan, auto_id='id_pre_%s')
        
        repayment_form = LoanRepaymentForm(user=request.user, loan=loan)
        disbursements = list(loan.disbursements.filter(is_deleted=False).select_related('account', 'topup').order_by('-date', '-id'))
        disbursement_form = LoanDisbursementForm(user=request.user, loan=loan, auto_id='id_recv_%s')
        topups = list(loan.topups.select_related('disbursement__account').order_by('-date', '-id'))
        topup_form = LoanTopUpForm(user=request.user, loan=loan, auto_id='id_topup_%s')
        emi_card = _emi_card(loan, has_topups=bool(topups), schedule=posted_schedule)
        topup_basis = {'remaining': summary['remaining_principal'], 'rate': float(LoanService.current_rate(loan, timezone.localdate())),
                       'months': LoanService.months_left(loan), 'is_emi': loan.repayment_type == 'EMI'}
        rate_form = LoanInterestRateForm()
        extra_emi_savings = LoanService.calculate_extra_emi_savings(loan)

        # Capital events linked to this loan (down payments, prepayments, etc.)
        # Single query, no N+1
        linked_capital_events = CapitalEvent.objects.filter(
            linked_loan=loan
        ).select_related('account').order_by('date')
        linked_capital_total = sum(float(e.amount) for e in linked_capital_events)
        # Only these went to the lender: a down payment (or anything else linked) is listed but does not lower the loan
        paydowns = [e for e in linked_capital_events if e.subtype in LOAN_PAYDOWN_SUBTYPES]
        down_payment_notice = None
        if any(e.subtype == 'loan_down_payment' for e in linked_capital_events):
            # (written by migration 0163 for the loans whose balance used to be lowered by a down payment)
            down_payment_notice = Notification.objects.filter(user=request.user, slug=f'down-payment-loan-{loan.pk}').first()

        principal_paid_total = round(summary['principal_paid'] + summary['capital_prepaid'] + summary['opening_paid_principal'], 2)
        interest_paid_total = round(summary['interest_paid'], 2)
        remaining_principal_total = round(summary['remaining_principal'], 2)

        breakdown_chart_data = {
            'labels': [_('Principal Paid'), _('Interest Paid'), _('Remaining Principal')],
            'values': [principal_paid_total, interest_paid_total, remaining_principal_total],
        }

        # Build amortization chart data:
        # For active loans: prepend historical repayments/capital events, then append future schedule
        # For paid-off loans: show full historical trajectory only
        from collections import defaultdict

        def _build_historical_months(loan_repayments, capital_events, initial_principal):
            """Aggregate past repayments and capital events by month, return sorted monthly data.
            A top-up adds to the balance in its month (it is not a payment, so it adds nothing to the bars)."""
            all_events = []
            for t in loan.topups.all():
                all_events.append({'date': t.date, 'principal': 0.0, 'interest': 0.0, 'added': float(t.amount), 'type': 'topup'})
            for r in loan_repayments.order_by('date'):
                all_events.append({
                    'date': r.date,
                    'principal': float(r.principal_portion or 0),
                    'interest': float(r.interest_portion or 0),
                    'type': 'emi',
                })
            for c in capital_events:
                all_events.append({
                    'date': c.date,
                    'principal': float(c.amount or 0),
                    'interest': 0.0,
                    'type': 'capital',
                })
            all_events.sort(key=lambda x: x['date'])

            monthly_map = defaultdict(lambda: {'principal': 0.0, 'interest': 0.0, 'added': 0.0})
            for ev in all_events:
                m_key = ev['date'].strftime('%b %Y')
                monthly_map[m_key]['principal'] += ev['principal']
                monthly_map[m_key]['interest'] += ev['interest']
                monthly_map[m_key]['added'] += ev.get('added', 0.0)

            h_labels, h_principals, h_interests, h_balances = [], [], [], []
            curr_balance = float(initial_principal)
            for m_key, vals in monthly_map.items():
                h_labels.append(m_key)
                h_principals.append(round(vals['principal'], 2))
                h_interests.append(round(vals['interest'], 2))
                curr_balance = max(0.0, curr_balance + vals['added'] - vals['principal'])
                h_balances.append(round(curr_balance, 2))
            return h_labels, h_principals, h_interests, h_balances

        # Check if there's any prior payment history (EMIs or capital events)
        has_prior_history = repayments.exists() or bool(paydowns) or loan.topups.exists()

        amortization_chart_data = {}
        if schedule:
            hist_labels, hist_principals, hist_interests, hist_balances = [], [], [], []
            if has_prior_history:
                hist_labels, hist_principals, hist_interests, hist_balances = _build_historical_months(
                    loan.repayments.order_by('date'),
                    paydowns,
                    loan.initial_principal,
                )
            amortization_chart_data = {
                'labels': hist_labels + [item['month'] for item in schedule],
                'principal': hist_principals + [item['principal'] for item in schedule],
                'interest': hist_interests + [item['interest'] for item in schedule],
                'balance': hist_balances + [item['balance'] for item in schedule],
                'history_count': len(hist_labels),   # how many data points are historical
                'is_historical': False,
            }
        elif has_prior_history:
            # Generate historical trajectory for paid-off or past loans
            all_events = []
            for r in loan.repayments.order_by('date'):
                all_events.append({
                    'date': r.date,
                    'principal': float(r.principal_portion or 0),
                    'interest': float(r.interest_portion or 0),
                })
            for c in paydowns:
                all_events.append({
                    'date': c.date,
                    'principal': float(c.amount or 0),
                    'interest': 0.0,
                })
            for t in loan.topups.all():
                all_events.append({'date': t.date, 'principal': 0.0, 'interest': 0.0, 'added': float(t.amount)})
            all_events.sort(key=lambda x: x['date'])

            from collections import defaultdict
            monthly_map = defaultdict(lambda: {'principal': 0.0, 'interest': 0.0, 'added': 0.0})
            for ev in all_events:
                m_key = ev['date'].strftime('%b %Y')
                monthly_map[m_key]['principal'] += ev['principal']
                monthly_map[m_key]['interest'] += ev['interest']
                monthly_map[m_key]['added'] += ev.get('added', 0.0)

            labels = []
            principals = []
            interests = []
            balances = []
            curr_balance = float(loan.initial_principal)

            for m_key, vals in monthly_map.items():
                labels.append(m_key)
                principals.append(round(vals['principal'], 2))
                interests.append(round(vals['interest'], 2))
                curr_balance = max(0.0, curr_balance + vals['added'] - vals['principal'])
                balances.append(round(curr_balance, 2))

            amortization_chart_data = {
                'labels': labels,
                'principal': principals,
                'interest': interests,
                'balance': balances,
                'is_historical': True,
            }
        # Build simplified trend chart data for Overview tab (last ~6 months balance trajectory)
        trend_labels = []
        trend_balances = []
        trend_summary_text = ""

        all_chart_labels = amortization_chart_data.get('labels', [])
        all_chart_balances = amortization_chart_data.get('balance', [])
        hist_count = amortization_chart_data.get('history_count', 0)

        if all_chart_labels:
            if hist_count > 0:
                start_idx = max(0, hist_count - 6)
                trend_labels = all_chart_labels[start_idx:hist_count]
                trend_balances = all_chart_balances[start_idx:hist_count]
            elif not schedule:
                # A closed loan: its whole history is the trend
                trend_labels = all_chart_labels[:min(6, len(all_chart_labels))]
                trend_balances = all_chart_balances[:min(6, len(all_chart_balances))]
            # (a loan with nothing repaid yet has no trend: the months ahead are a plan, not a trend)

        if len(trend_balances) >= 2:
            start_val = trend_balances[0]
            end_val = trend_balances[-1]
            months_count = len(trend_balances)
            trend_summary_text = _("%(currency)s%(start)s → %(currency)s%(end)s over the last %(count)s months") % {
                'currency': loan.currency,
                'start': ind_comma(start_val, loan.currency),
                'end': ind_comma(end_val, loan.currency),
                'count': months_count,
            }
        elif len(trend_balances) == 1:
            trend_summary_text = _("Current balance: %(currency)s%(val)s") % {
                'currency': loan.currency,
                'val': ind_comma(trend_balances[0], loan.currency),
            }

        trend_chart_data = {
            'labels': trend_labels,
            'balance': trend_balances,
        }

        # The rate in force today (a rate that starts later is not "the rate" yet), and each rate's place in the history
        today = timezone.localdate()
        rates = list(loan.interest_rates.all())          # newest effective date first
        in_force = next((r for r in rates if r.effective_date <= today), None) or (rates[-1] if rates else None)
        rate_rows = [{
            'rate': r.interest_rate, 'date': r.effective_date,
            'status': 'current' if r is in_force else ('upcoming' if r.effective_date > today else 'past'),
        } for r in rates]

        # The hero bar splits what was borrowed into principal paid, interest paid and what is still owed
        _paid = float(summary['principal_paid'] + summary['capital_prepaid'] + summary['opening_paid_principal'])
        _bar_total = _paid + float(summary['interest_paid']) + float(summary['remaining_principal'])
        bar_paid = round(_paid * 100 / _bar_total, 1) if _bar_total else 0
        bar_interest = round(float(summary['interest_paid']) * 100 / _bar_total, 1) if _bar_total else 0

        context = {
            'loan': loan,
            'summary': summary,
            'repaid_percent': min(100, max(0, int(round(float(summary['principal_paid'] + summary['capital_prepaid'] + summary['opening_paid_principal']) * 100 / float(loan.drawn_principal))))) if loan.drawn_principal else 0,
            'ends_on': schedule[-1]['date'] if schedule else None,
            'months_left': len(schedule),
            'bar_paid_pct': bar_paid, 'bar_interest_pct': bar_interest,
            'principal_paid_all': round(summary['principal_paid'] + summary['capital_prepaid'] + summary['opening_paid_principal'], 2),     # (repaid, and paid by prepayments)
            'grand_total_paid': round(sum(float(e.amount) for e in paydowns) + summary['total_paid'], 2),
            'current_rate': in_force.interest_rate if in_force else None,
            'rate_rows': rate_rows,
            'schedule': schedule,
            'repayments': repayments,
            'repayment_form': repayment_form,
            'disbursements': disbursements,
            'disbursement_form': disbursement_form,
            'pre_emi': pre_emi, 'pre_emi_setup_form': pre_emi_setup_form, 'pre_emi_record_form': pre_emi_record_form,
            'topups': topups,
            'topup_form': topup_form,
            'topup_basis': topup_basis,
            'emi_card': emi_card,
            'rate_form': rate_form,
            'extra_emi_savings': extra_emi_savings,
            'linked_capital_events': linked_capital_events,
            'linked_capital_total': linked_capital_total,
            'down_payment_notice': down_payment_notice,
            # (the edit form keeps the loan amount as it is while money received or top-ups are recorded: LoanForm)
            'loan_amount_locked': bool(down_payment_notice) and (loan.disbursements.filter(is_deleted=False).exists() or loan.topups.exists()),
            'breakdown_chart_data': breakdown_chart_data,
            'amortization_chart_data': amortization_chart_data,
            'trend_chart_data': trend_chart_data,
            'trend_summary_text': trend_summary_text,
        }
        # A loan with nothing left to repay and no EMI left on the schedule: no more top-up, prepay or repayment buttons,
        # and the page says when it was cleared instead.
        is_paid_off = not schedule and remaining_principal_total <= 0 and (has_prior_history or loan.initial_principal > 0)
        if is_paid_off:
            last_dates = [r.date for r in repayments[:1]] + [e.date for e in paydowns]
            context['paid_off_on'] = max(last_dates) if last_dates else None
            # What the EMI took each month, for the first weeks after the last one (only when a schedule says what it was)
            if (posted_schedule and posted_schedule.frequency == 'MONTHLY' and context['paid_off_on']
                    and (timezone.localdate() - context['paid_off_on']).days <= 45):
                context['freed_a_month'] = posted_schedule.amount
        context['is_paid_off'] = is_paid_off
        return render(request, self.template_name, context)


class LoanScheduleTabView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    template_name = 'expenses/partials/_loan_schedule_tab.html'

    def get(self, request, pk):
        loan = get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        _attach_posted_emi(loan)
        schedule = LoanService.generate_amortization_schedule(loan)
        return render(request, self.template_name, {'loan': loan, 'schedule': schedule})


class LoanHistoryTabView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    template_name = 'expenses/partials/_loan_history_tab.html'

    def get(self, request, pk):
        loan = get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        repayments = loan.repayments.select_related('from_account').order_by('-date')
        return render(request, self.template_name, {'loan': loan, 'repayments': repayments})

class LoanRepaymentCreateView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    DOUBLE_SUBMIT_SECONDS = 15

    @classmethod
    def _is_double_submit(cls, loan, cleaned):
        """True when a repayment with the same account, amount and date was saved for this loan seconds ago."""
        recent = timezone.now() - timedelta(seconds=cls.DOUBLE_SUBMIT_SECONDS)
        return loan.repayments.filter(
            from_account=cleaned.get('from_account'), amount=cleaned.get('amount'), date=cleaned.get('date'),
            created_at__gte=recent,
        ).exists()

    def post(self, request, pk):
        loan = get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        form = LoanRepaymentForm(request.POST, user=request.user, loan=loan)
        recorded = False
        if form.is_valid() and self._is_double_submit(loan, form.cleaned_data):
            # The same payment arrived a moment ago (a double click, or a retry on a slow phone): it is already saved
            messages.info(request, _("This repayment was already recorded."))
            recorded = True
        elif form.is_valid():
            try:
                with transaction.atomic():
                    repayment = form.save(commit=False)
                    repayment.loan = loan
                    repayment.save()

                    if form.cleaned_data.get('add_to_recurring'):
                        try:
                            with transaction.atomic():
                                RecurringService.make_recurring(
                                    request.user,
                                    'LOAN',
                                    repayment.amount,
                                    loan.currency,
                                    repayment.from_account,
                                    _("Loan EMI: %(name)s") % {'name': loan.name},
                                    form.cleaned_data.get('recurring_frequency') or 'MONTHLY',
                                    repayment.date,
                                    loan=loan,
                                )
                            messages.info(request, _("Recurring loan repayment created."))
                        except ScheduleLimitReached:
                            messages.warning(request, schedule_limit_message())
                        except IntegrityError:
                            # An identical active schedule exists (the DB rule ignores the account)
                            messages.warning(request, _("The repayment was recorded, but an identical recurring repayment already exists."))

                messages.success(request, _("Repayment recorded successfully!"))
                ph_capture(request.user, 'loan_repayment_added', {'via': 'pay_emi' if request.POST.get('from_pay_emi') else 'loan_page'})
                recorded = True
            except (RuntimeError, ValidationError):
                messages.error(request, _("Unable to record repayment because currency conversion failed or repayment data is invalid."))
        else:
            errors_list = [f"{err}" for field, errs in form.errors.items() for err in errs]
            err_msg = " ".join(errors_list) if errors_list else _("Please check the form.")
            messages.error(request, _("Error recording repayment: %(err)s") % {'err': err_msg})
        if request.POST.get('from_pay_emi'):
            # Pay EMI page: back to where the person came from when it worked, back to the page when it did not
            if recorded:
                return redirect(get_safe_redirect_url(request, request.POST.get('next'), reverse('loan-detail', kwargs={'pk': loan.uuid})))
            return redirect(f"{reverse('pay-emi')}?loan={loan.uuid}")
        return redirect('loan-detail', pk=loan.uuid)


class LoanDisbursementCreateView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    """Record the loan amount (or a top-up) as received in an account, from the loan's page."""
    DOUBLE_SUBMIT_SECONDS = 15

    def post(self, request, pk):
        loan = get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        form = LoanDisbursementForm(request.POST, user=request.user, loan=loan)
        if not form.is_valid():
            errors_list = [f"{err}" for field, errs in form.errors.items() for err in errs]
            messages.error(request, _("Could not record the amount received: %(err)s") % {'err': " ".join(errors_list) or _("Please check the form.")})
            return redirect('loan-detail', pk=loan.uuid)
        recent = timezone.now() - timedelta(seconds=self.DOUBLE_SUBMIT_SECONDS)
        if loan.disbursements.filter(account=form.cleaned_data['account'], amount=form.cleaned_data['amount'],
                                     date=form.cleaned_data['date'], created_at__gte=recent, is_deleted=False).exists():
            messages.info(request, _("This amount was already recorded."))
            return redirect('loan-detail', pk=loan.uuid)
        try:
            with transaction.atomic():
                disbursement = form.save(commit=False)
                disbursement.loan = loan
                disbursement.save()
        except (RuntimeError, ValidationError):
            messages.error(request, _("Unable to record the amount received because currency conversion failed or the data is invalid."))
            return redirect('loan-detail', pk=loan.uuid)
        messages.success(request, _("Recorded. The amount is now in your %(account)s balance.") % {'account': disbursement.account.name})
        ph_capture(request.user, 'loan_disbursement_added', {'via': 'loan_page'})
        return redirect('loan-detail', pk=loan.uuid)


class LoanDisbursementDeleteView(ConversionSafeDeleteMixin, LoginRequiredMixin, LoanFeatureGateMixin, UUIDOrIntLookupMixin, DeleteView):
    model = LoanDisbursement

    def get_queryset(self):
        return LoanDisbursement.active.filter(loan__user=self.request.user)

    def get(self, request, *args, **kwargs):
        return redirect('loan-detail', pk=self.get_object().loan.uuid)

    def post(self, request, *args, **kwargs):
        received = self.get_object()
        if LoanTopUp.objects.filter(disbursement=received).exists():
            # The money a top-up put into an account goes with the top-up, so the two cannot get out of step
            messages.error(request, _("This amount came with a top-up. Delete the top-up on the loan page to take it out again."))
            return redirect('loan-detail', pk=received.loan.uuid)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, _("Deleted. The amount was taken out of the account again."))
        ph_capture(self.request.user, 'loan_disbursement_deleted', {})
        return response

    def get_success_url(self):
        next_url = self.request.GET.get('next') or self.request.POST.get('next')
        fallback = reverse_lazy('loan-detail', kwargs={'pk': self.object.loan.uuid})
        if next_url:
            return get_safe_redirect_url(self.request, next_url, fallback)
        return fallback


class LoanPreEmiSetupView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    """Turn pre-EMI interest on (or off) for a loan, from its page."""

    def post(self, request, pk):
        loan = get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        if request.POST.get('action') == 'off':
            Loan.objects.filter(pk=loan.pk).update(pre_emi_enabled=False, updated_at=timezone.now())
            messages.success(request, _("Pre-EMI interest is off. The interest already added stays."))
            return redirect('loan-detail', pk=loan.uuid)
        form = LoanPreEmiSetupForm(request.POST, user=request.user, loan=loan)
        if not form.is_valid():
            problems = " ".join(f"{err}" for errs in form.errors.values() for err in errs)
            messages.error(request, _("Could not set up pre-EMI interest: %(err)s") % {'err': problems or _("Please check the form.")})
            return redirect('loan-detail', pk=loan.uuid)
        data = form.cleaned_data
        Loan.objects.filter(pk=loan.pk).update(
            updated_at=timezone.now(), pre_emi_enabled=True, emi_start_date=data['emi_start_date'], pre_emi_day=data['pre_emi_day'],
            tenure_from=data.get('tenure_from') or loan.tenure_from,
            pre_emi_account=data['pre_emi_account'] if data['pre_emi_auto'] else None)
        loan.refresh_from_db()
        posted = PreEmiService.post_due(loan)
        messages.success(request, _("Pre-EMI interest is on until the full EMI starts on %(date)s.") % {'date': data['emi_start_date']})
        if posted:
            messages.info(request, _("Added %(count)s month(s) of interest that were already due.") % {'count': posted})
        ph_capture(request.user, 'loan_pre_emi_enabled', {'auto': bool(data['pre_emi_auto'])})
        return redirect('loan-detail', pk=loan.uuid)


class LoanPreEmiRecordView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    """Record one month's pre-EMI interest at the bank's figure, or correct the one that was added by itself."""

    def post(self, request, pk):
        loan = get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        form = LoanPreEmiRecordForm(request.POST, user=request.user, loan=loan)
        if not PreEmiService.is_on(loan) or not form.is_valid():
            problems = " ".join(f"{err}" for errs in form.errors.values() for err in errs)
            messages.error(request, _("Could not record the interest: %(err)s") % {'err': problems or _("Please check the form.")})
            return redirect('loan-detail', pk=loan.uuid)
        data = form.cleaned_data
        try:
            PreEmiService.record(loan, data['period_end'], data['amount'], data['account'], data['paid_on'])
        except (RuntimeError, ValidationError):
            messages.error(request, _("Unable to record the interest because the data is invalid."))
            return redirect('loan-detail', pk=loan.uuid)
        messages.success(request, _("Recorded %(amount)s of pre-EMI interest.") % {'amount': data['amount']})
        ph_capture(request.user, 'loan_pre_emi_recorded', {})
        return redirect('loan-detail', pk=loan.uuid)


class LoanTopUpCreateView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    """More borrowed on a loan: adds to its principal from a date, and optionally to its term, its rate and an account."""
    DOUBLE_SUBMIT_SECONDS = 15

    def post(self, request, pk):
        loan = get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        form = LoanTopUpForm(request.POST, user=request.user, loan=loan)
        if not form.is_valid():
            errors = [f"{err}" for errs in form.errors.values() for err in errs]
            messages.error(request, _("Could not add the top-up: %(err)s") % {'err': " ".join(errors) or _("Please check the form.")})
            return redirect('loan-detail', pk=loan.uuid)
        recent = timezone.now() - timedelta(seconds=self.DOUBLE_SUBMIT_SECONDS)
        if loan.topups.filter(date=form.cleaned_data['date'], amount=form.cleaned_data['amount'], created_at__gte=recent).exists():
            messages.info(request, _("This top-up was already added."))
            return redirect('loan-detail', pk=loan.uuid)
        try:
            topup = form.save()
        except (RuntimeError, ValidationError):
            messages.error(request, _("Unable to add the top-up because currency conversion failed or the data is invalid."))
            return redirect('loan-detail', pk=loan.uuid)

        loan = Loan.objects.get(pk=loan.pk)                       # (fresh: its figures have changed)
        owed = LoanService.get_loan_summary(loan)['remaining_principal']
        messages.success(request, _("Top-up of %(currency)s%(amount)s added. You now owe %(currency)s%(owed)s.") % {
            'currency': loan.currency, 'amount': ind_comma(topup.amount, loan.currency), 'owed': ind_comma(owed, loan.currency)})
        card = _emi_card(loan, has_topups=True)
        if card and card['offer']:
            messages.info(request, _("For the balance and term you have now, the EMI works out to about %(currency)s%(emi)s. "
                                     "You can update your EMI schedule from the loan page.") % {
                'currency': loan.currency, 'emi': ind_comma(card['suggestion']['emi'], loan.currency)})
        ph_capture(request.user, 'loan_topup_added', {'has_account': bool(topup.disbursement_id), 'added_months': bool(topup.extra_months),
                                                      'new_rate': bool(form.cleaned_data.get('new_rate') is not None)})
        return redirect('loan-detail', pk=loan.uuid)


class LoanTopUpDeleteView(ConversionSafeDeleteMixin, LoginRequiredMixin, LoanFeatureGateMixin, UUIDOrIntLookupMixin, DeleteView):
    model = LoanTopUp

    def get_queryset(self):
        return LoanTopUp.objects.filter(loan__user=self.request.user)

    def get(self, request, *args, **kwargs):
        return redirect('loan-detail', pk=self.get_object().loan.uuid)

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, _("Top-up deleted. What you owe, the term and any money it put into an account are back as they were."))
        ph_capture(self.request.user, 'loan_topup_deleted', {})
        return response

    def get_success_url(self):
        return reverse_lazy('loan-detail', kwargs={'pk': self.object.loan.uuid})


class LoanEmiUpdateView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    """Set the loan's EMI schedule to the EMI that fits what is owed now (the person asked for it: it is only suggested)."""

    def post(self, request, pk):
        loan = get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        schedule = _loan_schedule(loan)
        suggestion = LoanService.suggest_emi(loan)
        if schedule is None or suggestion is None:
            messages.error(request, _("There is no EMI schedule to update for this loan."))
            return redirect('loan-detail', pk=loan.uuid)
        reopened = not schedule.is_active
        schedule.amount = suggestion['emi']
        if reopened:
            # Starting again: what fell due while it was stopped was not owed, so it is not posted now
            schedule.is_active = True
            schedule.last_processed_date = RecurringService.last_due_before_today(
                schedule.start_date, schedule.frequency, schedule.is_last_day_of_month, schedule.is_last_working_day)
        try:
            schedule.save()
        except IntegrityError:
            messages.warning(request, _("An identical EMI schedule already exists."))
            return redirect('loan-detail', pk=loan.uuid)
        messages.success(request, _("Your EMI schedule now posts %(currency)s%(emi)s.") % {
            'currency': loan.currency, 'emi': ind_comma(suggestion['emi'], loan.currency)})
        ph_capture(request.user, 'loan_emi_updated', {'restarted': reopened})
        return redirect('loan-detail', pk=loan.uuid)


class PayEmiView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    """Pay EMI: one short page for the loan payment most people make every month.

    The amount is filled in from the loan, the split between principal and interest is worked out when it is
    saved (the person can open it and change it), and the page posts to the same handler as the loan page.
    With no loan yet it says so and points at the Guided Setup for loans.
    """
    template_name = 'expenses/pay_emi.html'

    def get(self, request):
        loans = list(open_loans(request.user).order_by('start_date', 'id'))
        loan = None
        wanted = request.GET.get('loan')
        if wanted:
            loan = next((l for l in loans if str(l.uuid) == wanted), None)
        if loan is None and loans:
            loan = loans[0]
        form = LoanRepaymentForm(user=request.user, loan=loan) if loan else None
        if form:
            # The split starts empty: it is worked out from the loan on save unless the person fills it in. A
            # pre-filled split would go stale the moment the amount is edited. (`recalculatePortions` only
            # exists on the loan page.)
            form.fields['principal_portion'].initial = None
            form.fields['interest_portion'].initial = None
            form.fields['amount'].widget.attrs.pop('onchange', None)
            default_account = default_payer_account(form.fields['from_account'].queryset, loan, request.user)
            if default_account:
                form.fields['from_account'].initial = default_account.pk
        if not wanted:
            # A fresh open only: choosing another loan, or coming back after a failed save, carries ?loan=
            ph_capture(request.user, 'pay_emi_opened', {'has_loan': bool(loan)})
        return render(request, self.template_name, {
            'loans': loans,
            'loan': loan,
            'form': form,
            'next_url': get_safe_redirect_url(request, request.GET.get('next'), ''),
        })


class LoanInterestRatePreviewView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    """The EMI and the months left each choice would give for a new rate (shown live in the rate modal)."""
    def get(self, request, pk):
        loan = get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        try:
            rate = Decimal(request.GET.get('rate', ''))
            if not rate.is_finite():
                return JsonResponse({'ok': False})
            effective = date.fromisoformat(request.GET.get('date', '')) if request.GET.get('date') else timezone.localdate()
        except (InvalidOperation, ValueError):
            return JsonResponse({'ok': False})
        if not 0 <= rate <= 100:
            return JsonResponse({'ok': False})
        schedule = _attach_posted_emi(loan)
        out = {'ok': True}
        try:
            chosen = Decimal(request.GET.get('emi', '')) if request.GET.get('emi') else None
            if chosen is not None and (not chosen.is_finite() or chosen <= 0):
                chosen = None
        except InvalidOperation:
            chosen = None
        for keep in ('emi', 'term') + (('set',) if chosen else ()):
            plan = LoanService.rate_change_plan(loan, rate, effective, keep, emi_now=schedule.amount if schedule else None, new_emi=chosen)
            out[keep] = plan and {'emi': ind_comma(plan['new_emi'], loan.currency), 'months': plan['new_months_left'], 'delta': plan['delta_months']}
        return JsonResponse(out)


class LoanInterestRateCreateView(LoginRequiredMixin, LoanFeatureGateMixin, View):
    def post(self, request, pk):
        loan = get_object_by_uuid_or_pk(Loan, pk, user=request.user)
        form = LoanInterestRateForm(request.POST)
        if not form.is_valid():
            messages.error(request, _("Error updating interest rate."))
            return redirect('loan-detail', pk=loan.uuid)
        rate = form.save(commit=False)
        rate.loan = loan
        keep = form.cleaned_data['keep']
        today = timezone.localdate()
        with transaction.atomic():
            Loan.objects.select_for_update().get(pk=loan.pk)         # (one rate change at a time)
            # The same change sent twice (a double click): the second one finds the first and does nothing
            if LoanInterestRate.objects.filter(loan=loan, interest_rate=rate.interest_rate, effective_date=rate.effective_date).exists():
                messages.info(request, _("This interest rate is already recorded."))
                return redirect('loan-detail', pk=loan.uuid)
            LoanService.apply_pending_rate_changes(loan, today)
            if loan.repayment_type != 'EMI':
                rate.save()
                messages.success(request, _("Interest rate updated successfully!"))
                return redirect('loan-detail', pk=loan.uuid)
            if rate.effective_date > today:
                # Dated ahead: it is recorded now and moves the loan's end (or the EMI) when its day comes
                rate.keep, rate.applied = keep, False
                rate.save()
                messages.success(request, _("Interest rate updated successfully!"))
                messages.info(request, _("This rate starts on %(date)s. The loan's end or its EMI is adjusted then.")
                              % {'date': date_format(rate.effective_date, 'DATE_FORMAT')})
                ph_capture(request.user, 'loan_interest_rate_updated', {'keep': keep})
                return redirect('loan-detail', pk=loan.uuid)
            schedule = _attach_posted_emi(loan)
            # (worked out before the new rate is saved: it starts from the schedule the old rate gave)
            plan = LoanService.rate_change_plan(loan, rate.interest_rate, rate.effective_date, keep,
                                                emi_now=schedule.amount if schedule else None, new_emi=rate.new_emi)
            rate.keep = keep
            rate.save()
            if plan:
                self._apply(request, loan, schedule, plan, rate.effective_date)
        messages.success(request, _("Interest rate updated successfully!"))
        if not plan and keep in ('emi', 'set'):
            messages.warning(request, _("Your EMI would not cover the interest at this rate, so the end of the loan was left as it is."))
        ph_capture(request.user, 'loan_interest_rate_updated', {'keep': keep})
        return redirect('loan-detail', pk=loan.uuid)

    @staticmethod
    def _apply(request, loan, schedule, plan, effective):
        """Carry out what the person chose: move the end of the loan (the EMI stays) or move the EMI (the end stays)."""
        if plan['keep'] == 'set':
            if schedule and schedule.is_active:
                schedule.amount = plan['new_emi']
                schedule.save(update_fields=['amount'])
            if plan['delta_months']:
                loan.duration_months = max(1, int(loan.duration_months) + plan['delta_months'])
                loan.save(update_fields=['duration_months', 'updated_at'])
            messages.info(request, ngettext(
                'Your EMI is now %(emi)s. The loan now ends %(months)s month from now.',
                'Your EMI is now %(emi)s. The loan now ends %(months)s months from now.', plan['new_months_left'])
                          % {'emi': f"{loan.currency}{plan['new_emi']:,.2f}", 'months': plan['new_months_left']})
        elif plan['keep'] == 'emi':
            if plan['delta_months']:
                loan.duration_months = max(1, int(loan.duration_months) + plan['delta_months'])
                loan.save(update_fields=['duration_months', 'updated_at'])
            messages.info(request, ngettext(
                'Your EMI stays the same. The loan now ends %(months)s month from now.',
                'Your EMI stays the same. The loan now ends %(months)s months from now.', plan['new_months_left'])
                          % {'months': plan['new_months_left']})
        elif schedule and schedule.is_active:
            schedule.amount = plan['new_emi']
            schedule.save(update_fields=['amount'])
            messages.info(request, _("The loan still ends on the same date. Your EMI is now %(emi)s.")
                          % {'emi': f"{loan.currency}{plan['new_emi']:,.2f}"})
        else:
            messages.info(request, _("The loan still ends on the same date. Your EMI becomes about %(emi)s.")
                          % {'emi': f"{loan.currency}{plan['new_emi']:,.2f}"})


class LoanRepaymentDeleteView(ConversionSafeDeleteMixin, LoginRequiredMixin, LoanFeatureGateMixin, UUIDOrIntLookupMixin, DeleteView):
    model = LoanRepayment

    def get_queryset(self):
        return LoanRepayment.objects.filter(loan__user=self.request.user)

    def get(self, request, *args, **kwargs):
        return redirect('loan-detail', pk=self.get_object().loan.uuid)

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, _("Repayment deleted successfully."))
        ph_capture(self.request.user, 'loan_repayment_deleted', {})
        return response

    def get_success_url(self):
        next_url = self.request.GET.get('next') or self.request.POST.get('next')
        fallback = reverse_lazy('loan-detail', kwargs={'pk': self.object.loan.uuid})
        if next_url:
            return get_safe_redirect_url(self.request, next_url, fallback)
        return fallback

from __future__ import annotations

import json
import uuid

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView, View

from ..flows import *  # noqa: F403
from ..flows.base import FlowSnapshot, PlanLimitError
from ..flows import telemetry
from ..flows.registry import FlowRegistry



class FlowBaseView(LoginRequiredMixin):
    flow = None

    def _idem_session_key(self):
        return f'flow_idem_{self.kwargs["key"]}'

    def dispatch(self, request, *args, **kwargs):
        key = kwargs.get('key')
        try:
            self.flow = FlowRegistry.get(key)
        except KeyError as exc:
            raise Http404 from exc
        if request.user.is_authenticated and not self.flow.is_available(request.user):
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_idempotency_key(self):
        session_key = self._idem_session_key()
        value = self.request.session.get(session_key)
        if not value:
            value = str(uuid.uuid4())
            self.request.session[session_key] = value
            self.request.session.modified = True
        return value

    def rotate_idempotency_key(self):
        self.request.session[self._idem_session_key()] = str(uuid.uuid4())
        self.request.session.modified = True

    def get_form(self, data=None):
        return self.flow.form_class(data=data, user=self.request.user)

    def get_preview_data(self, form):
        if not form:
            return {}

        data = {}
        if form.is_bound:
            form.is_valid()              # (runs the checks, so there is cleaned data: a preview used to be made from the raw post)
        cleaned_data = getattr(form, 'cleaned_data', {})
        for k, v in cleaned_data.items():
            if v is not None:
                data[k] = v

        if form.is_bound and hasattr(form, 'data'):
            for field_name, field in form.fields.items():
                # Only a field that did not validate is read from what was posted, so the review can still show it for
                # correcting. One the form cleaned to nothing on purpose (the RD's fields once the payout is not monthly)
                # stays out, whatever the hidden step still holds.
                if field_name not in cleaned_data:
                    raw_val = form.data.get(field_name)
                    if raw_val is not None and raw_val != '':
                        try:
                            converted = field.to_python(raw_val)
                            if converted is not None:
                                data[field_name] = converted
                        except Exception:
                            # Unparseable input stays out of the review; the form shows its error.
                            continue
        return data

    @staticmethod
    def field_error_rows(form, confirming):
        """[(field name, [messages])] for the page's error spots.

        While the person is still filling the form (a preview, sent whenever a field changes) a field that is empty
        is not an error yet: "This field is required" appears under every field they have not reached. Those are
        shown only when they confirm. Every other error (an invalid value, dates in the wrong order) shows at once."""
        rows = []
        for field in form:               # (every field: a hidden one, like the funds of a SIP, has errors to show too)
            messages = []
            for error in field.errors.as_data():
                if confirming or error.code != 'required':
                    messages.extend(error.messages)
            rows.append((field.name, messages))
        return rows

    def render_review(self, request, form, preview, status=200, confirming=False):
        preview_data = self.get_preview_data(form)
        review = self.flow.review_context(request.user, form, preview_data)
        return render(
            request,
            'flows/partials/_review.html',
            {
                'flow': self.flow,
                'form': form,
                'preview': preview,
                'review': review,
                'idempotency_key': self.get_idempotency_key(),
                'field_error_rows': self.field_error_rows(form, confirming),
            },
            status=status,
        )




class FlowLandingView(LoginRequiredMixin, TemplateView):
    template_name = 'flows/landing.html'

    def _plan_needed(self, flow) -> str:
        """"Plus plan" when this flow creates something the person's plan does not include at all (the loan flow on
        the Free plan), so the card says so before they fill in the form. Empty otherwise."""
        from finance_tracker.plans import PLAN_DETAILS, get_limit, lowest_tier_with
        tier = self.request.user.profile.active_tier
        for limit_key in getattr(flow, 'limit_map', None) or {}:
            if get_limit(tier, limit_key) == 0:
                needed = lowest_tier_with(limit_key)
                if needed:
                    return str(_('%(plan)s plan')) % {'plan': PLAN_DETAILS[needed]['name']}
        return ''

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        all_flows = FlowRegistry.all()

        categories = [
            {'key': 'all', 'label': _('All')},
            {'key': 'debt', 'label': _('Debt')},
            {'key': 'income', 'label': _('Income')},
            {'key': 'bills', 'label': _('Bills')},
            {'key': 'savings', 'label': _('Savings & investments')},
            {'key': 'assets', 'label': _('Assets')},
        ]

        # What most people set up first, in the order that pays off soonest. Setups still to do come first in this order,
        # then the rest as registered; the first three still to do are marked as the place to start.
        curated_order = ['salary', 'loan', 'sip', 'creditcard', 'rentbill']
        curated_keys = set(curated_order)
        snapshot = FlowSnapshot.for_user(self.request.user)

        flow_items = []
        for key, flow in all_flows.items():
            if not flow.is_available(self.request.user):
                continue
            is_configured = flow.is_configured(self.request.user, snapshot)
            flow_items.append({
                'key': flow.key,
                'category': flow.category,
                'icon': flow.icon,
                'label': str(flow.label),
                'title': str(flow.title),
                'short_title': str(flow.label),
                'description': str(flow.description),
                'tags': [str(t) for t in flow.tags],
                'estimated_time': str(flow.estimated_time),
                'creates': [str(c) for c in flow.creates],
                'is_configured': is_configured,
                'needs_plan': self._plan_needed(flow),
                'is_curated': flow.key in curated_keys,
                'setup_url': reverse('flow-detail', kwargs={'key': flow.key}),
                'edit_url': flow.get_edit_url(self.request.user),
            })

        rank = {key: index for index, key in enumerate(curated_order)}
        flow_items.sort(key=lambda f: (f['is_configured'], rank.get(f['key'], len(rank))))    # (a stable sort)
        for item in flow_items:
            item['is_suggested'] = False
        for item in [f for f in flow_items if not f['is_configured'] and f['is_curated']][:3]:
            item['is_suggested'] = True

        if any(f['category'] == 'family' for f in flow_items):
            categories.append({'key': 'family', 'label': _('Family')})

        configured_count = sum(1 for f in flow_items if f['is_configured'])
        total_count = len(flow_items)
        pct_configured = round((configured_count / total_count) * 100) if total_count > 0 else 0

        todo_flows = [f for f in flow_items if not f['is_configured']]
        configured_flows = [f for f in flow_items if f['is_configured']]

        flows_json = json.dumps(flow_items)
        legacy_categories = FlowRegistry.by_category()

        context.update({
            'categories': categories,
            'legacy_categories': legacy_categories,
            'flows': flow_items,
            'todo_flows': todo_flows,
            'configured_flows': configured_flows,
            'configured_count': configured_count,
            'total_count': total_count,
            'pct_configured': pct_configured,
            'flows_json': flows_json,
            'initial_category': 'all',
            'initial_flow_key': flow_items[0]['key'] if flow_items else 'loan',
        })
        telemetry.event(self.request.user, 'landing_viewed', configured=configured_count, total=total_count)
        return context


class FlowDetailView(FlowBaseView, View):
    template_name = 'flows/detail.html'

    def get(self, request, key):
        telemetry.event(request.user, 'started', flow=self.flow.key)
        form = self.get_form()
        preview_data = self.get_preview_data(form)
        return render(
            request,
            self.template_name,
            {
                'flow': self.flow,
                'form': form,
                'idempotency_key': self.get_idempotency_key(),
                'preview': None,
                'review': self.flow.review_context(request.user, form, preview_data),
            },
        )

    def post(self, request, key):
        form = self.get_form(data=request.POST)
        preview_data = self.get_preview_data(form)
        try:
            preview = self.flow.preview(request.user, preview_data)
        except Exception:
            preview = {'headline': 0, 'bullets': []}

        review = self.flow.review_context(request.user, form, preview_data)
        return render(
            request,
            self.template_name,
            {
                'flow': self.flow,
                'form': form,
                'idempotency_key': self.get_idempotency_key(),
                'preview': preview,
                'review': review,
            },
        )


class FlowPreviewView(FlowBaseView, View):
    def post(self, request, key):
        form = self.get_form(data=request.POST)
        preview_data = self.get_preview_data(form)
        try:
            preview = self.flow.preview(request.user, preview_data)
        except Exception:
            preview = {'headline': 0, 'bullets': []}

        return self.render_review(request, form, preview, status=200)


class FlowCommitView(FlowBaseView, View):
    def post(self, request, key):
        form = self.get_form(data=request.POST)
        if not form.is_valid():
            telemetry.event(request.user, 'confirm_failed', flow=self.flow.key, kind='invalid',
                            field_count=len(form.errors), first_field=next(iter(form.errors), ''))
            preview_data = self.get_preview_data(form)
            try:
                preview = self.flow.preview(request.user, preview_data)
            except Exception:
                preview = {'headline': 0, 'bullets': []}
            return self.render_review(request, form, preview, status=200, confirming=True)

        raw_key = request.POST.get('idempotency_key') or ''
        try:
            idem_key = uuid.UUID(raw_key)
        except ValueError:
            idem_key = uuid.UUID(self.get_idempotency_key())
        try:
            result = self.flow.commit(request.user, form.cleaned_data, idem_key)
            if form.cleaned_data.get('create_historical_entries'):
                from .mixins import process_user_recurring_transactions
                process_user_recurring_transactions(request.user, force=True)
            if self.flow.key == 'loan' and form.cleaned_data.get('loan_payout') == 'STAGES':
                from ..pre_emi import PreEmiService
                PreEmiService.post_due_for_user(request.user)        # (the months of interest that were already due)
        except (ValidationError, RuntimeError) as exc:
            # (a RuntimeError is a currency rate that could not be fetched)
            if not isinstance(exc, ValidationError):
                exc = ValidationError(_("This could not be saved right now because a currency rate could not be fetched. Please try again in a moment."))
            telemetry.event(request.user, 'confirm_failed', flow=self.flow.key,
                            kind='plan_limit' if isinstance(exc, PlanLimitError) else 'error')
            preview = self.flow.preview(request.user, form.cleaned_data)
            # Only a plan limit is a reason to offer the plans; any other problem is shown as the error it is
            preview['warnings' if isinstance(exc, PlanLimitError) else 'errors'] = list(exc.messages)
            return self.render_review(request, form, preview, status=200, confirming=True)

        telemetry.event(request.user, 'completed', flow=self.flow.key)
        # Allow subsequent runs of the same flow in the same session.
        self.rotate_idempotency_key()

        messages.success(request, _('%(label)s created successfully.') % {'label': self.flow.label})
        success_url = self.flow.get_success_url(result)
        if request.headers.get('HX-Request', '').lower() == 'true':
            response = HttpResponse(status=204)
            response['HX-Redirect'] = success_url
            return response
        return redirect(success_url)


import hashlib
import json
import random
import threading
import logging
from datetime import date
from decimal import Decimal, InvalidOperation


def _parse_decimal(val, default=Decimal('0.00')):
    """Safely parse decimal inputs, handling empty strings, formatted currency, and invalid syntax."""
    if val in (None, '', []):
        return default
    try:
        if isinstance(val, str):
            cleaned = val.replace('₹', '').replace('$', '').replace('€', '').replace(',', '').strip()
            if not cleaned:
                return default
            return Decimal(cleaned)
        return Decimal(str(val))
    except (InvalidOperation, TypeError, ValueError):
        return default


from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.utils.decorators import method_decorator
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_POST
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import TemplateView

from ..cache_utils import anonymous_cache_page

logger = logging.getLogger(__name__)

from ..public_features import feature_categories
from ..models import (
    CURRENCY_CHOICES,
    Account,
    Category,
    Expense,
    Income,
    OnboardingEvent,
    SubscriptionPlan,
    UserProfile,
)
from ..services import LoanService


class OnboardingView(LoginRequiredMixin, TemplateView):
    template_name = 'onboarding.html'

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)

        if request.method == 'GET' and request.user.profile.has_seen_tutorial:
            if request.GET.get('force') == 'true' or request.GET.get('preview') == 'true':
                return super().dispatch(request, *args, **kwargs)
            return redirect('home')

        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        from ..onboarding_v2 import (
            compute_cycle_range,
            cycle_sentence,
            get_checklist_items,
            get_or_create_onboarding_state,
            over_limit_message,
            record_onboarding_event,
        )

        context = super().get_context_data(**kwargs)
        user = self.request.user
        state = get_or_create_onboarding_state(user)

        today = timezone.localdate()
        # the 25th is what the page offers until the person picks another day
        payday = state.salary_day or 25
        cycle_start, cycle_end, days_to_payday = compute_cycle_range(payday, today)

        checklist, done_count, total_count = get_checklist_items(user)

        state_data = {
            'current_step': state.current_step,
            'language': user.profile.language or 'en',
            'currency': user.profile.currency or '₹',
            'over_limit_msg': str(over_limit_message(user.profile)),
            'persona': state.persona or getattr(user.profile, 'persona', 'SALARIED'),
            'salary_day': payday,
            'salary_amount': str(state.salary_amount) if state.salary_amount else '',
            'balance_now': str(state.balance_now) if state.balance_now is not None else '',
            'bank_chip': state.bank_chip or '',
            'auto_log_salary': state.auto_log_salary,
            'step1_skipped': state.step1_skipped,
            'step2_skipped': state.step2_skipped,
            'step3_skipped': state.step3_skipped,
            'cycle_start_str': cycle_start.strftime('%d %b'),
            'cycle_end_str': cycle_end.strftime('%d %b'),
            'cycle_text': cycle_sentence(cycle_start, cycle_end),
            'days_to_payday': days_to_payday,
            'expense': {
                'id': state.expense.id if state.expense else None,
                'amount': str(state.expense.amount) if state.expense else '',
                'description': state.expense.description if state.expense else '',
                'category': state.expense.category if state.expense else 'Food & Dining',
                'account': state.expense.account.name if (state.expense and state.expense.account) else '',
                'date': state.expense.date.isoformat() if state.expense else today.isoformat(),
            } if state.expense else None,
        }

        # Plain dicts: the template's json_script encodes them once (a pre-encoded string came out double-encoded, so the page
        # never saw the saved step, salary or bank and always started from its defaults).
        context['state_json'] = state_data
        context['checklist_json'] = ({
            'items': checklist,
            'done_count': done_count,
            'total_count': total_count,
        })
        context['currency_symbol'] = user.profile.currency or '₹'
        context['categories'] = list(Category.objects.filter(user=user).values_list('name', flat=True)) or [
            'Food & Dining', 'Groceries', 'Shopping', 'Bills & Utilities', 'Entertainment', 'Travel', 'Health', 'Miscellaneous'
        ]
        context['accounts'] = list(Account.objects.filter(user=user, is_active=True).values('id', 'name'))

        # Track event when onboarding opens
        # once per person, not on every page load
        if not OnboardingEvent.objects.filter(user=user, event='onboarding_started').exists():
            record_onboarding_event(user, 'onboarding_started', {'current_step': state.current_step})
        record_onboarding_event(user, 'onboarding_step_viewed', {'step': state.current_step})

        return context

    def post(self, request, *args, **kwargs):
        from ..onboarding_v2 import (
            CLIENT_EVENTS,
            compute_cycle_range,
            get_checklist_items,
            get_or_create_onboarding_state,
            cycle_sentence,
            handle_step0,
            handle_step1,
            handle_step2,
            handle_step3_confirm,
            mark_onboarding_finished,
            record_onboarding_event,
            sanitize_client_properties,
        )

        try:
            data = json.loads(request.body)
            action = str(data.get('step') or data.get('action') or '').strip()

            # The shared demo account is read-only (the middleware lets this URL through for the tour's
            # analytics and checklist), so the steps that would create or change data do nothing for it.
            if request.user.username == 'demo' and action not in ('event', 'checklist', 'cycle_range'):
                return JsonResponse({'success': True, 'demo': True})

            if action == 'dismiss_checklist':
                profile = request.user.profile
                profile.dismissed_onboarding_checklist = True
                profile.save(update_fields=['dismissed_onboarding_checklist'])
                record_onboarding_event(request.user, 'checklist_dismissed')
                return JsonResponse({'success': True})

            elif action == 'cycle_range':
                payday = int(data.get('payday', 1))
                c_start, c_end, days_left = compute_cycle_range(payday)
                return JsonResponse({
                    'success': True,
                    'start_str': c_start.strftime('%d %b'),
                    'end_str': c_end.strftime('%d %b'),
                    'text': cycle_sentence(c_start, c_end),
                    'days_left': days_left,
                })

            elif action == 'step0':
                res = handle_step0(request.user, data.get('language'), data.get('currency'), bool(data.get('proceed', False)))
                return JsonResponse(res)

            elif action == 'step1':
                persona = data.get('persona')
                is_skip = bool(data.get('skip', False))
                res = handle_step1(request.user, persona, is_skip=is_skip)
                return JsonResponse(res)

            elif action == 'step2':
                is_skip = bool(data.get('skip', False))
                payday = data.get('payday')
                salary_raw = data.get('salary_amount')
                salary_amount = _parse_decimal(salary_raw, default=None) if salary_raw not in (None, '') else None
                balance_raw = data.get('balance_now')
                # blank means "not typed" (None), which is different from typing 0
                balance_now = _parse_decimal(balance_raw, default=Decimal('0.00')) if balance_raw not in (None, '') else None
                bank_choice = data.get('bank_choice')
                custom_bank_name = data.get('custom_bank_name')
                auto_log = bool(data.get('auto_log_salary', True))

                res = handle_step2(
                    user=request.user,
                    payday=payday,
                    salary_amount=salary_amount,
                    bank_choice=bank_choice,
                    custom_bank_name=custom_bank_name,
                    balance_now=balance_now,
                    auto_log_salary=auto_log,
                    is_skip=is_skip,
                )
                return JsonResponse(res)

            elif action == 'step3_confirm':
                is_skip = bool(data.get('skip', False))
                if is_skip:
                    res = handle_step3_confirm(
                        user=request.user,
                        amount=Decimal('0.00'),
                        description='',
                        category_name='',
                        account_id=None,
                        is_skip=True,
                    )
                    return JsonResponse(res)

                amount = _parse_decimal(data.get('amount'), default=Decimal('0.00'))
                if amount <= 0:
                    return JsonResponse({'success': False, 'error': _('Enter an amount greater than zero.')}, status=400)
                description = (data.get('description') or 'Expense').strip()
                category = (data.get('category') or 'Miscellaneous').strip()
                account_id = data.get('account_id')
                date_str = data.get('date')
                parsed_date = None
                if date_str:
                    try:
                        parsed_date = date.fromisoformat(date_str)
                    except Exception:
                        parsed_date = timezone.localdate()

                res = handle_step3_confirm(
                    user=request.user,
                    amount=amount,
                    description=description,
                    category_name=category,
                    account_id=account_id,
                    date_val=parsed_date,
                    is_skip=False,
                )
                return JsonResponse(res)

            elif action in ('finish', 'complete'):
                res = mark_onboarding_finished(request.user)
                return JsonResponse(res)

            elif action == 'skip_all':
                mark_onboarding_finished(request.user)
                return JsonResponse({'success': True})

            elif action == 'event':
                event_name = data.get('event')
                if event_name in CLIENT_EVENTS:
                    record_onboarding_event(request.user, event_name, sanitize_client_properties(data.get('properties')))
                return JsonResponse({'success': True})

            elif action == 'checklist':
                items, done, total = get_checklist_items(request.user)
                return JsonResponse({'success': True, 'items': items, 'done_count': done, 'total_count': total})

            return JsonResponse({'success': False, 'error': 'Invalid action'}, status=400)

        except (RuntimeError, ValidationError, InvalidOperation, ValueError) as e:
            logger.warning("Onboarding step validation error: %s", e)
            return JsonResponse({
                'success': False,
                'error': _('Unable to save onboarding data. Please check entered values.')
            }, status=400)
        except Exception as e:
            logger.error("Unexpected error during onboarding: %s", e, exc_info=True)
            return JsonResponse({
                'success': False,
                'error': _('Something went wrong, please try again.')
            }, status=400)

LANDING_VARIANT_COOKIE = 'tmr_lp'
LANDING_VARIANTS = ('tour', 'classic')
LANDING_VARIANT_MAX_AGE = 90 * 24 * 3600


class LandingPageView(TemplateView):
    template_name = 'landing.html'
    template_names = {'tour': 'landing.html', 'classic': 'landing_classic.html'}

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect('home')
        return super().dispatch(request, *args, **kwargs)

    @staticmethod
    def _split_is_running():
        percent = getattr(settings, 'LANDING_TOUR_PERCENT', 100)
        return 0 < percent < 100

    def _choose_variant(self, request):
        """Returns (variant, set_cookie). The chosen variant sticks via the first-party tmr_lp cookie."""
        override = request.GET.get('lp')
        if override in LANDING_VARIANTS:
            return override, True
        percent = getattr(settings, 'LANDING_TOUR_PERCENT', 100)
        if percent >= 100:
            return 'tour', False
        if percent <= 0:
            return 'classic', False
        current = request.COOKIES.get(LANDING_VARIANT_COOKIE)
        if current in LANDING_VARIANTS:
            return current, False
        return ('tour' if random.random() * 100 < percent else 'classic'), True

    def get_template_names(self):
        return [self.template_names[self.variant]]

    def get_context_data(self, **kwargs):
        context = self._build_context(**kwargs)
        context['landing_variant'] = self.variant
        return context

    def get(self, request, *args, **kwargs):
        self.variant, set_cookie = self._choose_variant(request)
        response = super().get(request, *args, **kwargs)
        response['Link'] = '</llms.txt>; rel="service-doc", </sitemap.xml>; rel="describedby"'
        # A shared cache (the CDN) may keep the English page for anonymous visitors for a few minutes. Anyone with a
        # session or a chosen language, or who reads another language, always gets their own copy. While the
        # experiment splits visitors (or a ?lp= override is used) the page differs per visitor, so it is never shared.
        shareable = (response.status_code == 200 and (translation.get_language() or '').startswith('en')
                     and settings.SESSION_COOKIE_NAME not in request.COOKIES
                     and settings.LANGUAGE_COOKIE_NAME not in request.COOKIES
                     and not self._split_is_running() and request.GET.get('lp') not in LANDING_VARIANTS)
        response['Cache-Control'] = ('public, max-age=0, s-maxage=300, stale-while-revalidate=3600'
                                     if shareable else 'private, no-cache')
        if self._split_is_running() or request.GET.get('lp') in LANDING_VARIANTS:
            patch_vary_headers(response, ['Cookie'])
        if set_cookie:
            response.set_cookie(LANDING_VARIANT_COOKIE, self.variant, max_age=LANDING_VARIANT_MAX_AGE,
                                samesite='Lax', secure=request.is_secure())
        return response

    def _get_demo_net_worth_breakdown(self):
        from django.core.cache import cache
        from expenses.account_types import ACCOUNT_TYPES, KIND, classify
        from expenses.ledger_read_service import LedgerReadService

        cache_key = 'landing_demo_networth_breakdown'
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        demo_user = User.objects.filter(username='demo').first()
        if not demo_user:
            return []

        try:
            net_worth, base_balances = LedgerReadService.get_net_worth(demo_user)
        except Exception:
            return []

        if not base_balances:
            return []

        account_type_to_group = {}
        for group_name, types in ACCOUNT_TYPES:
            if group_name == 'Legacy':
                continue
            for code, label in types:
                if code not in account_type_to_group:
                    account_type_to_group[code] = group_name

        GROUP_META = {
            'Cash & Bank': {'category': 'cat-cash', 'icon': 'bi-bank', 'label': 'Cash & Bank'},
            'Fixed-Income': {'category': 'cat-fixed', 'icon': 'bi-safe', 'label': 'Fixed-Income'},
            'Investments': {'category': 'cat-invest', 'icon': 'bi-graph-up-arrow', 'label': 'Investments'},
            'Physical Assets': {'category': 'cat-physical', 'icon': 'bi-house-door', 'label': 'Physical Assets'},
            'Short-Term Credit': {'category': 'cat-credit', 'icon': 'bi-credit-card', 'label': 'Credit Card'},
            'Long-Term Loans': {'category': 'cat-loan', 'icon': 'bi-building-down', 'label': 'Loans'},
            'Insurance': {'category': 'cat-insurance', 'icon': 'bi-shield-check', 'label': 'Insurance'},
        }

        # Select representative account (largest absolute valuation) per category group
        accounts_by_id = {acc.id: acc for acc in Account.objects.filter(id__in=base_balances.keys())}
        grouped = {}
        for acc_id, val in base_balances.items():
            account = accounts_by_id.get(acc_id)
            if not account:
                continue
            kind, strat = classify(account.account_type)
            group_name = account_type_to_group.get(account.account_type, 'Cash & Bank')
            abs_val = abs(val)

            if group_name not in grouped or abs_val > grouped[group_name]['abs_value']:
                grouped[group_name] = {
                    'account': account,
                    'value': val,
                    'abs_value': abs_val,
                    'group_name': group_name,
                    'is_liability': (kind == KIND.LIABILITY),
                }

        asset_rows = []
        liability_rows = []

        def _fmt_inr(val):
            val_int = abs(int(round(val)))
            s = str(val_int)
            if len(s) <= 3:
                res = s
            else:
                res = s[-3:]
                s = s[:-3]
                groups = []
                while len(s) > 2:
                    groups.append(s[-2:])
                    s = s[:-2]
                if s:
                    groups.append(s)
                res = ",".join(reversed(groups)) + "," + res
            return res

        for grp_name, data in grouped.items():
            meta = GROUP_META.get(grp_name, {'category': 'cat-cash', 'icon': 'bi-cash', 'label': grp_name})
            row = {
                'name': data['account'].name,
                'category': meta['category'],
                'category_label': meta.get('label', grp_name),
                'icon': meta['icon'],
                'amount': float(data['abs_value']),
                'formatted_amount': _fmt_inr(data['abs_value']),
                'is_liability': data['is_liability'],
            }
            if data['is_liability']:
                liability_rows.append((data['abs_value'], row))
            else:
                asset_rows.append((data['abs_value'], row))

        asset_rows.sort(key=lambda x: x[0], reverse=True)
        liability_rows.sort(key=lambda x: x[0], reverse=True)

        result = [r[1] for r in asset_rows] + [r[1] for r in liability_rows]
        cache.set(cache_key, result, timeout=3600)
        return result

    def _build_context(self, **kwargs):
        from django.core.cache import cache
        context = super().get_context_data(**kwargs)
        plans = SubscriptionPlan.objects.filter(is_active=True)
        context['plans_monthly'] = {p.tier: p for p in plans.filter(duration='MONTHLY')}
        context['plans_yearly'] = {p.tier: p for p in plans.filter(duration='YEARLY')}
        context['plans'] = context['plans_yearly']

        total_users_count = cache.get('landing_total_users_count')
        if total_users_count is None:
            total_users_count = User.objects.count()
            cache.set('landing_total_users_count', total_users_count, timeout=3600)
        context['total_users_count'] = total_users_count

        if self.variant == 'classic':
            context['demo_networth_rows'] = self._get_demo_net_worth_breakdown()
        return context

class FeaturesPageView(TemplateView):
    template_name = 'features.html'

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect('home')
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['features'] = feature_categories()
        return context


class LoanEMICalculatorPageView(TemplateView):
    template_name = 'loan_emi_calculator.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        default_principal = 1000000
        default_rate = 10.5
        default_months = 60
        default_emi = LoanService.calculate_emi(default_principal, default_rate, default_months)

        context.update({
            'default_principal': default_principal,
            'default_rate': default_rate,
            'default_months': default_months,
            'default_emi': default_emi,
            'default_total_payment': default_emi * default_months,
            'default_total_interest': (default_emi * default_months) - default_principal,
        })
        return context

_DEMO_SETUP_LOCK = threading.Lock()


def demo_login(request):
    """
    Logs in the read-only 'demo' user without password authentication.
    Ensures data is always fresh (current month).
    """
    list(messages.get_messages(request))

    def demo_is_stale():
        # With future demo data, last_expense may be in a future month; check current-month data instead.
        demo = User.objects.filter(username='demo').first()
        if demo is None:
            return True
        today = timezone.localdate()
        has_expense = Expense.objects.filter(user=demo, date__year=today.year, date__month=today.month).exists()
        has_income = Income.objects.filter(user=demo, date__year=today.year, date__month=today.month).exists()
        if not (has_expense and has_income):
            return True
        # the demo also reseeds when it was seeded before the newest data existed (family, insurance, refunds, ...)
        from ..demo_seed_extras import marker_present
        return not marker_present(demo)

    def setup_demo_user_serialized():
        """Serialize demo setup so visitors arriving together reseed once, not once each.

        Whoever waits on the lock re-checks afterwards: if the visitor ahead of them already
        refreshed the data there is nothing left to do (a second reseed would wipe the data the
        first one just created while other visitors are browsing it).
        """
        with _DEMO_SETUP_LOCK:
            if connection.vendor == 'postgresql':
                lock_key = 840202607  # Stable advisory lock key for demo setup (across workers).
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_lock(%s)", [lock_key])
                try:
                    if demo_is_stale():
                        call_command('setup_demo_user')
                finally:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_advisory_unlock(%s)", [lock_key])
            elif demo_is_stale():
                call_command('setup_demo_user')

    if demo_is_stale():
        setup_demo_user_serialized()
    user = User.objects.get(username='demo')

    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    messages.success(request, _("🚀 Welcome to Demo Mode! Feel free to explore the app."))
    next_url = request.GET.get('next', '')
    if (next_url.startswith('/') and not next_url.startswith('//') and '\\' not in next_url
            and not any(ord(c) < 32 for c in next_url)
            and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()},
                                                require_https=request.is_secure())):
        return redirect(next_url)
    return redirect('home')

def demo_signup(request):
    """
    Logs out the demo user and redirects to the signup page.
    """
    logout(request)
    return redirect('account_signup')

@method_decorator(anonymous_cache_page(3600), name='dispatch')
class PricingView(TemplateView):
    template_name = 'expenses/pricing.html'

    def get_context_data(self, **kwargs):
        from django.conf import settings
        context = super().get_context_data(**kwargs)
        context['RAZORPAY_KEY_ID'] = settings.RAZORPAY_KEY_ID
        all_plans = list(SubscriptionPlan.objects.filter(is_active=True))
        context['plans_monthly'] = {p.tier: p for p in all_plans if p.duration == 'MONTHLY'}
        context['plans_yearly'] = {p.tier: p for p in all_plans if p.duration == 'YEARLY'}
        context['plans'] = context['plans_yearly']
        # Which plans can renew by themselves (they need a plan at Razorpay); the others are sold for one period at a time
        context['renews'] = {f'{p.tier}_{p.duration}': True for p in all_plans if p.razorpay_plan_id}
        if self.request.user.is_authenticated:
            profile = self.request.user.profile
            context.update(on_trial=profile.on_trial, auto_renews=profile.auto_renews, can_add_time=profile.can_add_time)
            # A plan that is paid for and still running: its end or renewal date is shown on its card
            context['plan_date'] = profile.subscription_end_date if profile.active_tier != 'FREE' and not (
                profile.is_lifetime or context['on_trial']) else None
            # Nothing on the page can start a renewing plan for someone who already has Pro
            context['can_subscribe'] = not (profile.is_pro and not context['on_trial']) and not context['auto_renews']
        # Named among what Pro adds only once everyone on Pro can use it, not while it is being tried by a few
        context['ai_connections'] = settings.MCP_ENABLED and not settings.MCP_ALLOWED_USER_IDS
        return context

def _resend_for_visitor(request):
    """'Resend Email' for someone not signed in (the usual case right after sign-up). The answer is the same whether or
    not the address has an account, so this cannot be used to find out who has one."""
    from allauth.account.models import EmailAddress
    from django.core.cache import cache
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    from finance_tracker.client_ip import client_ip

    from expenses.adapters import RETRY_ADDRESS, SEND_FAILED, CustomAccountAdapter

    try:
        email = str(json.loads(request.body or b'{}').get('email') or '').strip().lower()
        validate_email(email)
    except (ValueError, AttributeError, ValidationError):
        return JsonResponse({'success': False, 'error': _("Please enter a valid email address.")}, status=400)

    ip_key = f'resend_verify_ip_{client_ip(request)}'
    cache.add(ip_key, 0, 3600)
    if cache.incr(ip_key) > 10:
        return JsonResponse({'success': False, 'error': _("Too many requests. Please try again later.")}, status=429)
    if not cache.add(f'resend_verify_to_{hashlib.sha256(email.encode()).hexdigest()}', True, 900):
        return JsonResponse({'success': False, 'error': _("Please wait 15 minutes before requesting another email.")}, status=429)

    address = EmailAddress.objects.filter(email__iexact=email, verified=False, user__is_active=True).first()
    if address and not CustomAccountAdapter().is_email_bomb_risk(address.email, user=address.user)[0]:
        address.send_confirmation(request, signup=True)
        # a failure here must not show on the next page: only an address with an account can fail
        request.session.pop(SEND_FAILED, None)
        request.session.pop(RETRY_ADDRESS, None)
    return JsonResponse({'success': True, 'message': _("If that address is waiting to be confirmed, we've sent the email.")})


def resend_verification_email(request):
    """
    AJAX view to resend verification email.

    Rate-limited to prevent email bombing:
      - Active user check: Inactive users cannot send emails.
      - Per-user/email DB-backed cooldown: 15 minutes between consecutive sends.
      - Per-user/email DB-backed daily cap: 3 sends per 24 h window.
      - Secondary cache-backed cooldown (300 s) for fast non-DB rejection.
    """
    from django.core.cache import cache

    from allauth.account.internal.flows.email_verification import (
        send_verification_email_for_user,
    )
    from allauth.account.models import EmailAddress
    from expenses.adapters import SEND_FAILED, CustomAccountAdapter

    if request.method != 'POST':
        return JsonResponse({'success': False}, status=400)

    if not request.user.is_authenticated:
        return _resend_for_visitor(request)

    user = request.user

    # 0. Active user check
    if not user.is_active:
        return JsonResponse(
            {'success': False, 'error': 'Account is inactive.'},
            status=403,
        )

    # 1. DB-backed rate limiting check (via CustomAccountAdapter)
    adapter = CustomAccountAdapter()
    is_blocked, error_message = adapter.is_email_bomb_risk(user.email, user=user)
    if is_blocked:
        return JsonResponse(
            {'success': False, 'error': str(error_message)},
            status=429,
        )

    # 2. Fast cache-backed cooldown check
    COOLDOWN_SECONDS = 900   # 15 minutes
    MAX_PER_DAY = 3          # hard daily cap

    cooldown_key = f'resend_verify_cooldown_{user.pk}'
    daily_key    = f'resend_verify_daily_{user.pk}'

    if cache.get(cooldown_key):
        return JsonResponse(
            {'success': False, 'error': 'Please wait 15 minutes before requesting another email.'},
            status=429,
        )

    daily_count = cache.get(daily_key, 0)
    if daily_count >= MAX_PER_DAY:
        return JsonResponse(
            {'success': False, 'error': 'You have reached the daily limit for verification emails. Please try again tomorrow.'},
            status=429,
        )

    email = user.email
    try:
        email_address = EmailAddress.objects.get(user=user, email=email)
        if not email_address.verified:
            request.session.pop(SEND_FAILED, None)
            send_verification_email_for_user(request, user)
            if request.session.get(SEND_FAILED):       # not sent: no cooldown, they can try again
                return JsonResponse({'success': False, 'error': _("We couldn't send the email. Please try again.")}, status=502)

            # Arm cooldown and increment daily counter
            cache.set(cooldown_key, True, timeout=COOLDOWN_SECONDS)
            cache.set(daily_key, daily_count + 1, timeout=86400)

            return JsonResponse({'success': True})
        return JsonResponse({'success': False, 'error': 'Already verified'})
    except EmailAddress.DoesNotExist:
        return JsonResponse({'success': False, 'error': 'Email not found'})

@require_POST
def retry_confirmation_email(request):
    """'Try again' on the page after sign-up, where nobody is signed in yet: sends only to the address whose email
    just failed for this visitor."""
    from allauth.account.models import EmailAddress
    from django.core.cache import cache

    from expenses.adapters import RETRY_ADDRESS, CustomAccountAdapter

    user_id, email = request.session.get(RETRY_ADDRESS) or (None, '')
    address = EmailAddress.objects.filter(user_id=user_id, email__iexact=email, verified=False, user__is_active=True).first()
    if address and cache.add(f'retry_confirmation_{address.pk}', True, 30):
        if not CustomAccountAdapter().is_email_bomb_risk(address.email, user=address.user)[0]:
            address.send_confirmation(request, signup=True)
    return redirect('account_email_verification_sent')


class PromptStateView(LoginRequiredMixin, View):
    """Remember what this person answered or closed (see expenses/prompts.py). Sent by the page when they tap, never
    on load, so it costs nothing while a page is shown."""
    MAX_BODY = 512

    def post(self, request, *args, **kwargs):
        import json

        from django.db import transaction

        from .. import prompts
        from ..models import UserProfile

        if len(request.body) > self.MAX_BODY:
            return JsonResponse({'status': 'error'}, status=400)
        try:
            data = json.loads(request.body or b'{}')
        except ValueError:
            return JsonResponse({'status': 'error'}, status=400)
        if not isinstance(data, dict):
            return JsonResponse({'status': 'error'}, status=400)
        with transaction.atomic():
            profile = UserProfile.objects.select_for_update().filter(user=request.user).first()
            if profile is None:
                return JsonResponse({'status': 'error'}, status=400)
            new = prompts.apply(prompts.state_of(profile), str(data.get('key') or ''), str(data.get('action') or ''),
                                data.get('value') if isinstance(data.get('value'), str) else None)
            if new is None:
                return JsonResponse({'status': 'error'}, status=400)
            prompts.save(request.user.pk, new)
            if data['key'] == 'reminder_amounts' and request.user.username != 'demo':
                UserProfile.objects.filter(pk=profile.pk).update(reminder_amounts=data['value'] == 'on')
        return JsonResponse({'status': 'success'})


class UpdatePWALoginView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        request.user.last_login = timezone.now()
        request.user.save(update_fields=['last_login'])
        return JsonResponse({'status': 'success'})

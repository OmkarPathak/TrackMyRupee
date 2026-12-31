"""The Simple dashboard: one calm page with what a person needs each day. It is what /dashboard/ shows for someone who chose
Simple in Profile settings (see `home_view`), and it makes only a handful of light queries; the Net Worth card loads after the
page has painted, like the Detailed dashboard's, and the one insight is fetched from the insights panel."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from .. import dashboard_simple, prompts, simple_layout
from .dashboard_networth import get_net_worth_card

# Anything in the address other than these means the person asked for the Detailed dashboard's filters (a link from
# elsewhere, an old bookmark): that visit shows the Detailed page, so those links keep working.
SIMPLE_PARAMS = {'tour', 'checkin', 'add'}         # (checkin, add: the daily check-in, static/js/day_drawer.js)


def wants_simple(request) -> bool:
    profile = getattr(request.user, 'profile', None)
    return bool(profile and profile.dashboard_view == profile.SIMPLE_DASHBOARD and set(request.GET) <= SIMPLE_PARAMS)


def simple_home_view(request):
    from ..models import Expense, Income
    from .dashboard import _apply_prompts, should_offer_tour, should_show_tutorial

    user, profile = request.user, request.user.profile
    # Someone new, with nothing added yet, goes to the first-time setup (as on the Detailed dashboard)
    if not profile.has_seen_tutorial and not (Expense.objects.filter(user=user).exists() or Income.objects.filter(user=user).exists()):
        return redirect('onboarding')
    today = timezone.localdate()
    layout = simple_layout.resolve(profile.simple_layout)
    context = dashboard_simple.build(user, today, layout)
    show_tutorial = should_show_tutorial(request)
    empty = {block_id for block_id, key in (('coming_up', 'coming_up'), ('recent', 'recent'), ('goals', 'goals'), ('cards', 'cards'), ('available_cash', 'cash_accounts')) if not context[key]}
    context['rows'] = simple_layout.arrange(layout, empty=empty)       # the insight's own template checks INSIGHTS_ON

    window_year = prompts.yir_year(today)
    context.update({
        'currency_symbol': profile.currency,
        'show_tutorial': show_tutorial,
        'offer_tour': should_offer_tour(request),
        'is_net_worth_locked': not profile.has_net_worth_access,
        'show_year_in_review': bool(window_year and Expense.objects.filter(user=user, date__year=window_year).exists()),
        'year_in_review_year': window_year,
        'today': today,
    })
    context.update(_setup_checklist(user, profile))
    _apply_prompts(request, context, has_any_data=not context['is_new_user'])
    return render(request, 'expenses/dashboard_simple.html', context)


def _setup_checklist(user, profile) -> dict:
    """The same "finish setting up" progress the Detailed dashboard shows after the first-time setup."""
    if not profile.onboarding_completed_at or profile.dismissed_onboarding_checklist:
        return {'show_onboarding_checklist': False}
    from ..onboarding_v2 import get_checklist_items

    items, done, total = get_checklist_items(user)
    if done >= total:
        return {'show_onboarding_checklist': False}
    return {'show_onboarding_checklist': True, 'checklist_done': done, 'checklist_total': total,
            'checklist_next': [item for item in items if not item['done']][:3]}


@login_required
@require_GET
def simple_cash(request):
    """The Available cash card of the Simple dashboard, fetched after the page has painted from the same cached figures as the
    Accounts page and the Detailed dashboard, so all three agree."""
    nw = get_net_worth_card(request.user)
    html = render_to_string('expenses/partials/_simple_cash.html', {
        'cash': nw['available_cash'], 'currency_symbol': nw['currency_symbol'], 'accounts': dashboard_simple.cash_account_count(request.user)})
    response = HttpResponse(html)
    response['Cache-Control'] = 'private, no-store'
    return response


@login_required
@require_GET
def simple_networth(request):
    """The Net Worth card of the Simple dashboard, fetched after the page has painted. It reads the same cached figures as
    the Detailed dashboard's card, so the two always agree."""
    nw = get_net_worth_card(request.user)
    show_trend = simple_layout.resolve(request.user.profile.simple_layout).opts('net_worth')['trend']
    history = nw['net_worth_trend'][:nw['forecast_index_start']] if show_trend and nw.get('net_worth_trend') else []
    html = render_to_string('expenses/partials/_simple_networth.html', {
        'nw': nw, 'currency_symbol': nw['currency_symbol'], 'sparkline': dashboard_simple.sparkline_points(history),
    })
    response = HttpResponse(html)
    response['Cache-Control'] = 'private, no-store'
    return response


@login_required
@require_POST
def simple_layout_save(request):
    """Save what the Dashboard (Simple) tab of the Profile settings posted: which cards the Simple dashboard shows, in what order, and
    how each one is set. "Reset" puts back the standard layout. The shared demo account is read-only."""
    profile = request.user.profile
    if request.user.username != 'demo':
        if 'reset' in request.POST:
            saved, note = {}, _('The Simple dashboard is back to the standard layout.')
        else:
            saved, note = simple_layout.to_saved(simple_layout.from_form(request.POST)), _('Your Simple dashboard is saved.')
        profile.simple_layout = saved
        profile.save(update_fields=['simple_layout'])
        messages.success(request, note)
    return redirect(reverse('profile-settings') + '#home')

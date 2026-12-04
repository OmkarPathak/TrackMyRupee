"""The Simple dashboard: one calm page with what a person needs each day. It is what /dashboard/ shows for someone who chose
Simple in Profile settings (see `home_view`), and it makes only a handful of light queries; the Net Worth card loads after the
page has painted, like the Detailed dashboard's, and the one insight is fetched from the insights panel."""
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_GET

from .. import dashboard_simple, prompts, simple_layout
from .dashboard_networth import get_net_worth_card

# Anything in the address other than these means the person asked for the Detailed dashboard's filters (a link from
# elsewhere, an old bookmark): that visit shows the Detailed page, so those links keep working.
SIMPLE_PARAMS = {'tour'}


def wants_simple(request) -> bool:
    profile = getattr(request.user, 'profile', None)
    return bool(profile and profile.dashboard_view == profile.SIMPLE_DASHBOARD and set(request.GET) <= SIMPLE_PARAMS)


def simple_home_view(request):
    from ..models import Expense
    from .dashboard import _apply_prompts, should_show_tutorial

    user, profile = request.user, request.user.profile
    today = timezone.localdate()
    layout = simple_layout.resolve(profile.simple_layout)
    context = dashboard_simple.build(user, today, layout)
    show_tutorial = should_show_tutorial(request)
    empty = {block_id for block_id, key in (('coming_up', 'coming_up'), ('recent', 'recent'), ('goals', 'goals')) if not context[key]}
    context['rows'] = simple_layout.arrange(layout, empty=empty)       # the insight's own template checks INSIGHTS_ON

    window_year = prompts.yir_year(today)
    context.update({
        'currency_symbol': profile.currency,
        'show_tutorial': show_tutorial,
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
def simple_networth(request):
    """The Net Worth card of the Simple dashboard, fetched after the page has painted. It reads the same cached figures as
    the Detailed dashboard's card, so the two always agree."""
    nw = get_net_worth_card(request.user)
    history = nw['net_worth_trend'][:nw['forecast_index_start']] if nw.get('net_worth_trend') else []
    html = render_to_string('expenses/partials/_simple_networth.html', {
        'nw': nw, 'currency_symbol': nw['currency_symbol'], 'sparkline': dashboard_simple.sparkline_points(history),
    })
    response = HttpResponse(html)
    response['Cache-Control'] = 'private, no-store'
    return response

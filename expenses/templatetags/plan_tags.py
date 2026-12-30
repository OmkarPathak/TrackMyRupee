from django import template
from django.conf import settings
from django.utils.translation import gettext

from finance_tracker import plans

register = template.Library()


def _ai_connections():
    """AI connections are offered on the plan pages only once they are open to everyone."""
    return settings.MCP_ENABLED and not settings.MCP_ALLOWED_USER_IDS


@register.inclusion_tag('components/plan_feature_list.html')
def plan_feature_list(tier, trial=False):
    """The ticked list on a plan's card. The lines come from finance_tracker/plans.py. ``trial``: say that it can be tried free."""
    lines = plans.plan_features(tier, ai=_ai_connections())
    if trial:
        lines[-1] = f"{gettext('7-day free trial')} · {lines[-1]}"
    return {'lines': lines}


@register.simple_tag
def next_plan(tier):
    """The plan above this one, for an upgrade message: its name and price, what it adds, and what the person has now."""
    higher = plans.NEXT_TIER.get(tier)
    if not higher:
        return None
    details = plans.PLAN_DETAILS[higher]
    return {
        'tier': higher, 'name': details['name'], 'price': details['price_monthly'],
        'adds': plans.plan_unlocks(tier, ai=_ai_connections(), first='budget_categories'),
        'now_name': plans.PLAN_DETAILS[tier]['name'], 'now': plans.plan_features(tier),
        'categories': plans.get_limit(tier, 'budget_categories'),
    }

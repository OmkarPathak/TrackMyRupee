from django import template
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from ..insights import prefs, registry
from ..insights.gating import plan_of, surface_allowed
from ..insights.types import Surface
from ..insights.labels import MODULE_LABELS

register = template.Library()


@register.inclusion_tag('expenses/partials/_insights_settings.html', takes_context=True)
def insights_settings(context):
    """The Insights section of the Settings page: its own small form, posted to its own endpoint."""
    profile = context['request'].user.profile
    current = prefs.get(profile)
    return {
        'request': context['request'],
        'enabled': current['enabled'],
        'notify': current['notify'],
        'push': current['push'],
        'emergency_months': current['emergency_months'],
        'digest': current['digest'],
        'digest_available': surface_allowed(Surface.DIGEST, plan_of(profile)),
        'emergency_choices': prefs.EMERGENCY_MONTHS,
        'modules': [{'value': m.value, 'label': MODULE_LABELS[m], 'on': m.value not in current['modules_off']}
                    for m in registry.modules_with_rules()],
    }


@register.simple_tag(takes_context=True)
def insight_strip(context, modules):
    """The insight line of a list page. Normally part of the page, so the list below does not jump; when there is nothing
    stored to show yet, the page asks for it once it has painted."""
    if not context.get('INSIGHTS_ON'):
        return ''
    from ..insights.views import strip_for_page
    ready = strip_for_page(context['request'], modules)
    if ready is not None:
        return mark_safe(ready)        # noqa: S308 - our own rendered template
    return format_html('<div hx-get="{}?surface=module&modules={}&strip=1" hx-trigger="load" hx-swap="outerHTML"></div>',
                       reverse('insights-panel'), modules)

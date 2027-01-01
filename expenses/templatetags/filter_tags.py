import json
from django import template
from django.utils.safestring import mark_safe

register = template.Library()

# Same escapes Django's json_script uses: keeps user-controlled strings from closing the
# surrounding <script> element or being read as HTML.
_JSON_SCRIPT_ESCAPES = {
    ord('<'): '\\u003C',
    ord('>'): '\\u003E',
    ord('&'): '\\u0026',
    0x2028: '\\u2028',
    0x2029: '\\u2029',
}


def _script_safe_json(value):
    return mark_safe(json.dumps(value).translate(_JSON_SCRIPT_ESCAPES))


def _name_chosen_values(config, config_dict, request, applied_state):
    """Add what the chosen values are called ('CASH_WALLET' is Cash) to the filters whose options are only asked for
    when they are opened, so a chip is drawn with its name from the start. Costs nothing while no such filter is on."""
    user, applied = getattr(request, 'user', None), (applied_state or {}).get('filters') or {}
    if user is None or not user.is_authenticated:
        return
    for filter_def, written in zip(config.filters, config_dict['filters']):
        if filter_def.source != 'dynamic':
            continue
        values = applied.get(filter_def.key) or []
        chosen = {str(v) for v in [*(values if isinstance(values, (list, tuple)) else [values]), *request.GET.getlist(filter_def.key)] if v}
        if chosen:
            written['chosen'] = [{'value': o['value'], 'label': o['label']} for o in filter_def.get_options_list(user=user) if o['value'] in chosen]


@register.inclusion_tag('components/filter_toolbar.html', takes_context=True)
def render_filter_toolbar(context, config, applied_state=None):
    if applied_state is None:
        applied_state = context.get('applied_state', {})

    # Ensure config object serialization
    config_dict = config.to_dict() if hasattr(config, 'to_dict') else config
    if hasattr(config, 'to_dict'):
        _name_chosen_values(config, config_dict, context.get('request'), applied_state)

    return {
        'request': context.get('request'),
        'filter_config': config,
        'filter_config_json': _script_safe_json(config_dict),
        'applied_state_json': _script_safe_json(applied_state),
        'applied_state': applied_state,
    }

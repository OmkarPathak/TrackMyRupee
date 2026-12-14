"""Optional form fields get a small × that clears them (static/js/clearable_fields.js).

Whether a field is optional is only known for certain when it is drawn (a form can change a field's `required` after it is
built, and some required fields lose their `required` attribute because a searchable widget stands in for them), so the
mark is made here, at render time, from the Django field itself: every optional text, number, date and long-text field is marked
`data-clearable`. An optional dropdown gets a `data-placeholder`, which makes the app's searchable dropdown (app_base.js) show its
own ×. A field that must not have one carries `data-no-clear` in its widget attrs.
"""
from django.forms import BoundField, ModelChoiceField, widgets
from django.forms.renderers import DjangoTemplates
from django.utils.translation import gettext as _

# Fields where a cleared value is not "no value": passwords, files, switches, choices of several, groups of widgets, hidden data
NEVER = (widgets.PasswordInput, widgets.FileInput, widgets.HiddenInput, widgets.CheckboxInput, widgets.RadioSelect,
         widgets.SelectMultiple, widgets.CheckboxSelectMultiple, widgets.MultiWidget, widgets.NullBooleanSelect,
         widgets.SelectDateWidget)
TEXT_LIKE = (widgets.TextInput, widgets.NumberInput, widgets.EmailInput, widgets.URLInput, widgets.DateInput,
             widgets.DateTimeInput, widgets.TimeInput, widgets.Textarea)
NOT_VALUES = ('search',)        # a search box is cleared by its own control


def _empty_label(field):
    """The text of a dropdown's empty choice, or None when it has none (a dropdown that has no empty choice cannot be cleared)."""
    if isinstance(field, ModelChoiceField):
        return field.empty_label if field.empty_label is not None else None
    choices = getattr(field, 'choices', None)
    if not isinstance(choices, (list, tuple)):
        return None             # (choices made on demand are not run twice just to look)
    for value, label in choices:
        if isinstance(label, (list, tuple)):                       # a group: (name, [(value, label), ...])
            for sub_value, sub_label in label:
                if sub_value in ('', None):
                    return str(sub_label or '')
        elif value in ('', None):
            return str(label or '')
    return None


class ClearableBoundField(BoundField):
    def build_widget_attrs(self, attrs, widget=None):
        attrs = super().build_widget_attrs(attrs, widget)
        widget = widget or self.field.widget
        field = self.field
        if field.required or field.disabled or widget.is_hidden or isinstance(widget, NEVER):
            return attrs
        if 'data-no-clear' in widget.attrs or 'data-no-clear' in attrs or attrs.get('readonly') or widget.attrs.get('readonly'):
            return attrs
        if isinstance(widget, widgets.Select):
            label = _empty_label(field)
            if label is None:
                return attrs
            attrs.setdefault('data-clearable', '')
            if 'data-placeholder' not in widget.attrs:
                attrs['data-placeholder'] = label if label.strip('-– ') else _('Select...')
        elif isinstance(widget, TEXT_LIKE) and getattr(widget, 'input_type', '') not in NOT_VALUES:
            attrs.setdefault('data-clearable', '')
        return attrs


class AppFormRenderer(DjangoTemplates):
    bound_field_class = ClearableBoundField

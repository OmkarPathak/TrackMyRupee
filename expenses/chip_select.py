"""A short list of choices drawn as a row of chips, over the ordinary <select>.

The <select> stays in the page (hidden), so the form saves, validates and is read by the page's own scripts exactly as before;
tapping a chip sets it and fires its "change" event (static/js/chip_select.js). Use it for lists of about eight choices or fewer.
"""
from datetime import date, timedelta

from django import forms
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext_lazy as _


class ChipSelect(forms.Select):
    def __init__(self, attrs=None, choices=(), *, icons=None, primary=None, tiles=False, blank=False):
        """``icons``: {choice value: Bootstrap Icons class}. ``primary``: the values shown as chips, in that order; the rest
        wait under a "More" chip (opened as it is when one of them is chosen). ``tiles``: square tiles (icon above the
        label) in one row that scrolls sideways, instead of chips that wrap."""
        super().__init__(attrs, choices)
        self.icons = icons or {}
        self.primary = list(primary) if primary else None
        self.tiles = tiles
        self.blank = blank      # draw the empty choice as a chip too (when "nothing" is an answer, like "at maturity")

    def use_required_attribute(self, initial):
        return False        # the select is hidden, and a browser cannot focus a hidden field to say it is missing; the form checks it

    def _chips(self, value):
        options = [(str(v), label) for v, label in self.choices if v is not None and (self.blank or v != '')]
        if self.primary:
            by_value = dict(options)
            options = [(v, by_value[v]) for v in self.primary if v in by_value] + [(v, l) for v, l in options if v not in self.primary]
        shown = len(self.primary) if self.primary else len(options)
        return [{'value': v, 'label': label, 'icon': self.icons.get(v, ''), 'extra': i >= shown, 'selected': v == value}
                for i, (v, label) in enumerate(options)]

    def render(self, name, value, attrs=None, renderer=None):
        value = '' if value is None else str(value)
        listed = [str(v) for v, _label in self.choices]
        if listed and value not in listed:
            value = listed[0]       # a browser shows the first option of a dropdown that has no value: light that chip too
        attrs = dict(attrs or {})
        select = super().render(name, value, dict(attrs, hidden='hidden', **{'class': 'd-none', 'data-chip-input': ''}), renderer)
        chips = self._chips(value)
        opened = any(c['extra'] and c['selected'] for c in chips)
        stop = next((c['value'] for c in chips if c['selected']), chips[0]['value'] if chips else None)

        def chip(c):
            return format_html(
                '<button type="button" class="tmr-chip{}{}{}" role="radio" aria-checked="{}" tabindex="{}" data-chip-value="{}"{}>{}{}</button>',
                ' tmr-chip--tile' if self.tiles else '', ' active' if c['selected'] else '', ' d-none' if c['extra'] and not opened else '',
                'true' if c['selected'] else 'false', 0 if c['value'] == stop else -1, c['value'],
                format_html(' data-chip-extra') if c['extra'] else '',
                format_html('<i class="bi {}" aria-hidden="true"></i>', c['icon']) if c['icon'] else '', c['label'])

        more = ''
        if any(c['extra'] for c in chips):
            more = format_html(
                '<button type="button" class="tmr-chip tmr-chip-more{}" data-chip-more aria-expanded="{}">{} <i class="bi bi-chevron-down" aria-hidden="true"></i></button>',
                ' d-none' if opened else '', 'true' if opened else 'false', _('More'))
        return format_html('<div class="tmr-chip-select{}" data-chip-select>{}<div class="tmr-chip-row" role="radiogroup"{}>{}{}</div></div>',
                           ' tmr-chip-select--tiles' if self.tiles else '', select, format_html(' aria-labelledby="{}"', f'{attrs["id"]}_label') if attrs.get('id') else '',
                           format_html_join('', '{}', ((chip(c),) for c in chips)), more)


class DateChipInput(forms.DateInput):
    """A date field drawn like the New Expense form's: "Today", "Yesterday" and "Pick date" chips (static/js/chip_select.js).

    The date input is still the field (same name, id, format and value): it sits invisibly over the "Pick date" chip, which
    opens the browser's date picker and shows the chosen date. The other two chips only set it and fire "input" and "change"."""

    def __init__(self, attrs=None, format=None):
        super().__init__({'type': 'date', 'class': 'tmr-date-overlay', **(attrs or {})}, format)

    def render(self, name, value, attrs=None, renderer=None):
        today = timezone.localdate()
        shown = value.isoformat() if isinstance(value, date) else str(value or '')[:10]
        days = ((_('Today'), today), (_('Yesterday'), today - timedelta(days=1)))
        chips = format_html_join('', '{}', ((format_html(
            '<button type="button" class="tmr-flow-cat{}" data-date-chip="{}" aria-pressed="{}">{}</button>',
            ' active' if day.isoformat() == shown else '', day.isoformat(), 'true' if day.isoformat() == shown else 'false', label),)
            for label, day in days))
        custom = bool(shown) and shown not in {day.isoformat() for _label, day in days}
        return format_html(
            '<div class="tmr-chip-select tmr-date-chips" data-date-chips><div class="tmr-chip-row" role="group">{}'
            '<label class="tmr-flow-cat tmr-date-pick{}"><span data-date-face data-pick-label="{}">{}</span>{}</label></div></div>',
            chips, ' active' if custom else '', _('Pick date'), _('Pick date'), super().render(name, value, attrs, renderer))

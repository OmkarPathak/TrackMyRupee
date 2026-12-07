"""A short list of choices drawn as a row of chips, over the ordinary <select>.

The <select> stays in the page (hidden), so the form saves, validates and is read by the page's own scripts exactly as before;
tapping a chip sets it and fires its "change" event (static/js/chip_select.js). Use it for lists of about eight choices or fewer.
"""
from django import forms
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext_lazy as _


class ChipSelect(forms.Select):
    def __init__(self, attrs=None, choices=(), *, icons=None, primary=None, tiles=False):
        """``icons``: {choice value: Bootstrap Icons class}. ``primary``: the values shown as chips, in that order; the rest
        wait under a "More" chip (opened as it is when one of them is chosen). ``tiles``: square tiles (icon above the
        label) in one row that scrolls sideways, instead of chips that wrap."""
        super().__init__(attrs, choices)
        self.icons = icons or {}
        self.primary = list(primary) if primary else None
        self.tiles = tiles

    def use_required_attribute(self, initial):
        return False        # the select is hidden, and a browser cannot focus a hidden field to say it is missing; the form checks it

    def _chips(self, value):
        options = [(str(v), label) for v, label in self.choices if v not in (None, '')]
        if self.primary:
            by_value = dict(options)
            options = [(v, by_value[v]) for v in self.primary if v in by_value] + [(v, l) for v, l in options if v not in self.primary]
        shown = len(self.primary) if self.primary else len(options)
        return [{'value': v, 'label': label, 'icon': self.icons.get(v, ''), 'extra': i >= shown, 'selected': v == value}
                for i, (v, label) in enumerate(options)]

    def render(self, name, value, attrs=None, renderer=None):
        value = '' if value is None else str(value)
        attrs = dict(attrs or {})
        select = super().render(name, value, dict(attrs, hidden='hidden', **{'class': 'd-none', 'data-chip-input': ''}), renderer)
        chips = self._chips(value)
        opened = any(c['extra'] and c['selected'] for c in chips)
        stop = next((c['value'] for c in chips if c['selected']), None) or (chips[0]['value'] if chips else None)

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

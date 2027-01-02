"""The pieces a phone's "Look closer" page is made of: a figure, one sentence, a chart, what is chosen in it, and short lists.

Each function returns a plain dict that ``templates/expenses/partials/_phone_block.html`` draws, so a finished page can be kept in
the cache. Charts are HTML and SVG drawn on the server; ``static/js/phone_report.js`` only moves the choice from one bar or point to
another, because every readout is already on the page.
"""
from __future__ import annotations

from decimal import Decimal

from django.utils.formats import date_format
from django.utils.html import conditional_escape, format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _

from ..utils import translate_digits

ZERO = Decimal('0')


# ── Words ──────────────────────────────────────────────────────────

def strong(value, tone: str = ''):
    """A part of a sentence that stands out, green when it is good and red when it is not."""
    return format_html('<b class="ps-b ps-{}">{}</b>', tone, value) if tone else format_html('<b class="ps-b">{}</b>', value)


def say(text: str, **parts):
    """A translated sentence with its amounts and names put in: everything is escaped, and only ``strong`` parts carry markup."""
    return mark_safe(str(conditional_escape(text)) % {key: conditional_escape(value) for key, value in parts.items()})      # noqa: S308


def joined(*sentences):
    return mark_safe(' '.join(str(conditional_escape(s)) for s in sentences if s))      # noqa: S308


def listed(names: list[str]) -> str:
    """ "Rent", "Rent and Food", "Rent, Food and Travel"."""
    if len(names) > 2:
        return _('%(a)s, %(b)s and %(c)s') % {'a': names[0], 'b': names[1], 'c': names[2]}
    return _('%(a)s and %(b)s') % {'a': names[0], 'b': names[1]} if len(names) == 2 else ''.join(names)


def number(value) -> str:
    return translate_digits(str(value))


def day_name(day, pattern: str = 'D j M') -> str:
    return translate_digits(date_format(day, pattern))


# ── A page and its pieces ──────────────────────────────────────────

def screen(key: str, figure: str, unit: str, lead, blocks: list, when: str = '', against: str = '', exact: str = '') -> dict:
    return {'key': key, 'figure': figure, 'unit': unit, 'lead': lead, 'blocks': [b for b in blocks if b], 'when': when, 'against': against,
            'exact': exact}


def head(title: str, note: str = '', href: str = '', link: str = '') -> dict:
    return {'kind': 'head', 'title': title, 'note': note, 'href': href, 'link': link}


def foot(text) -> dict | None:
    return {'kind': 'foot', 'text': text} if text else None


def note(text) -> dict | None:
    return {'kind': 'note', 'text': text} if text else None


def button(text: str, href: str) -> dict:
    return {'kind': 'button', 'text': text, 'href': href}


def split(parts, big: bool = True) -> dict:
    """One bar cut by share: [(amount, tone)]."""
    total = sum((Decimal(str(a)) for a, _t in parts if a > 0), ZERO) or Decimal(1)
    return {'kind': 'split', 'big': big, 'parts': [{'grow': round(float(Decimal(str(a)) / total * 100), 2), 'tone': t} for a, t in parts if a > 0]}


def legend(items) -> dict:
    return {'kind': 'legend', 'items': [{'text': text, 'tone': tone} for text, tone in items]}


def stats(items) -> dict:
    return {'kind': 'stats', 'items': [{'name': n, 'value': v, 'tone': t} for n, v, t in items]}


def rows(items: list[dict]) -> dict | None:
    """A list. A row holds title and amount, and may hold: text, side, side_tone, tone (a colour), icon, raw (a category, for its
    icon), href, spark, bar (0-100, with bar_tone), add (a link for its button)."""
    return {'kind': 'rows', 'items': items} if items else None


def readout(name: str, items: list[dict], on: int = 0) -> dict:
    """What is chosen in the chart called ``name``. An item holds title, amount, lines [(name, value, tone)], href and link."""
    for i, item in enumerate(items):
        item['on'] = i == on
        item['lines'] = [{'name': n, 'value': v, 'tone': t} for n, v, t in item.get('lines', ())]
    return {'kind': 'readout', 'name': name, 'items': items}


def switch(names: list[str], panels: list[list]) -> dict:
    return {'kind': 'switch', 'panels': [{'name': n, 'blocks': [b for b in p if b], 'on': i == 0} for i, (n, p) in enumerate(zip(names, panels))]}


def part(value, tone: str = '', text: str = '', outline: bool = False) -> dict:
    return {'value': value, 'tone': tone, 'text': text, 'outline': outline}


def bars(name: str, columns: list[dict], label: str, *, on: int = -1, many: bool = False, pairs: bool = False, rule: tuple | None = None,
         wash: int = -1, down_share: float = 0.0) -> dict | None:
    """Bars. A column holds: label, text (over it), parts (stacked from the line up, or side by side with ``pairs``), down (a value
    below the line), cut (the bar is taller than it is drawn), full (said aloud), tone_text.

    ``rule`` is (value, words): a dashed line across. ``wash``: the columns from this one on are what comes next."""
    def height(c):
        values = [Decimal(str(p['value'])) for p in c.get('parts', ())]
        return max(values, default=ZERO) if pairs else sum(values, ZERO)
    top = max([height(c) for c in columns] + ([Decimal(str(rule[0]))] if rule else []) + [ZERO])
    low = max([Decimal(str(c.get('down', 0))) for c in columns] + [ZERO])
    if top <= 0 and low <= 0:
        return None
    for i, c in enumerate(columns):
        for p in c.get('parts', ()):
            p['size'] = round(float(Decimal(str(p.pop('value'))) / (top or 1) * 100), 2)
        c['parts'] = [p for p in c.get('parts', ()) if p['size'] > 0 or pairs]
        c['down_size'] = round(float(Decimal(str(c.pop('down', 0))) / (low or 1) * 100), 2)
        c['on'] = i == on
        c['next'] = 0 <= wash <= i
    share = float(down_share or (low / (top + low) if low else 0))
    share = min(max(share, .25), .75) if low else 0.0
    return {'kind': 'bars', 'name': name, 'columns': columns, 'label': label, 'many': many, 'pairs': pairs, 'below': bool(low), 'picks': on >= 0,
            'up': round(150 * (1 - share)) if low else 150, 'down': round(170 * share) if low else 0,
            'rule': {'at': round(float(Decimal(str(rule[0])) / (top or 1) * 100), 2), 'text': rule[1]} if rule else None}


def line_path(values: list, low, high, count: int) -> dict:
    """An SVG line through ``values`` in a 100 by 100 box (stretched to its place by the page), and the area under it."""
    span = float(high - low) or 1.0
    step = 100 / max(count - 1, 1)
    points = [(round(i * step, 2), round(100 - (float(v) - float(low)) / span * 100, 2)) for i, v in enumerate(values)]
    path = 'M' + ' L'.join(f'{x},{y}' for x, y in points)
    return {'line': path, 'area': f'{path} L{points[-1][0]},100 L{points[0][0]},100 Z', 'end_x': points[-1][0],
            'end_y': points[-1][1], 'points': points}


def mark(x: float, y: float, text: str = '', *, tone: str = '', bold: bool = False, under: bool = False, edge: str | None = None, dot: bool = True) -> dict:
    if edge is None:
        edge = 'start' if x < 18 else 'end' if x > 78 else ''
    return {'x': x, 'y': y, 'text': text, 'tone': tone, 'bold': bold, 'under': under, 'edge': edge, 'dot': dot}


def plot(label: str, lines: list[dict], marks: list[dict], axis: list[tuple], *, name: str = '', picks: list | None = None, on: int = -1,
         height: int = 160) -> dict:
    """Lines. ``lines``: {d, kind} with kind 'main', 'then', 'plan', 'ahead' or 'area'. ``axis``: [(x, words)]. ``picks``: the
    points a finger can choose, each with an item in the readout of the same name."""
    return {'kind': 'plot', 'label': label, 'lines': lines, 'marks': marks, 'name': name, 'on': on, 'height': height,
            'picks': ';'.join(f'{x},{y}' for x, y in picks) if picks else '', 'last': len(picks) - 1 if picks else 0,
            'pick': {'x': picks[on][0], 'y': picks[on][1]} if picks else None,
            'band': _band(picks, on) if picks else None,
            'axis': [{'x': x, 'text': t, 'edge': 'start' if x < 12 else 'end' if x > 88 else ''} for x, t in axis]}


def _band(picks: list, on: int) -> dict:
    left = picks[on - 1][0] if on > 0 else picks[0][0]
    return {'x': left, 'width': round(picks[on][0] - left, 2)}


def spark(values: list) -> dict | None:
    """A small line on its own scale. One that hardly moves is drawn flat, not stretched into a mountain."""
    values = [Decimal(str(v)) for v in values]
    if len(values) < 2:
        return None
    low, high = min(values), max(values)
    least = max(abs(high), abs(low)) * Decimal('0.12') or Decimal(1)
    if high - low < least:
        middle = (high + low) / 2
        low, high = middle - least / 2, middle + least / 2
    path = line_path(values, low, high, len(values))
    return {'d': path['line'], 'x': path['end_x'], 'y': path['end_y']}


def progress(items: list[dict]) -> dict | None:
    """Rows whose bar is the point: title, side, side_tone, icon, under (left and right, below the bar), width, tone, over."""
    return {'kind': 'progress', 'items': items} if items else None

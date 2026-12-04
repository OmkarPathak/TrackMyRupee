"""Which cards the Simple dashboard shows, in what order, and how each one is set.

The top card ("Safe to spend today") is fixed. Every other card is a *block* with a fixed size: `full` takes a whole row, `half`
sits in one of two columns. A person's choices are kept in `UserProfile.simple_layout` as plain JSON::

    {"blocks": [{"id": "goals", "on": false}, {"id": "coming_up", "on": true, "opts": {"days": 14}}, ...],
     "hide_empty": false}

Nothing saved (`{}`) means the layout the page has always had. Whatever is saved is checked here on the way out: a card that
no longer exists is dropped, one added later starts at the end (switched off unless it is one of the original cards), a
repeated card counts once, and an option that is not one of the allowed values falls back to its default. So a stale or
hand-edited value can never break the page.
"""
from __future__ import annotations

from dataclasses import dataclass, field

FULL, HALF = 'full', 'half'


@dataclass(frozen=True)
class Block:
    id: str
    size: str
    default_on: bool = True
    # option name -> (default, allowed values); an option is a choice from a short list, never free text
    options: dict = field(default_factory=dict)
    # the cards that can be hidden when they have nothing to show
    hideable_when_empty: bool = False


COUNTS = (3, 4, 6, 8)
BLOCKS = {b.id: b for b in (
    Block('stats', FULL),
    Block('coming_up', HALF, options={'days': (7, (7, 14, 30)), 'limit': (4, COUNTS)}, hideable_when_empty=True),
    Block('recent', HALF, options={'limit': (4, COUNTS)}, hideable_when_empty=True),
    Block('net_worth', HALF),
    Block('goals', HALF, options={'limit': (2, (1, 2, 3, 5))}, hideable_when_empty=True),
    Block('insight', FULL),
    Block('shortcuts', FULL),
)}
DEFAULT_ORDER = tuple(BLOCKS)


@dataclass(frozen=True)
class Placed:
    """One card in the person's layout, with its options already checked."""
    id: str
    on: bool
    opts: dict

    @property
    def size(self) -> str:
        return BLOCKS[self.id].size

    @property
    def template(self) -> str:
        return f'expenses/simple/_{self.id}.html'


@dataclass(frozen=True)
class Layout:
    blocks: tuple
    hide_empty: bool = False

    def is_on(self, block_id: str) -> bool:
        return any(b.id == block_id and b.on for b in self.blocks)

    def opts(self, block_id: str) -> dict:
        for b in self.blocks:
            if b.id == block_id:
                return b.opts
        return {}


def _checked_opts(block: Block, given) -> dict:
    given = given if isinstance(given, dict) else {}
    out = {}
    for name, (default, allowed) in block.options.items():
        value = given.get(name, default)
        out[name] = value if value in allowed and not isinstance(value, bool) else default
    return out


def resolve(raw) -> Layout:
    """The layout to draw for whatever is saved (anything, including nothing), always complete and valid."""
    raw = raw if isinstance(raw, dict) else {}
    saved = raw.get('blocks') if isinstance(raw.get('blocks'), list) else []
    placed, seen = [], set()
    for entry in saved:
        block_id = entry.get('id') if isinstance(entry, dict) else None
        if block_id not in BLOCKS or block_id in seen:
            continue
        seen.add(block_id)
        block = BLOCKS[block_id]
        on = entry.get('on', block.default_on)
        placed.append(Placed(block_id, on if isinstance(on, bool) else block.default_on, _checked_opts(block, entry.get('opts'))))
    for block_id in DEFAULT_ORDER:            # nothing saved, or a card added since: after the others, with its own default
        if block_id not in seen:
            block = BLOCKS[block_id]
            placed.append(Placed(block_id, block.default_on, _checked_opts(block, None)))
    return Layout(tuple(placed), hide_empty=raw.get('hide_empty') is True)


def arrange(layout: Layout, *, empty=frozenset(), insights_on: bool = True) -> list[dict]:
    """The page below the top card as rows. A `full` card is a row of its own; `half` cards go two to a row in order, and a
    half card left alone (the last one, or the one before a full card) fills its row so the page never has a gap in it.

    `empty` holds the ids of the cards that have nothing to show; they are skipped when the person chose to hide those."""
    shown = []
    for b in layout.blocks:
        if not b.on or (b.id == 'insight' and not insights_on):
            continue
        if layout.hide_empty and b.id in empty and BLOCKS[b.id].hideable_when_empty:
            continue
        shown.append(b)

    rows, pending = [], []

    def flush():
        for i in range(0, len(pending), 2):
            chunk = pending[i:i + 2]
            rows.append({'kind': 'pair' if len(chunk) == 2 else 'single', 'blocks': list(chunk)})
        pending.clear()

    for b in shown:
        if b.size == FULL:
            flush()
            rows.append({'kind': 'full', 'blocks': [b]})
        else:
            pending.append(b)
    flush()
    return rows

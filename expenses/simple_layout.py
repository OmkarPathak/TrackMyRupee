"""Which cards the Simple dashboard shows, in what order, and how each one is set.

The top card ("Safe to spend today") is fixed in place. Every other card is a *block* with a fixed size: `full` takes a whole
row, `half` sits in one of two columns. A person's choices are kept in `UserProfile.simple_layout` as plain JSON::

    {"blocks": [{"id": "goals", "on": false}, {"id": "coming_up", "on": true, "opts": {"days": 14}}, ...],
     "hero": {"pace": false}, "hide_empty": false}

Nothing saved (`{}`) means the layout the page has always had. Whatever is saved is checked here on the way out: a card that
no longer exists is dropped, one added later starts at the end (switched off unless it is one of the original cards), a
repeated card counts once, and an option that is not one of the allowed values falls back to its default. So a stale or
hand-edited value can never break the page.

An option is one of three kinds: a `choice` from a short list, a `switch` (on or off), or a `list` (an ordered pick from a
fixed set, for example which of Income, Spent and Saved to show, and in what order).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from django.utils.translation import gettext_lazy as _

FULL, HALF = 'full', 'half'
CHOICE, SWITCH, LIST = 'choice', 'switch', 'list'


@dataclass(frozen=True)
class Opt:
    kind: str
    default: object
    allowed: tuple = ()              # for a choice: the values; for a list: the items it may hold
    label: object = ''
    names: dict = field(default_factory=dict)       # value -> the words shown for it


def choice(default, allowed, label, names=None):
    return Opt(CHOICE, default, tuple(allowed), label, names or {})


def switch(default, label):
    return Opt(SWITCH, default, (True, False), label)


def ordered(default, allowed, label, names):
    return Opt(LIST, tuple(default), tuple(allowed), label, names)


@dataclass(frozen=True)
class Block:
    id: str
    size: str
    title: object
    help: object
    default_on: bool = True
    options: dict = field(default_factory=dict)
    # the cards that can be hidden when they have nothing to show
    hideable_when_empty: bool = False
    # a card that is not worth a place on the page while it has nothing to say, whatever the person's hide-empty choice
    quiet_when_empty: bool = False


# the links in the Shortcuts card: key -> (words, icon, url name, query string, who it is for), in the standard order
SHORTCUTS = {
    'detailed': (_('Detailed dashboard'), 'speedometer2', 'home', '?view=detailed', ''),
    'transactions': (_('Transactions'), 'list-columns-reverse', 'all-transactions', '', ''),
    'expenses': (_('Expenses'), 'credit-card', 'expense-list', '', ''),
    'income': (_('Income'), 'cash-coin', 'income-list', '', ''),
    'budgets': (_('Budgets'), 'wallet2', 'budget', '', ''),
    'subscriptions': (_('Subscriptions'), 'arrow-repeat', 'recurring-list', '', ''),
    'calendar': (_('Calendar'), 'calendar3', 'calendar', '', ''),
    'accounts': (_('Accounts'), 'bank', 'account-list', '', ''),
    'investments': (_('Investments'), 'pie-chart', 'holding-list', '', ''),
    'family': (_('Family'), 'people', 'family-home', '', 'family'),
    'loans': (_('Loans'), 'shield-lock', 'loan-list', '', 'loans'),
    'big_purchases': (_('Big purchases'), 'gem', 'capital-event-list', '', ''),
    'goals': (_('Goals'), 'bullseye', 'goal-list', '', ''),
    'analytics': (_('Analytics'), 'graph-up-arrow', 'analytics', '', ''),
    'guided_setup': (_('Guided Setup'), 'diagram-3', 'tmr-flows', '', ''),
    'settings': (_('Settings'), 'gear', 'settings-home', '', ''),
}

# the few links shown until the person picks their own; the rest are one tap away in the All pages sheet on a phone
DEFAULT_SHORTCUTS = ('transactions', 'budgets', 'accounts', 'investments', 'goals')

COUNTS = (3, 4, 6, 8)
ROWS = choice(4, COUNTS, _('How many'), {n: str(n) for n in COUNTS})

BLOCKS = {b.id: b for b in (
    Block('stats', FULL, _('Income, Spent, Saved'), _('The three figures for this month.'), options={
        'tiles': ordered(('income', 'spent', 'saved'), ('income', 'spent', 'saved'), _('Which figures, and in what order'),
                         {'income': _('Income'), 'spent': _('Spent'), 'saved': _('Saved')}),
    }),
    Block('insight', FULL, _("Today's note"), _('One thing about your own money, new each day you fill in.')),
    Block('coming_up', HALF, _('Coming up'), _('Bills, EMIs and subscriptions due soon.'), hideable_when_empty=True, quiet_when_empty=True, options={
        'days': choice(7, (7, 14, 30), _('Look ahead'), {7: _('7 days'), 14: _('14 days'), 30: _('30 days')}),
        'limit': ROWS,
        'sort': choice('date', ('date', 'amount'), _('Order'), {'date': _('Soonest first'), 'amount': _('Biggest first')}),
        'income': switch(True, _('Include income you expect')),
        'transfers': switch(True, _('Include transfers and investments')),
    }),
    Block('recent', HALF, _('Recent'), _('Your latest transactions.'), hideable_when_empty=True, options={
        'limit': ROWS,
        'transfers': switch(True, _('Include transfers')),
    }),
    Block('net_worth', HALF, _('Net worth'), _('What you own less what you owe.'), options={
        'trend': switch(True, _('Show the trend line')),
    }),
    Block('available_cash', HALF, _('Available cash'), _('What you can spend today, across your cash and bank accounts.'), default_on=False,
          hideable_when_empty=True),
    Block('goals', HALF, _('Goals'), _('The goals closest to done.'), hideable_when_empty=True, options={
        'limit': choice(2, (1, 2, 3, 5), _('How many'), {n: str(n) for n in (1, 2, 3, 5)}),
        'order': choice('progress', ('progress', 'created'), _('Order'),
                        {'progress': _('Closest to done'), 'created': _('Newest first')}),
    }),
    Block('cards', HALF, _('Credit cards'), _('What you owe on each card, and when the next bill is.'), default_on=False,
          hideable_when_empty=True, options={
        'limit': ROWS,
        'sort': choice('owed', ('owed', 'soonest', 'name'), _('Order'),
                       {'owed': _('Most owed first'), 'soonest': _('Next bill first'), 'name': _('By name')}),
        'owing': switch(True, _('Only cards with something owed')),
        'limit_pct': switch(True, _('Show how much of the limit is used')),
    }),
    Block('shortcuts', FULL, _('Shortcuts'), _('Links to the rest of the app.'), options={
        'links': ordered(DEFAULT_SHORTCUTS, tuple(SHORTCUTS), _('Which links, and in what order'), {k: v[0] for k, v in SHORTCUTS.items()}),
    }),
)}
DEFAULT_ORDER = tuple(BLOCKS)

# the top card is not in the list (it never moves or switches off), but its parts can be shown or hidden
HERO_OPTIONS = {
    'bar': switch(True, _('The progress bar')),
    'pace': switch(True, _('The mark for an even pace')),
    'chip': switch(True, _('The "On track" note')),
    'link': switch(True, _('The "See the budget" link')),
}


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
    hero: dict = field(default_factory=dict)

    def is_on(self, block_id: str) -> bool:
        return any(b.id == block_id and b.on for b in self.blocks)

    def opts(self, block_id: str) -> dict:
        for b in self.blocks:
            if b.id == block_id:
                return b.opts
        return {}


def _checked(opt: Opt, value):
    """`value` if it is allowed for this option, otherwise the option's default."""
    if opt.kind == SWITCH:
        return value if isinstance(value, bool) else opt.default
    if opt.kind == LIST:
        if not isinstance(value, (list, tuple)) or not value:
            return list(opt.default)
        picked = []
        for item in value:
            if item in opt.allowed and item not in picked:
                picked.append(item)
        return picked or list(opt.default)
    return value if value in opt.allowed and not isinstance(value, bool) else opt.default


def _checked_opts(options: dict, given) -> dict:
    given = given if isinstance(given, dict) else {}
    return {name: _checked(opt, given.get(name, opt.default)) for name, opt in options.items()}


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
        placed.append(Placed(block_id, on if isinstance(on, bool) else block.default_on, _checked_opts(block.options, entry.get('opts'))))
    for block_id in DEFAULT_ORDER:            # nothing saved, or a card added since: after the others, with its own default
        if block_id not in seen:
            block = BLOCKS[block_id]
            placed.append(Placed(block_id, block.default_on, _checked_opts(block.options, None)))
    return Layout(tuple(placed), hide_empty=raw.get('hide_empty') is True, hero=_checked_opts(HERO_OPTIONS, raw.get('hero')))


def arrange(layout: Layout, *, empty=frozenset(), insights_on: bool = True) -> list[dict]:
    """The page below the top card as rows. A `full` card is a row of its own; `half` cards go two to a row in order, and a
    half card left alone (the last one, or the one before a full card) fills its row so the page never has a gap in it.

    `empty` holds the ids of the cards that have nothing to show; they are skipped when the person chose to hide those."""
    shown = []
    for b in layout.blocks:
        if not b.on or (b.id == 'insight' and not insights_on):
            continue
        if b.id in empty and (BLOCKS[b.id].quiet_when_empty or (layout.hide_empty and BLOCKS[b.id].hideable_when_empty)):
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


# ---- saving: the settings form to JSON, and back to something the form can draw ----

def _pick(opt: Opt, post, key: str):
    """What the form sent for one option (None when it sent nothing usable, so the default applies)."""
    if opt.kind == SWITCH:
        return key in post
    if opt.kind == LIST:
        return post.getlist(key)
    sent = post.get(key)
    return next((v for v in opt.allowed if str(v) == sent), None)


def from_form(post) -> dict:
    """The saved form of what the settings page posted. It is checked again by `resolve` whenever it is read."""
    order, seen = [], set()
    for block_id in post.getlist('order'):
        if block_id in BLOCKS and block_id not in seen:
            seen.add(block_id)
            order.append(block_id)
    blocks = []
    for block_id in order:
        opts = {}
        for name, opt in BLOCKS[block_id].options.items():
            value = _pick(opt, post, f'opt__{block_id}__{name}')
            if value is not None:
                opts[name] = value
        blocks.append({'id': block_id, 'on': f'on__{block_id}' in post, 'opts': opts})
    hero = {name: _pick(opt, post, f'hero__{name}') for name, opt in HERO_OPTIONS.items()}
    return {'blocks': blocks, 'hero': hero, 'hide_empty': 'hide_empty' in post}


def to_saved(raw) -> dict:
    """Checked and complete, so what is stored never depends on this module's defaults staying the same."""
    layout = resolve(raw)
    return {'blocks': [{'id': b.id, 'on': b.on, 'opts': b.opts} for b in layout.blocks], 'hero': layout.hero,
            'hide_empty': layout.hide_empty}


def describe(layout: Layout) -> list[dict]:
    """The cards for the settings page, in the person's order, each with its options ready to draw."""
    out = []
    for b in layout.blocks:
        block = BLOCKS[b.id]
        out.append({'id': b.id, 'title': block.title, 'help': block.help, 'on': b.on,
                    'fields': [_field(f'opt__{b.id}__{name}', opt, b.opts[name]) for name, opt in block.options.items()]})
    return out


def describe_hero(layout: Layout) -> list[dict]:
    return [_field(f'hero__{name}', opt, layout.hero[name]) for name, opt in HERO_OPTIONS.items()]


def _field(key: str, opt: Opt, value) -> dict:
    field_ = {'key': key, 'kind': opt.kind, 'label': opt.label, 'value': value}
    if opt.kind == CHOICE:
        field_['choices'] = [{'value': v, 'label': opt.names.get(v, v), 'selected': v == value} for v in opt.allowed]
    elif opt.kind == LIST:
        # the ones shown first, in their order, then the ones left out
        items = list(value) + [i for i in opt.allowed if i not in value]
        field_['items'] = [{'value': i, 'label': opt.names.get(i, i), 'on': i in value} for i in items]
    return field_

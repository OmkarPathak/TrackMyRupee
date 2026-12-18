"""How each tab of the Investments page can be sorted.

One Sort menu sits beside the filter and offers the choices of the tab that is open. The choice of every tab is kept in the
one ``sort`` parameter of the address, as ``tab.choice`` pairs joined by commas (``market.gain_desc,sold.name_asc``), so a
reload, a shared link and a filter change all keep it. The first choice of a tab is its default (Market: biggest gain first; the other tabs
keep the order they had before sorting existed), and it is left out of the address.
"""
from django.utils.translation import gettext as _

TABS = ('market', 'deposits', 'schemes', 'sips', 'sold')


def _text(value):
    return (value or '').lower()


# Each choice: (key, label, value of one row, highest first?). A row that has no value for the choice always goes last.
# `money` turns an amount in a row's own currency into the person's currency, so rows in two currencies compare fairly.
def _market(money):
    return [
        ('gain_desc', _('Gain, highest'), lambda h: money(h.gain, h.currency) if h.has_gain else None, True),
        ('gain_asc', _('Gain, lowest'), lambda h: money(h.gain, h.currency) if h.has_gain else None, False),
        ('invested_desc', _('Invested, highest'), lambda h: money(h.cost_basis, h.currency), True),
        ('invested_asc', _('Invested, lowest'), lambda h: money(h.cost_basis, h.currency), False),
        ('value_desc', _('Current value, highest'), lambda h: money(h.current_value, h.currency), True),
        ('value_asc', _('Current value, lowest'), lambda h: money(h.current_value, h.currency), False),
        ('name_asc', _('Name, A to Z'), lambda h: _text(h.instrument_name), False),
        ('name_desc', _('Name, Z to A'), lambda h: _text(h.instrument_name), True),
        ('added', _('Order added'), lambda h: h.pk, False),
    ]


def _deposit_like(money):
    return [
        ('value_desc', _('Value today, highest'), lambda r: r['value'], True),
        ('value_asc', _('Value today, lowest'), lambda r: r['value'], False),
        ('invested_desc', _('Invested, highest'), lambda r: r['invested'], True),
        ('invested_asc', _('Invested, lowest'), lambda r: r['invested'], False),
        ('gain_desc', _('Gain, highest'), lambda r: r['gain'], True),
        ('rate_desc', _('Rate, highest'), lambda r: r['rate'], True),
        ('maturity_asc', _('Matures, soonest'), lambda r: r['maturity'], False),
        ('name_asc', _('Name, A to Z'), lambda r: _text(r['name']), False),
        ('name_desc', _('Name, Z to A'), lambda r: _text(r['name']), True),
    ]


def _sips(money):
    return [
        ('next_asc', _('Next date, soonest'), lambda r: r['next_date'], False),
        ('amount_desc', _('Amount, highest'), lambda r: r['amount'], True),
        ('amount_asc', _('Amount, lowest'), lambda r: r['amount'], False),
        ('name_asc', _('Name, A to Z'), lambda r: _text(r['name']), False),
        ('name_desc', _('Name, Z to A'), lambda r: _text(r['name']), True),
    ]


def _sold(money):
    return [
        ('last_desc', _('Last sold, latest'), lambda r: r['last'], True),
        ('last_asc', _('Last sold, earliest'), lambda r: r['last'], False),
        ('received_desc', _('Received, highest'), lambda r: money(r['received'], r['holding'].currency), True),
        ('received_asc', _('Received, lowest'), lambda r: money(r['received'], r['holding'].currency), False),
        ('gain_desc', _('Gain, highest'), lambda r: money(r['realized'], r['holding'].currency), True),
        ('gain_asc', _('Gain, lowest'), lambda r: money(r['realized'], r['holding'].currency), False),
        ('name_asc', _('Name, A to Z'), lambda r: _text(r['holding'].instrument_name), False),
        ('name_desc', _('Name, Z to A'), lambda r: _text(r['holding'].instrument_name), True),
    ]


def _choices(tab, money):
    return {'market': _market, 'deposits': _deposit_like, 'schemes': _deposit_like, 'sips': _sips, 'sold': _sold}[tab](money)


def sort_groups():
    """What the toolbar offers: {tab: [{key, label}, ...]}, the first one being that tab's default."""
    return {tab: [{'key': key, 'label': label} for key, label, _value, _high in _choices(tab, lambda amount, _currency: amount)]
            for tab in TABS}


def parse(raw):
    """{tab: choice} from the address's ``sort`` value; anything unknown is ignored (a stale link must not break the page)."""
    chosen = {}
    for token in (raw or '').split(','):
        tab, _dot, key = token.strip().partition('.')
        if tab in TABS and key in {c[0] for c in _choices(tab, lambda amount, _currency: amount)}:
            chosen[tab] = key
    return chosen


def apply(rows, tab, raw, money=lambda amount, _currency: amount):
    """The rows of ``tab`` in the order the person chose (the tab's default when they chose nothing)."""
    rows = list(rows)
    choices = _choices(tab, money)
    key = parse(raw).get(tab) or choices[0][0]
    _key, _label, value, highest_first = next(c for c in choices if c[0] == key)
    with_value = [r for r in rows if value(r) is not None]
    without = [r for r in rows if value(r) is None]
    with_value.sort(key=value, reverse=highest_first)          # (sorted() is stable, so equal rows keep their order)
    return with_value + without

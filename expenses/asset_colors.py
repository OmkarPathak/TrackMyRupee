"""One colour for each kind of holding, so the same money looks the same on Home, Accounts and Net worth.

The colours themselves are the --asset-* variables in static/style.css (they change with the theme); this module only decides which
of them a group of accounts takes, from the group's name."""

# the first token found in a group's key (its name in capitals, other characters as underscores) decides; debt before the rest so
# "Short-Term Credit" and loans never read as something owned
_TOKENS = (
    (('CREDIT', 'LOAN', 'LIABIL'), 'debt'),
    (('CASH', 'BANK', 'LIQUID'), 'cash'),
    (('DEPOSIT', 'FIXED'), 'deposit'),
    (('INVEST', 'MARKET', 'EQUITY'), 'invest'),
    (('PHYSICAL', 'INSURANCE', 'PROPERTY'), 'property'),
)


def asset_class(group_key: str) -> str:
    """'cash', 'deposit', 'invest', 'property', 'debt' or 'other' for a group key such as CASH_BANK or SHORT_TERM_CREDIT."""
    key = (group_key or '').upper()
    for tokens, name in _TOKENS:
        if any(token in key for token in tokens):
            return name
    return 'other'


def asset_color(group_key: str) -> str:
    """The CSS colour to paint a group with (a variable, so it follows light and dark mode)."""
    return f'var(--asset-{asset_class(group_key)})'

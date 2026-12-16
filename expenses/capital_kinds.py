"""Which way a capital event (a "big purchase") moves the money on its account.

A leaf module (it imports nothing from the app) so models, the ledger, the savings maths and the views can all read the
same rule: only a gift you received brings money INTO its account; every other kind takes money out.
"""

CAPITAL_INFLOW_SUBTYPES = ('gift_received',)


def capital_account_sign(subtype) -> int:
    """+1 when a capital event of this kind adds to its account's balance, -1 when it takes from it."""
    return 1 if subtype in CAPITAL_INFLOW_SUBTYPES else -1

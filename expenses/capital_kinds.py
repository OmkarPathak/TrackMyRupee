"""Which way a capital event (a "big purchase") moves the money on its account.

A leaf module (it imports nothing from the app) so models, the ledger, the savings maths and the views can all read the
same rule: only a gift you received brings money INTO its account; every other kind takes money out.
"""

CAPITAL_INFLOW_SUBTYPES = ('gift_received',)

# Only money paid to the lender lowers a loan. A down payment goes to the seller and the loan amount never included it:
# it stays linked to the loan as a record of what the purchase cost.
LOAN_PAYDOWN_SUBTYPES = ('loan_prepayment',)


def capital_account_sign(subtype) -> int:
    """+1 when a capital event of this kind adds to its account's balance, -1 when it takes from it."""
    return 1 if subtype in CAPITAL_INFLOW_SUBTYPES else -1

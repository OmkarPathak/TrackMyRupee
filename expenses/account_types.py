"""
expenses/account_types.py
=========================
Single source of truth for account type classification and valuation strategy.

This is a pure, DB-free module — it imports nothing from Django models.
All other modules (ledger_read_service, utils, forms) import from here.

Design principles:
- Unknown / future codes → (KIND.ASSET, STRATEGY.BALANCE): never raises, never crashes
- Liabilities carry negative ledger balances (existing convention, unchanged)
- Classification is a read-side / display / valuation concern only
- DO NOT change the ledger sign convention or ASSET hardcoding in _get_or_create_account_ledger
"""

from __future__ import annotations

from enum import Enum

from django.utils.translation import gettext_lazy as _


class KIND(str, Enum):
    """Whether an account contributes positively (ASSET) or negatively (LIABILITY) to net worth."""
    ASSET = "ASSET"
    LIABILITY = "LIABILITY"


class STRATEGY(str, Enum):
    """
    Valuation strategy — how current_value is computed for this account type.

    BALANCE            — ledger-derived balance (cash/bank accounts, fallback for all)
    HOLDINGS           — Σ latest Valuation.value per active Holding
    DEPOSIT            — ledger balance; optionally principal + accrued_interest if deposit_* fields set
    REVOLVING_CREDIT   — ledger balance (already negative when owed)
    LOAN_OUTSTANDING   — outstanding principal from linked Loan or ledger fallback
    PHYSICAL_VALUATION — latest AssetValuation.value of linked PhysicalAsset
    INSURANCE_SURRENDER— latest surrender value = latest AssetValuation.value of linked PhysicalAsset
    """
    BALANCE = "BALANCE"
    HOLDINGS = "HOLDINGS"
    DEPOSIT = "DEPOSIT"
    REVOLVING_CREDIT = "REVOLVING_CREDIT"
    LOAN_OUTSTANDING = "LOAN_OUTSTANDING"
    PHYSICAL_VALUATION = "PHYSICAL_VALUATION"
    INSURANCE_SURRENDER = "INSURANCE_SURRENDER"


# ---------------------------------------------------------------------------
# ACCOUNT_TYPE_META
# ---------------------------------------------------------------------------
# Maps every account_type code (new + legacy) to (KIND, STRATEGY).
# Authoritative table — update here when adding new codes.
# ---------------------------------------------------------------------------
ACCOUNT_TYPE_META: dict[str, tuple[KIND, STRATEGY]] = {
    # ── Liquid & Cash Assets ─────────────────────────────────────────────────
    "CASH_WALLET":    (KIND.ASSET, STRATEGY.BALANCE),
    "SAVINGS_ACCOUNT": (KIND.ASSET, STRATEGY.BALANCE),
    "SALARY_ACCOUNT": (KIND.ASSET, STRATEGY.BALANCE),
    "CURRENT_ACCOUNT": (KIND.ASSET, STRATEGY.BALANCE),
    "DIGITAL_WALLET": (KIND.ASSET, STRATEGY.BALANCE),

    # ── Fixed-Income & Govt Schemes (Assets) ─────────────────────────────────
    "FD":          (KIND.ASSET, STRATEGY.DEPOSIT),
    "RD":          (KIND.ASSET, STRATEGY.DEPOSIT),
    "PPF":         (KIND.ASSET, STRATEGY.DEPOSIT),
    "EPF":         (KIND.ASSET, STRATEGY.DEPOSIT),
    "VPF":         (KIND.ASSET, STRATEGY.DEPOSIT),
    "NPS":         (KIND.ASSET, STRATEGY.DEPOSIT),
    "SSY":         (KIND.ASSET, STRATEGY.DEPOSIT),
    "POST_OFFICE": (KIND.ASSET, STRATEGY.DEPOSIT),
    "APY":         (KIND.ASSET, STRATEGY.DEPOSIT),

    # ── Market-Linked Investments (Assets) ───────────────────────────────────
    "DEMAT":       (KIND.ASSET, STRATEGY.HOLDINGS),
    "MUTUAL_FUND": (KIND.ASSET, STRATEGY.HOLDINGS),
    "ETF":         (KIND.ASSET, STRATEGY.HOLDINGS),
    "SGB":         (KIND.ASSET, STRATEGY.HOLDINGS),
    "ULIP":        (KIND.ASSET, STRATEGY.HOLDINGS),
    "GOLD":        (KIND.ASSET, STRATEGY.HOLDINGS),

    # ── Short-Term Credit (Liabilities) ──────────────────────────────────────
    "CREDIT_CARD": (KIND.LIABILITY, STRATEGY.REVOLVING_CREDIT),
    "BNPL":        (KIND.LIABILITY, STRATEGY.REVOLVING_CREDIT),
    "OVERDRAFT":   (KIND.LIABILITY, STRATEGY.REVOLVING_CREDIT),

    # ── Long-Term Loans (Liabilities) ────────────────────────────────────────
    "HOME_LOAN":      (KIND.LIABILITY, STRATEGY.LOAN_OUTSTANDING),
    "VEHICLE_LOAN":   (KIND.LIABILITY, STRATEGY.LOAN_OUTSTANDING),
    "EDUCATION_LOAN": (KIND.LIABILITY, STRATEGY.LOAN_OUTSTANDING),
    "PERSONAL_LOAN":  (KIND.LIABILITY, STRATEGY.LOAN_OUTSTANDING),
    "BUSINESS_LOAN":  (KIND.LIABILITY, STRATEGY.LOAN_OUTSTANDING),
    "LAP":            (KIND.LIABILITY, STRATEGY.LOAN_OUTSTANDING),
    "GOLD_LOAN":      (KIND.LIABILITY, STRATEGY.LOAN_OUTSTANDING),

    # ── Physical & Illiquid Assets ───────────────────────────────────────────
    "REAL_ESTATE":    (KIND.ASSET, STRATEGY.PHYSICAL_VALUATION),
    "VEHICLE":        (KIND.ASSET, STRATEGY.PHYSICAL_VALUATION),
    "LIFE_INSURANCE": (KIND.ASSET, STRATEGY.INSURANCE_SURRENDER),
    "HEALTH_INSURANCE": (KIND.ASSET, STRATEGY.INSURANCE_SURRENDER),

    # ── Legacy codes — retained for backward compatibility ───────────────────
    # CREDIT_CARD is unchanged (same code in old and new list above)
    "CASH":         (KIND.ASSET, STRATEGY.BALANCE),
    "BANK":         (KIND.ASSET, STRATEGY.BALANCE),
    "INVESTMENT":   (KIND.ASSET, STRATEGY.HOLDINGS),   # preserve INVESTMENT→HOLDINGS
    "FIXED_DEPOSIT": (KIND.ASSET, STRATEGY.DEPOSIT),
    "OTHER":        (KIND.ASSET, STRATEGY.BALANCE),
}

# Default for unknown / future codes — never raise
_DEFAULT_KIND = KIND.ASSET
_DEFAULT_STRATEGY = STRATEGY.BALANCE


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def classify(code: str) -> tuple[KIND, STRATEGY]:
    """
    Return (KIND, STRATEGY) for the given account_type code.

    Unknown or future codes return (KIND.ASSET, STRATEGY.BALANCE) — never raise.
    """
    return ACCOUNT_TYPE_META.get(code, (_DEFAULT_KIND, _DEFAULT_STRATEGY))


def is_liability(code: str) -> bool:
    """Return True if the account type is a liability (contributes negatively to net worth)."""
    kind, _ = classify(code)
    return kind == KIND.LIABILITY


def strategy_for(code: str) -> STRATEGY:
    """Return the valuation STRATEGY for the given account_type code."""
    _, strategy = classify(code)
    return strategy


def physical_asset_codes() -> frozenset[str]:
    """Account types that stand for a thing owned (a house, a vehicle), valued by hand: no money moves through them."""
    return frozenset(code for code, (kind, strategy) in ACCOUNT_TYPE_META.items() if strategy == STRATEGY.PHYSICAL_VALUATION)


def market_linked_codes() -> frozenset[str]:
    """
    Return the set of account_type codes that use the HOLDINGS strategy
    (market-linked investments including legacy INVESTMENT code).

    Use this in utils.py savings-rate logic instead of hardcoded lists.
    """
    return frozenset(
        code for code, (kind, strategy) in ACCOUNT_TYPE_META.items()
        if strategy == STRATEGY.HOLDINGS
    )


def deposit_codes() -> frozenset[str]:
    """
    Return the set of account_type codes that use the DEPOSIT strategy
    (fixed-income / government schemes including legacy FIXED_DEPOSIT code).

    Use this in utils.py savings-rate logic instead of hardcoded lists.
    """
    return frozenset(
        code for code, (kind, strategy) in ACCOUNT_TYPE_META.items()
        if strategy == STRATEGY.DEPOSIT
    )


def holdings_codes() -> frozenset[str]:
    """account_type codes valued from their holdings (mutual funds, demat, ETF, SGB, ULIP, gold).
    Holdings only count in net worth on these accounts, so they are the only ones that accept them."""
    return frozenset(
        code for code, (kind, strategy) in ACCOUNT_TYPE_META.items()
        if strategy == STRATEGY.HOLDINGS
    )


def investment_codes() -> frozenset[str]:
    """
    Return all account_type codes classified as market-linked investments or fixed deposits/schemes.
    Used for filtering transfers to investment/wealth-growth accounts.
    """
    return market_linked_codes().union(deposit_codes())


def liability_codes() -> frozenset[str]:
    """Return all account_type codes classified as liabilities."""
    return frozenset(
        code for code, (kind, _) in ACCOUNT_TYPE_META.items()
        if kind == KIND.LIABILITY
    )


# Older accounts made before the Cash & Bank types existed: still a cash or bank account to the person who made them
LEGACY_CASH_CODES = frozenset({'CASH', 'BANK'})


def available_cash_codes() -> frozenset[str]:
    """The account types whose money can be spent: the Cash & Bank group (cash, savings, salary, current accounts and wallets),
    and the older "Cash" and "Bank Account" types. Deposits, investments, cards and loans never count as available cash."""
    return LEGACY_CASH_CODES | frozenset(code for group, choices in ACCOUNT_TYPES if group == 'Cash & Bank' for code, _label in choices)


def asset_codes() -> frozenset[str]:
    """Return all account_type codes classified as assets."""
    return frozenset(
        code for code, (kind, _) in ACCOUNT_TYPE_META.items()
        if kind == KIND.ASSET
    )


# ---------------------------------------------------------------------------
# The grouped ACCOUNT_TYPES list used in Account.ACCOUNT_TYPES
# Defined here so it can be imported by models.py and kept in sync with the
# ACCOUNT_TYPE_META mapping above.
# ---------------------------------------------------------------------------
ACCOUNT_TYPES = [
    ('Cash & Bank', (
        ('CASH_WALLET', 'Cash Wallet'),
        ('SAVINGS_ACCOUNT', 'Savings Account'),
        ('SALARY_ACCOUNT', 'Salary Account'),
        ('CURRENT_ACCOUNT', 'Current Account'),
        ('DIGITAL_WALLET', 'Digital Wallet (Paytm, Amazon Pay, etc.)'),
    )),
    ('Fixed-Income', (
        ('FD', 'Fixed Deposit (FD)'),
        ('RD', 'Recurring Deposit (RD)'),
        ('PPF', 'Public Provident Fund (PPF)'),
        ('EPF', "Employees' Provident Fund (EPF)"),
        ('VPF', 'Voluntary Provident Fund (VPF)'),
        ('NPS', 'National Pension System (NPS)'),
        ('SSY', 'Sukanya Samriddhi Yojana (SSY)'),
        ('POST_OFFICE', 'Post Office Savings (SCSS, NSC, KVP)'),
        ('APY', 'Atal Pension Yojana (APY)'),
    )),
    ('Investments', (
        ('DEMAT', 'Demat Account (Direct Equity)'),
        ('MUTUAL_FUND', 'Mutual Funds'),
        ('ETF', 'Exchange Traded Funds (ETF)'),
        ('SGB', 'Sovereign Gold Bonds (SGB)'),
        ('ULIP', 'Unit Linked Insurance Plan (ULIP)'),
        ('GOLD', 'Digital / Physical Gold'),
    )),
    ('Short-Term Credit', (
        ('CREDIT_CARD', 'Credit Card'),
        ('BNPL', 'Buy Now Pay Later (BNPL)'),
        ('OVERDRAFT', 'Overdraft (OD) / Cash Credit (CC)'),
    )),
    ('Long-Term Loans', (
        ('HOME_LOAN', 'Home Loan'),
        ('VEHICLE_LOAN', 'Vehicle Loan'),
        ('EDUCATION_LOAN', 'Education Loan'),
        ('PERSONAL_LOAN', 'Personal Loan'),
        ('BUSINESS_LOAN', 'Business Loan'),
        ('LAP', 'Loan Against Property (LAP)'),
        ('GOLD_LOAN', 'Gold Loan'),
    )),
    ('Physical Assets', (
        ('REAL_ESTATE', 'Real Estate'),
        ('VEHICLE', 'Vehicle'),
    )),
    ('Insurance', (
        ('LIFE_INSURANCE', 'Life Insurance'),
        ('HEALTH_INSURANCE', 'Health / Medical Insurance'),
    )),
    # Legacy codes retained for backward compatibility — keep VALID, do not delete.
    ('Legacy', (
        ('CASH', 'Cash (legacy)'),
        ('BANK', 'Bank Account (legacy)'),
        ('CREDIT_CARD', 'Credit Card (legacy)'),
        ('INVESTMENT', 'Investment (legacy)'),
        ('FIXED_DEPOSIT', 'Fixed Deposit (legacy)'),
        ('OTHER', 'Other (legacy)'),
    )),
]


# ---------------------------------------------------------------------------
# FIELD_GROUPS_BY_STRATEGY (SPEC §8, point 1)
# Single source of truth for form field visibility per strategy and account type.
# ---------------------------------------------------------------------------
FIELD_GROUPS_BY_STRATEGY: dict[STRATEGY, list[str]] = {
    STRATEGY.BALANCE: [],
    STRATEGY.DEPOSIT: [
        'deposit_principal',
        'deposit_rate',
        'deposit_start_date',
        'deposit_compounding',
        'deposit_maturity_date',
        'deposit_closed_date',
        'show_accrued_balance',
    ],
    STRATEGY.HOLDINGS: [],
    STRATEGY.REVOLVING_CREDIT: ['credit_limit', 'credit_card_billing_day', 'credit_card_due_day'],
    STRATEGY.LOAN_OUTSTANDING: ['linked_loan'],
    STRATEGY.PHYSICAL_VALUATION: [
        'linked_physical_asset',
        'create_new_asset',
        'asset_name',
        'acquisition_cost',
        'acquisition_date',
    ],
    STRATEGY.INSURANCE_SURRENDER: [
        'linked_physical_asset',
        'create_new_asset',
        'asset_name',
        'policy_number',
        'premium_amount',
        'premium_frequency',
        'policy_start_date',
        'sum_assured',
        'premium_payment_account',
        'create_historical_premiums',
        'policy_type',
    ],
}

ACCOUNT_TYPE_EXTRA_FIELDS: dict[str, list[str]] = {
    'RD': ['rd_installment_amount', 'rd_installment_day'],
    'FD': ['deposit_payout'],
    'FIXED_DEPOSIT': ['deposit_payout'],
}


def get_fields_for_account_type(code: str) -> list[str]:
    """
    Return the list of strategy-specific field names relevant for the given account_type code.
    """
    strategy = strategy_for(code)
    base_fields = list(FIELD_GROUPS_BY_STRATEGY.get(strategy, []))
    extra_fields = ACCOUNT_TYPE_EXTRA_FIELDS.get(code, [])
    return base_fields + extra_fields


# ---------------------------------------------------------------------------
# Category Selector Resolver for LedgerReadService filtering
# ---------------------------------------------------------------------------
_GROUP_CODES: dict[str, frozenset[str]] = {
    group_name: frozenset(code for code, _ in choices)
    for group_name, choices in ACCOUNT_TYPES
}


def resolve_category_selector(names: list[str]) -> set[str]:
    """
    Resolve a list of category group names or bare account_type codes into
    a flat set of account_type codes.

    Each entry in `names` may be:
      - A category-group name from ACCOUNT_TYPES (e.g. 'Investments', 'Cash & Bank')
        → expands to all codes in that group
      - A bare account_type code (e.g. 'CREDIT_CARD', 'MUTUAL_FUND')
        → used as-is

    Raises ValueError for any unrecognized name/code.
    """
    result: set[str] = set()
    for name in names:
        if name in _GROUP_CODES:
            result.update(_GROUP_CODES[name])
        elif name in ACCOUNT_TYPE_META:
            result.add(name)
        else:
            raise ValueError(
                f"resolve_category_selector: {name!r} is neither a known category-group "
                f"name nor an account_type code. "
                f"Known groups: {sorted(_GROUP_CODES)}. "
                f"Known codes: {sorted(ACCOUNT_TYPE_META)}."
            )
    return result


# ---------------------------------------------------------------------------
# The "What kind of account is it?" step of the Add account form.
# ---------------------------------------------------------------------------
# A new person picks one of six plain categories first, then the exact type inside it, instead of scanning all
# of the types at once. Every current (non-legacy) type belongs to exactly one category; a test keeps it so.
TYPE_CATEGORIES = [
    {'key': 'bank', 'icon': 'bank', 'groups': ('Cash & Bank',),
     'title': _('Bank or cash'),
     'hint': _('Savings, salary and current accounts, wallets, cash')},
    {'key': 'card', 'icon': 'credit-card-2-front', 'groups': ('Short-Term Credit',),
     'title': _('Credit card or pay later'),
     'hint': _('Credit cards, BNPL and overdrafts')},
    {'key': 'invest', 'icon': 'graph-up-arrow', 'groups': ('Investments',),
     'title': _('Investments'),
     'hint': _('Mutual funds, shares, ETFs, gold and bonds')},
    {'key': 'deposit', 'icon': 'piggy-bank', 'groups': ('Fixed-Income',),
     'common': ('FD', 'RD', 'PPF', 'EPF', 'NPS'),
     'title': _('Deposits & savings schemes'),
     'hint': _('FD, RD, PPF, EPF, NPS and post office')},
    {'key': 'loan', 'icon': 'cash-stack', 'groups': ('Long-Term Loans',),
     'common': ('HOME_LOAN', 'VEHICLE_LOAN', 'PERSONAL_LOAN', 'EDUCATION_LOAN'),
     'title': _('Loan'),
     'hint': _('Home, car, personal, education and other loans')},
    {'key': 'assets', 'icon': 'house-door', 'groups': ('Physical Assets', 'Insurance'),
     'title': _('Property, vehicle or insurance'),
     'hint': _('Things you own, and insurance policies')},
]


def type_categories() -> list[dict]:
    """The categories for the chooser, each with its account_type codes in the order the form lists them.
    Titles and hints are translated now, so the result can go straight into JSON.

    `common` is the short list shown first when a kind has many types; the rest sit behind "More types". It is
    empty for a kind small enough to show whole. Search always looks at every type."""
    codes_by_group = {group: [code for code, _label in items] for group, items in ACCOUNT_TYPES}
    return [
        {'key': c['key'], 'icon': c['icon'], 'title': str(c['title']), 'hint': str(c['hint']),
         'codes': [code for group in c['groups'] for code in codes_by_group.get(group, [])],
         'common': list(c.get('common', ()))}
        for c in TYPE_CATEGORIES
    ]


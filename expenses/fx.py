from __future__ import annotations

"""
expenses/fx.py
==============
Thin FX conversion service.

This module provides a clean interface for currency conversion that:
  1. Uses FXRate DB rows as the source of record (auditable, historical)
  2. Falls back to the live get_exchange_rate() API fetch when no DB row exists
  3. Supports as_of date for historical net-worth snapshots
  4. Single-currency (same currency) → returns Decimal('1.0') with no DB/API call
  5. Records every fetched rate to FXRate via upsert (get_exchange_rate already does this)

Usage:
    from expenses.fx import FXService

    # Convert amount to user's base currency (live rate)
    converted = FXService.to_base(amount=Decimal('100'), from_ccy='$', user=user)

    # Historical rate (for snapshot at a past date)
    converted = FXService.to_base(amount, '$', user, as_of=date(2024, 1, 1))

    # Build FX map for all currencies at once (used in net-worth computation)
    fx_map = FXService.build_rate_map(currencies={'$', '€'}, base_ccy='₹')
    rate = fx_map.get('$', Decimal('1.0'))
"""

import logging
from datetime import date as date_type
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from .models import FXRate
from .utils import get_exchange_rate

logger = logging.getLogger(__name__)

# Symbol → ISO 4217 code mapping (mirrors utils.get_exchange_rate)
SYMBOL_TO_CODE: dict[str, str] = {
    '₹': 'INR',
    '$': 'USD',
    '€': 'EUR',
    '£': 'GBP',
    '¥': 'JPY',
    'A$': 'AUD',
    'C$': 'CAD',
    'CHF': 'CHF',
    '元': 'CNY',
    '₩': 'KRW',
}


def _to_code(ccy: str) -> str:
    return SYMBOL_TO_CODE.get(ccy, ccy)


class FXService:
    """Currency conversion service backed by FXRate model with live-fetch fallback."""

    @classmethod
    def rate(
        cls,
        from_ccy: str,
        to_ccy: str,
        as_of: date_type | None = None,
    ) -> Decimal:
        """
        Return the exchange rate from_ccy → to_ccy.

        Args:
            from_ccy: Source currency (symbol or ISO code).
            to_ccy:   Target currency (symbol or ISO code).
            as_of:    If provided, find the latest FXRate row with as_of_date ≤ this date.
                      If None (default), use the most recently stored rate or a live fetch.

        Returns:
            Decimal rate. Returns 1.0 for same-currency pairs with no DB/API call.
        """
        from_code = _to_code(from_ccy)
        to_code = _to_code(to_ccy)

        if from_code == to_code:
            return Decimal('1.0')

        # Try to find a stored rate in FXRate
        stored = cls._get_stored_rate(from_code, to_code, as_of)
        if stored is not None:
            return stored

        # Fallback: live API fetch (also records the rate to FXRate via upsert)
        try:
            return get_exchange_rate(from_ccy, to_ccy)
        except Exception as exc:
            logger.warning(
                "FXService.rate: live fetch failed for %s→%s (as_of=%s): %s",
                from_code, to_code, as_of, exc,
            )
            raise

    @classmethod
    def _get_stored_rate(
        cls,
        from_code: str,
        to_code: str,
        as_of: date_type | None,
    ) -> Decimal | None:
        """Look up a stored FXRate row. Returns None if not found."""
        qs = FXRate.objects.filter(from_currency=from_code, to_currency=to_code)

        if as_of is not None:
            # Historical: latest row with as_of_date ≤ target date
            qs = qs.filter(as_of_date__lte=as_of)
        else:
            # Current: ignore rows older than 24 hours
            cutoff = timezone.now() - timedelta(hours=24)
            qs = qs.filter(created_at__gte=cutoff)

        # Most recent row
        row = qs.order_by('-as_of_date', '-created_at').first()
        if row is not None:
            return row.rate
        return None

    @classmethod
    def to_base(
        cls,
        amount: Decimal,
        from_ccy: str,
        user,
        as_of: date_type | None = None,
    ) -> Decimal:
        """
        Convert amount from from_ccy into the user's base currency.

        Args:
            amount:   Amount in from_ccy.
            from_ccy: Source currency.
            user:     Django User instance; base_ccy = user.profile.currency.
            as_of:    Optional historical date for snapshot reproduction.

        Returns:
            Decimal amount in base currency, quantized to 2dp.
        """
        try:
            base_ccy = user.profile.currency
        except Exception:
            base_ccy = '₹'

        if _to_code(from_ccy) == _to_code(base_ccy):
            return amount.quantize(Decimal('0.01'))

        fx = cls.rate(from_ccy, base_ccy, as_of=as_of)
        return (amount * fx).quantize(Decimal('0.01'))

    @classmethod
    def build_rate_map(
        cls,
        currencies: set[str],
        base_ccy: str,
        as_of: date_type | None = None,
        rows: dict | None = None,
    ) -> dict[str, Decimal]:
        """
        Build a {currency → rate_to_base} map for all currencies in one or few queries.

        This is the performance-critical path for net-worth computation:
        resolve all FX rates BEFORE the per-account loop, then use dict lookups
        inside the loop (zero DB calls per account/holding/asset).

        Args:
            currencies: Set of currency codes/symbols present in accounts/holdings/assets.
            base_ccy:   The user's base currency.
            as_of:      Optional historical date.
            rows:       Optional dict the stored rates are kept in between calls for several past days (of one person).

        Returns:
            Dict mapping each currency to its rate_to_base Decimal.
            Same-currency entries are always 1.0.
            Missing currencies (no stored rate) are fetched live.
        """
        base_code = _to_code(base_ccy)
        result: dict[str, Decimal] = {}
        missing: set[str] = set()

        # Map ISO codes to all input symbols that resolve to them.
        # This handles cases where callers mix symbol and ISO variants (e.g., '$' and 'USD'):
        # both variants need to be populated in the result map so convert_using_map()
        # never silently falls back to 1.0 for either form.
        code_to_symbols: dict[str, list[str]] = {}
        source_codes: set[str] = set()
        for ccy in currencies:
            code = _to_code(ccy)
            if code == base_code:
                result[ccy] = Decimal('1.0')
            else:
                source_codes.add(code)
                code_to_symbols.setdefault(code, []).append(ccy)

        if not source_codes:
            return result

        # One query: fetch the latest stored rate for each needed currency pair
        qs = FXRate.objects.filter(
            from_currency__in=source_codes,
            to_currency=base_code,
        )
        if as_of is not None:
            qs = qs.filter(as_of_date__lte=as_of)
        else:
            # Current valuation: only today's rates count. An older one is refreshed below (and still
            # used as the fallback if the live services are down).
            qs = qs.filter(as_of_date__gte=timezone.localdate())

        # For each from_currency, we want the most recent row.
        # Use DISTINCT ON if available (PostgreSQL), or Python-side dedup.
        # We fetch all rows ordered by (from_currency, -as_of_date) and keep first per currency.
        seen: set[str] = set()
        if rows is not None and as_of is not None:
            key = frozenset(source_codes)
            if key not in rows:
                rows[key] = list(FXRate.objects.filter(from_currency__in=source_codes, to_currency=base_code)
                                 .order_by('from_currency', '-as_of_date', '-created_at'))
            found = [row for row in rows[key] if row.as_of_date <= as_of]
        else:
            found = qs.order_by('from_currency', '-as_of_date', '-created_at')
        for row in found:
            if row.from_currency not in seen:
                seen.add(row.from_currency)
                # Store the rate under every input symbol that maps to this ISO code
                for symbol in code_to_symbols.get(row.from_currency, [row.from_currency]):
                    result[symbol] = row.rate

        # Identify which currencies still have no rate (check by original input symbol)
        for code, symbols in code_to_symbols.items():
            if not any(s in result for s in symbols):
                missing.update(symbols)

        # Live-fetch for missing currencies (records to FXRate automatically).
        # Fetch once per ISO code and populate all corresponding input symbols.
        fetched_codes: set[str] = set()
        for ccy in missing:
            code = _to_code(ccy)
            if code in fetched_codes:
                # Rate already fetched for this ISO code; reuse it
                already_stored = next(
                    (result[s] for s in code_to_symbols.get(code, []) if s in result),
                    None,
                )
                if already_stored is not None:
                    result[ccy] = already_stored
                continue
            try:
                rate = get_exchange_rate(ccy, base_ccy)
                fetched_codes.add(code)
                # Populate all input symbols for this code
                for symbol in code_to_symbols.get(code, [ccy]):
                    result[symbol] = rate
            except Exception as exc:
                logger.warning(
                    "FXService.build_rate_map: live fetch failed for %s→%s: %s",
                    ccy, base_ccy, exc,
                )
                # Fall back to the most recent stored FXRate for that currency if one exists (regardless of age)
                fallback_row = (
                    FXRate.objects.filter(from_currency=code, to_currency=base_code)
                    .order_by('-as_of_date', '-created_at')
                    .first()
                )
                if fallback_row is not None:
                    logger.error(
                        "FXService.build_rate_map: live fetch failed for %s→%s, falling back to stale stored rate (%s from %s)",
                        code, base_code, fallback_row.rate, fallback_row.as_of_date,
                    )
                    fetched_codes.add(code)
                    for symbol in code_to_symbols.get(code, [ccy]):
                        result[symbol] = fallback_row.rate
                else:
                    logger.error(
                        "FXService.build_rate_map: live fetch failed and no stored FXRate exists for %s→%s",
                        code, base_code,
                    )

        return result

    @classmethod
    def convert_using_map(
        cls,
        amount: Decimal,
        from_ccy: str,
        fx_map: dict[str, Decimal],
    ) -> Decimal:
        """
        Convert amount to base currency using a pre-built rate map.
        Zero additional DB queries — pure arithmetic.
        Raises ValueError if rate for from_ccy is missing in fx_map.
        """
        if from_ccy not in fx_map:
            logger.error("convert_using_map: missing rate for currency '%s' in fx_map", from_ccy)
            raise ValueError(f"Exchange rate for {from_ccy} is missing from FX rate map")
        rate = fx_map[from_ccy]
        return (amount * rate).quantize(Decimal('0.01'))

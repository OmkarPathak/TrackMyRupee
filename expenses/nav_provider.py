from __future__ import annotations

import json
import logging
import time
import urllib.request
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import F
from django.utils import timezone

from .models import AMFIScheme, FundNAVCache, Holding, Valuation

logger = logging.getLogger(__name__)


def is_scheme_code(value) -> bool:
    """AMFI scheme codes are plain numbers. A code goes straight into a request path to the NAV service, so anything
    else (slashes, dots, a query string) is never sent; holdings refuse such a code when they are created, and this
    is the second lock on the one place the URL is built."""
    code = str(value or '').strip()
    return code.isascii() and code.isdigit() and len(code) <= 12


class BaseNAVProvider:
    """Abstract base class for NAV providers (SPEC §3a)."""
    name = 'BASE'

    def fetch_latest(self, scheme_code: str) -> tuple[Decimal, date, str | None, str | None] | None:
        """
        Fetches latest NAV for scheme_code.
        Returns tuple (latest_nav, nav_as_of_date, scheme_name, isin) or None if failed.
        """
        raise NotImplementedError


class MFAPIProvider(BaseNAVProvider):
    """Primary provider: MFapi.in (SPEC §3a)."""
    name = 'MFAPI'

    def fetch_latest(self, scheme_code: str) -> tuple[Decimal, date, str | None, str | None] | None:
        scheme_code = str(scheme_code).strip()
        if not is_scheme_code(scheme_code):
            logger.warning("Refusing to look up a NAV for a scheme code that is not a number")
            return None
        url = f"https://api.mfapi.in/mf/{scheme_code}/latest"
        
        try:
            import requests
            resp = requests.get(url, headers={'User-Agent': 'TrackMyRupee-NAVFetcher/1.0'}, timeout=8)
            if resp.status_code != 200:
                logger.warning("MFapi.in returned HTTP status %s for scheme %s", resp.status_code, scheme_code)
                return None
            payload = resp.json()
        except Exception:
            # Fallback to urllib with unverified SSL context if requests is unavailable or fails
            try:
                import ssl
                ctx = ssl._create_unverified_context()
                req = urllib.request.Request(url, headers={'User-Agent': 'TrackMyRupee-NAVFetcher/1.0'})
                with urllib.request.urlopen(req, timeout=8, context=ctx) as r:
                    if r.status != 200:
                        return None
                    payload = json.loads(r.read().decode('utf-8'))
            except Exception as e:
                logger.warning("MFapi.in fetch failed for scheme %s: %s", scheme_code, e)
                return None

        try:
            meta = payload.get('meta', {})
            scheme_name = meta.get('scheme_name')
            
            data_list = payload.get('data', [])
            if not data_list:
                logger.warning("MFapi.in returned no data for scheme %s", scheme_code)
                return None
            
            latest_entry = data_list[0]
            nav_str = latest_entry.get('nav')
            date_str = latest_entry.get('date')  # Format: DD-MM-YYYY
            
            if not nav_str or not date_str:
                return None
            
            nav = Decimal(str(nav_str))
            nav_date = datetime.strptime(date_str, '%d-%m-%Y').date()
            return (nav, nav_date, scheme_name, None)
        except Exception as e:
            logger.warning("MFapi.in parsing failed for scheme %s: %s", scheme_code, e)
            return None


def fetch_scheme_history(scheme_code: str) -> list[tuple[date, Decimal]] | None:
    """Every published NAV of a scheme from MFapi.in, newest first: [(date, nav)]. None if it cannot be had."""
    if not is_scheme_code(scheme_code):
        return None
    url = f"https://api.mfapi.in/mf/{str(scheme_code).strip()}"
    try:
        import requests
        resp = requests.get(url, headers={'User-Agent': 'TrackMyRupee-NAVFetcher/1.0'}, timeout=10)
        if resp.status_code != 200:
            return None
        payload = resp.json()
    except Exception as exc:
        logger.warning("MFapi.in history fetch failed for scheme %s: %s", scheme_code, exc)
        return None
    rows = []
    for item in payload.get('data') or []:
        try:
            rows.append((datetime.strptime(item['date'], '%d-%m-%Y').date(), Decimal(str(item['nav']))))
        except (KeyError, ValueError, InvalidOperation):
            continue
    return rows or None


def nav_on_or_after(scheme_code: str, target: date, *, fetch: bool = True) -> tuple[date, Decimal] | None:
    """The first NAV published on or after ``target`` as (nav_date, nav); None while it is not published yet
    (or cannot be found). History is fetched from MFapi.in when ours does not reach back to ``target``, or
    when the date is newer than anything we hold and we have not looked in the last hour."""
    from .models import FundNAVHistory

    scheme_code = str(scheme_code).strip()
    cache, _ = FundNAVCache.objects.get_or_create(scheme_code=scheme_code)
    now = timezone.now()

    def lookup():
        row = (FundNAVHistory.objects.filter(scheme_code=scheme_code, nav_date__gte=target)
               .order_by('nav_date').first())
        # a row a week or more past the target means days are missing from our history, not that nothing was published
        if row and (row.nav_date - target).days <= 7 and cache.history_from and cache.history_from <= target:
            return row.nav_date, row.nav
        return None

    found = lookup()
    if found or not fetch:
        return found
    recently_looked = cache.history_synced_at and (now - cache.history_synced_at).total_seconds() < 3600
    if recently_looked and cache.history_from and cache.history_from <= target:
        return None
    history = fetch_scheme_history(scheme_code)
    if not history:
        return None
    keep_from = min(target, timezone.localdate()) - timedelta(days=31)
    FundNAVHistory.objects.bulk_create(
        [FundNAVHistory(scheme_code=scheme_code, nav_date=d, nav=n) for d, n in history if d >= keep_from],
        ignore_conflicts=True,
    )
    cache.history_from = min(keep_from, cache.history_from) if cache.history_from else keep_from
    cache.history_synced_at = now
    cache.save(update_fields=['history_from', 'history_synced_at'])
    return lookup()


def nav_before(scheme_code: str, target: date, *, fetch: bool = True, skip=None) -> tuple[date, Decimal] | None:
    """The last NAV published strictly before ``target`` as (nav_date, nav); None when it cannot be found.

    ``skip(day)`` says a day is known not to be a business day (a weekend or a fixed holiday): a NAV dated on one is
    not the one meant. A holiday that is not known has no NAV, so the last one before it is found without any list.

    Our history is trusted only if it was fetched on the day (a NAV published since would otherwise be missing, and
    the one before it would be taken for the last) and reaches back to the NAV found; a row more than ten days before
    the target means days are missing, not that nothing was published. History is fetched from MFapi.in when it is
    not good enough, at most once an hour."""
    from .models import FundNAVHistory

    scheme_code = str(scheme_code).strip()
    cache, _ = FundNAVCache.objects.get_or_create(scheme_code=scheme_code)
    now = timezone.now()
    day_start = timezone.make_aware(datetime.combine(min(target, timezone.localdate()), datetime.min.time()))

    def lookup(require_fresh):
        if require_fresh and not (cache.history_synced_at and cache.history_synced_at >= day_start):
            return None
        for row in FundNAVHistory.objects.filter(scheme_code=scheme_code, nav_date__lt=target).order_by('-nav_date')[:15]:
            if skip and skip(row.nav_date):
                continue
            if (target - row.nav_date).days <= 10 and cache.history_from and cache.history_from <= row.nav_date:
                return row.nav_date, row.nav
            return None
        return None

    found = lookup(require_fresh=fetch)
    if found or not fetch:
        return found
    if cache.history_synced_at and (now - cache.history_synced_at).total_seconds() < 3600:
        return lookup(require_fresh=False)          # looked a moment ago: the answer will not have changed
    history = fetch_scheme_history(scheme_code)
    if not history:
        return None
    keep_from = min(target, timezone.localdate()) - timedelta(days=31)
    FundNAVHistory.objects.bulk_create(
        [FundNAVHistory(scheme_code=scheme_code, nav_date=d, nav=n) for d, n in history if d >= keep_from],
        ignore_conflicts=True,
    )
    cache.history_from = min(keep_from, cache.history_from) if cache.history_from else keep_from
    cache.history_synced_at = now
    cache.save(update_fields=['history_from', 'history_synced_at'])
    return lookup(require_fresh=False)


class AMFIProvider(BaseNAVProvider):
    """Fallback provider: AMFI raw text feed NAVAll.txt (SPEC §3a)."""
    name = 'AMFI'
    AMFI_URL = "https://portal.amfiindia.com/spages/NAVAll.txt"

    def fetch_latest(self, scheme_code: str) -> tuple[Decimal, date, str | None, str | None] | None:
        scheme_code = str(scheme_code).strip()
        lines = []
        try:
            import requests
            resp = requests.get(self.AMFI_URL, headers={'User-Agent': 'TrackMyRupee-NAVFetcher/1.0'}, timeout=12)
            if resp.status_code == 200:
                lines = resp.text.splitlines()
        except Exception:
            try:
                import ssl
                ctx = ssl._create_unverified_context()
                req = urllib.request.Request(self.AMFI_URL, headers={'User-Agent': 'TrackMyRupee-NAVFetcher/1.0'})
                with urllib.request.urlopen(req, timeout=12, context=ctx) as r:
                    if r.status == 200:
                        lines = r.read().decode('utf-8', errors='ignore').splitlines()
            except Exception as e:
                logger.warning("AMFI fetch failed for scheme %s: %s", scheme_code, e)
                return None

        if not lines:
            return None

        for line in lines:
            line = line.strip()
            if not line or ';' not in line:
                continue
            parts = line.split(';')
            # Format: Scheme Code; ISIN Div Payout/ Growth; ISIN Div Reinvestment; Scheme Name; [Plan; Option;] Net Asset Value; Date
            if len(parts) >= 6 and parts[0].strip() == scheme_code:
                if len(parts) >= 8:
                    base_name = parts[3].strip()
                    plan = parts[4].strip()
                    opt = parts[5].strip()
                    nav_str = parts[6].strip()
                    date_str = parts[7].strip()
                    extra = [p for p in (plan, opt) if p and p != '-']
                    scheme_name = f"{base_name} - {' - '.join(extra)}" if extra else base_name
                else:
                    scheme_name = parts[3].strip()
                    nav_str = parts[4].strip()
                    date_str = parts[5].strip()  # Format: 10-Aug-2026
                isin = parts[1].strip() or parts[2].strip() or None
                if isin == '-':
                    isin = None
                
                try:
                    nav = Decimal(nav_str)
                    nav_date = datetime.strptime(date_str, '%d-%b-%Y').date()
                    return (nav, nav_date, scheme_name, isin)
                except (InvalidOperation, ValueError) as ve:
                    logger.warning("AMFI parsing error for scheme %s: %s", scheme_code, ve)
                    return None
        return None


class NAVFetchService:
    """
    Robust fetch service orchestrating two-provider fallback, exponential backoff retries,
    circuit-breaker throttling, cross-user deduplication, and idempotent Valuation upsert (SPEC §3a).
    """

    def __init__(self, primary_provider: BaseNAVProvider = None, fallback_provider: BaseNAVProvider = None):
        self.primary = primary_provider or MFAPIProvider()
        self.fallback = fallback_provider or AMFIProvider()

    def fetch_scheme(self, scheme_code: str, force: bool = False) -> tuple[FundNAVCache | None, bool]:
        """
        Fetches NAV for scheme_code and updates FundNAVCache + Valuation entries for active holdings.
        Returns (FundNAVCache, success_bool).
        """
        scheme_code = str(scheme_code).strip()
        if not scheme_code:
            return (None, False)

        cache, _ = FundNAVCache.objects.get_or_create(scheme_code=scheme_code)
        now = timezone.now()

        # Circuit-breaker check (SPEC §3a point 3)
        # If failure count >= 3 and last attempt was within 3 days, skip unless force=True
        if not force and cache.consecutive_failure_count >= 3 and cache.last_fetch_attempt_at:
            days_since_last_attempt = (now - cache.last_fetch_attempt_at).days
            if days_since_last_attempt < 3:
                logger.info("Circuit breaker active for scheme %s (failures=%s, days_ago=%s). Skipping.",
                            scheme_code, cache.consecutive_failure_count, days_since_last_attempt)
                return (cache, False)

        result = None
        provider_used = None

        # 1. Try primary provider with up to 3 retries (SPEC §3a point 2)
        for attempt in range(3):
            result = self.primary.fetch_latest(scheme_code)
            if result:
                provider_used = self.primary.name
                break
            if attempt < 2:
                time.sleep(0.2 * (2 ** attempt))

        # 2. Try fallback provider if primary failed (SPEC §3a provider fallback)
        if not result:
            logger.info("Primary NAV provider failed for %s. Trying fallback provider.", scheme_code)
            for attempt in range(3):
                result = self.fallback.fetch_latest(scheme_code)
                if result:
                    provider_used = self.fallback.name
                    break
                if attempt < 2:
                    time.sleep(0.2 * (2 ** attempt))

        # 3. Handle success or failure
        if result:
            nav, nav_date, scheme_name, isin = result
            cache.latest_nav = nav
            cache.nav_as_of_date = nav_date
            if scheme_name:
                cache.scheme_name = scheme_name
            if isin:
                cache.isin = isin
            cache.last_fetch_attempt_at = now
            cache.last_fetch_error = None
            cache.consecutive_failure_count = 0
            cache.save()

            from .models import FundNAVHistory
            FundNAVHistory.objects.update_or_create(scheme_code=scheme_code, nav_date=nav_date, defaults={'nav': nav})

            # Upsert Valuation rows for all active Holdings of this scheme_code (SPEC §3a point 4)
            active_holdings = Holding.objects.filter(scheme_code=scheme_code, is_active=True)
            for h in active_holdings:
                units = h.units if h.units is not None else Decimal('0')
                val_amount = (units * nav).quantize(Decimal('0.01'))
                
                # Idempotent upsert keyed on (holding, as_of_date, source)
                Valuation.objects.update_or_create(
                    holding=h,
                    as_of_date=nav_date,
                    source='AUTOMATED_NAV',
                    defaults={
                        'value': val_amount,
                        'unit_nav': nav,
                    }
                )
            try:
                from .holdings_service import resolve_pending
                resolve_pending(scheme_code=scheme_code)
            except Exception:
                logger.exception("Resolving pending purchases failed for scheme %s", scheme_code)
            return (cache, True)
        else:
            # Persistent failure recording
            cache.last_fetch_attempt_at = now
            cache.last_fetch_error = f"Fetch failed on both providers at {now.isoformat()}"
            cache.consecutive_failure_count = F('consecutive_failure_count') + 1
            cache.save()
            cache.refresh_from_db()
            return (cache, False)

    def sync_active_holdings_navs(self, force: bool = False) -> dict:
        """
        Bounded-scope NAV sync (SPEC §3a point 1 & COST_AND_TOKEN_DISCIPLINE §A point 1).
        Only scheme_codes referenced by AT LEAST ONE ACTIVE HOLDING are queried.
        Deduplicated across all users — each distinct scheme_code is fetched ONCE.
        """
        distinct_schemes = list(
            Holding.objects.filter(is_active=True, scheme_code__isnull=False)
            .exclude(scheme_code='')
            .values_list('scheme_code', flat=True)
            .distinct()
        )
        
        results = {'total_schemes': len(distinct_schemes), 'successful': 0, 'failed': 0, 'skipped': 0}
        
        for scheme_code in distinct_schemes:
            cache, success = self.fetch_scheme(scheme_code, force=force)
            if success:
                results['successful'] += 1
            elif cache and cache.consecutive_failure_count >= 3 and not force:
                results['skipped'] += 1
            else:
                results['failed'] += 1
            # Rate-limit conscious delay between calls
            time.sleep(0.1)

        return results

    def sync_amfi_scheme_list(self) -> int:
        """
        Populates/updates AMFIScheme search mirror from AMFI NAVAll.txt feed.
        """
        lines = []
        try:
            import requests
            resp = requests.get(AMFIProvider.AMFI_URL, headers={'User-Agent': 'TrackMyRupee-SchemeSync/1.0'}, timeout=20)
            if resp.status_code == 200:
                lines = resp.text.splitlines()
        except Exception:
            pass

        if not lines:
            try:
                import ssl
                ctx = ssl._create_unverified_context()
                req = urllib.request.Request(
                    AMFIProvider.AMFI_URL,
                    headers={'User-Agent': 'TrackMyRupee-SchemeSync/1.0'}
                )
                with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
                    lines = resp.read().decode('utf-8', errors='ignore').splitlines()
            except Exception as e:
                logger.error("Failed to sync AMFI scheme list: %s", e)
                return 0

        count = 0
        try:
            schemes_to_upsert = []
            for line in lines:
                line = line.strip()
                if not line or ';' not in line:
                    continue
                parts = line.split(';')
                if len(parts) >= 6:
                    code = parts[0].strip()
                    if not code or not code.isdigit():
                        continue
                    base_name = parts[3].strip()
                    if len(parts) >= 8:
                        plan = parts[4].strip()
                        opt = parts[5].strip()
                        extra = [p for p in (plan, opt) if p and p != '-']
                        name = f"{base_name} - {' - '.join(extra)}" if extra else base_name
                    else:
                        name = base_name

                    isin = parts[1].strip() or parts[2].strip() or None
                    if isin == '-':
                        isin = None

                    schemes_to_upsert.append(AMFIScheme(
                        scheme_code=code,
                        scheme_name=name[:255],
                        isin=isin[:50] if isin else None
                    ))
            
            if schemes_to_upsert:
                chunk_size = 2000
                for i in range(0, len(schemes_to_upsert), chunk_size):
                    chunk = schemes_to_upsert[i:i + chunk_size]
                    AMFIScheme.objects.bulk_create(
                        chunk,
                        update_conflicts=True,
                        unique_fields=['scheme_code'],
                        update_fields=['scheme_name', 'isin']
                    )
                count = len(schemes_to_upsert)
        except Exception as e:
            logger.error("Failed to sync AMFI scheme list: %s", e)
        return count


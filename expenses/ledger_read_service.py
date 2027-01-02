from __future__ import annotations

"""
expenses/ledger_read_service.py
================================
Read-side ledger service.

Key design principles (§0a):
  A. Ledger balances are the source of truth — every code path here uses ledger-derived
     balances. account.balance is used ONLY as a fallback for accounts that still lack an
     opening entry (legacy accounts backfilled before the opening-entry gap was closed).

  B. Multi-currency: the per-account loop uses a pre-built FX rate map (one query for
     all currencies needed) and does pure dict lookups inside the loop — zero additional
     DB calls inside the loop regardless of account/holding/asset/currency count.

Net-worth query budget (when NET_WORTH_EXTENDED_MODELS_ENABLED=True):
  Q1: active accounts for user
  Q2: posted journal lines for all active account IDs
  Q3: opening entry account IDs (metadata GIN index)
  Q4: latest Valuation per active holding (DISTINCT ON holding_id)
  Q5: latest AssetValuation per linked PhysicalAsset (DISTINCT ON asset_id)
  Q6: loan outstanding (LoanScheduleInstallment latest paid or repayment aggregate)
  Q7: FX rate map for all distinct currencies (single query, Python-side dedup)
  + SavingsGoal aggregate (1 query)
  Total: ≤ 8 queries (≤ 7 for get_net_worth proper, +1 for goals)

When NET_WORTH_EXTENDED_MODELS_ENABLED=False:
  Q1-Q3 + goals query only → byte-identical output to pre-change code for single-currency.
"""

import logging
import random
from datetime import date as date_type
from decimal import Decimal

from django.conf import settings
from django.db.models import Case, Count, DecimalField, F, Q, Sum, When
from django.utils import timezone

from .account_types import KIND, STRATEGY, classify, strategy_for, resolve_category_selector
from .capital_kinds import LOAN_PAYDOWN_SUBTYPES
from .fx import FXService
from .ledger_rollout import is_user_in_read_cohort
from .models import (
    CAPITAL_INFLOW_SUBTYPES,
    capital_account_sign,
    AssetValuation,
    CapitalEvent,
    Expense,
    GoalContribution,
    Holding,
    HoldingTransaction,
    Income,
    JournalEntry,
    JournalLine,
    LedgerAccount,
    Loan,
    LoanScheduleInstallment,
    LoanDisbursement,
    LoanRepayment,
    LoanTopUp,
    PhysicalAsset,
    SavingsGoal,
    Transfer,
    Valuation,
    annotate_loan_principal_totals,
)
from .utils import get_exchange_rate

logger = logging.getLogger(__name__)


def _compute_deposit_value(account, ledger_balance: Decimal, as_of=None, movements=None) -> Decimal:
    """
    Compute accrued DEPOSIT value for an account.
    Delegates to expenses.account_valuation.get_current_deposit(account)
    for unified FD and RD accrual math (including maturity/closed date caps).
    """
    from .account_valuation import get_current_deposit
    return get_current_deposit(account, ledger_balance=ledger_balance, today=as_of, movements=movements)


class LedgerReadService:

    @staticmethod
    def is_enabled(user=None):
        if user is None:
            return getattr(settings, "LEDGER_READ_ENABLED", False)
        return is_user_in_read_cohort(user)

    @staticmethod
    def _compare_logging_enabled():
        return getattr(settings, "LEDGER_READ_COMPARE_ENABLED", False)

    @staticmethod
    def _compare_sample_rate():
        try:
            return float(getattr(settings, "LEDGER_READ_COMPARE_SAMPLE_RATE", 1.0))
        except (TypeError, ValueError):
            return 1.0

    @classmethod
    def _log_comparison(cls, *, account, selected_balance, ledger_delta, used_fallback, has_opening_entry):
        if not cls._compare_logging_enabled():
            return
        if random.random() > max(0.0, min(1.0, cls._compare_sample_rate())):
            return

        logger.info(
            "ledger_read_compare",
            extra={
                "user_id": account.user_id,
                "account_id": account.id,
                "account_currency": account.currency,
                "model_balance": str(account.balance),
                "ledger_delta": str(ledger_delta),
                "selected_balance": str(selected_balance),
                "used_fallback": used_fallback,
                "has_opening_entry": has_opening_entry,
            },
        )

    @classmethod
    def _line_amount_in_account_currency(cls, line, account):
        if line.currency == account.currency:
            return line.amount
        # Fallback for legacy lines stored in a different currency than the account.
        # New postings store account-side lines in account.currency directly.
        rate = FXService.rate(line.currency, account.currency)
        return (line.amount * rate).quantize(Decimal("0.01"))

    @classmethod
    def recorded_effect_on_account(cls, source_type, source_id, account):
        """What a transaction did to ``account`` according to the ledger, in the account's currency
        (positive: money in, negative: money out), net of any earlier reversal. ``None`` when the ledger
        has nothing for it (an older record, or a posting that is still queued).

        Undoing a transaction from this, instead of converting its amount again at today's rate, keeps the
        balance exact when the exchange rate has moved since the transaction was entered."""
        lines = list(JournalLine.objects.filter(
            journal_entry__source_type=source_type,
            journal_entry__source_id=source_id,
            journal_entry__status="POSTED",
            account_ref_id=account.pk,
        ).only("direction", "amount", "currency"))
        if not lines:
            return None
        effect = Decimal("0.00")
        for line in lines:
            amount = cls._line_amount_in_account_currency(line, account)
            effect += amount if line.direction == "DEBIT" else -amount
        return effect.quantize(Decimal("0.01"))

    @classmethod
    def _get_opening_account_ids(cls, user):
        opening_account_ids = set(
            JournalEntry.objects.filter(
                user=user,
                source_type="ADJUSTMENT",
                status="POSTED",
                metadata__has_key="opening_account_id",
            ).values_list("metadata__opening_account_id", flat=True)
        )
        return {int(value) for value in opening_account_ids if value is not None}

    @classmethod
    def get_account_balances(cls, accounts):
        accounts = list(accounts)
        if not accounts:
            return {}

        user = accounts[0].user
        if not cls.is_enabled(user):
            return {account.id: account.balance for account in accounts}

        account_ids = [account.id for account in accounts]
        account_map = {account.id: account for account in accounts}

        # SPEC §4: Check if cached_balance is available on LedgerAccount (O(1) read)
        ledger_codes = [f"USR:{user.id}:ASSET:ACCOUNT:{aid}" for aid in account_ids]
        ledger_accounts = LedgerAccount.objects.filter(code__in=ledger_codes).only('id', 'code', 'cached_balance')
        ledger_map = {la.code: la for la in ledger_accounts}

        balances = {}
        missing_account_ids = []

        for account_id in account_ids:
            code = f"USR:{user.id}:ASSET:ACCOUNT:{account_id}"
            la = ledger_map.get(code)
            if la is not None and la.cached_balance is not None:
                balances[account_id] = la.cached_balance
            else:
                missing_account_ids.append(account_id)

        if not missing_account_ids:
            return balances

        # Fall back to full-sum calculation for accounts where cached_balance is null
        lines = JournalLine.objects.filter(
            account_ref_id__in=missing_account_ids,
            journal_entry__status="POSTED",
        ).only("account_ref_id", "direction", "amount", "currency")

        lines_by_account = {account_id: [] for account_id in missing_account_ids}
        for line in lines:
            lines_by_account[line.account_ref_id].append(line)

        opening_account_ids = cls._get_opening_account_ids(user)

        for account_id in missing_account_ids:
            account = account_map[account_id]
            debit = Decimal("0.00")
            credit = Decimal("0.00")
            for line in lines_by_account[account_id]:
                converted = cls._line_amount_in_account_currency(line, account)
                if line.direction == "DEBIT":
                    debit += converted
                else:
                    credit += converted

            ledger_delta = (debit - credit).quantize(Decimal("0.01"))
            has_opening_entry = account_id in opening_account_ids
            selected_balance = ledger_delta if has_opening_entry else account.balance

            cls._log_comparison(
                account=account,
                selected_balance=selected_balance,
                ledger_delta=ledger_delta,
                used_fallback=not has_opening_entry,
                has_opening_entry=has_opening_entry,
            )
            balances[account_id] = selected_balance

        return balances

    @classmethod
    def get_account_ledger_delta(cls, account):
        code = f"USR:{account.user_id}:ASSET:ACCOUNT:{account.id}"
        la = LedgerAccount.objects.filter(code=code).only('cached_balance').first()
        if la is not None and la.cached_balance is not None:
            return la.cached_balance

        lines = JournalLine.objects.filter(
            account_ref=account,
            journal_entry__status="POSTED",
        ).only("direction", "amount", "currency")

        debit = Decimal("0.00")
        credit = Decimal("0.00")
        for line in lines:
            converted = cls._line_amount_in_account_currency(line, account)
            if line.direction == "DEBIT":
                debit += converted
            else:
                credit += converted

        return (debit - credit).quantize(Decimal("0.01"))

    @classmethod
    def get_account_balance(cls, account):
        if not cls.is_enabled(account.user):
            return account.balance

        # Until opening balances are explicitly journaled during backfill,
        # fallback to model balance to avoid regressions for existing accounts.
        return cls.get_account_balances([account]).get(account.id, account.balance)

    # ──────────────────────────────────────────────────────────────────────────
    # Net-worth helpers (set-based, used by get_net_worth)
    #
    # ``history`` (see get_net_worth_on_days) is a dict shared by the calls for several past days of one person: the
    # first call loads the rows with their dates, and every day is then worked out from them without a query. Without
    # it each helper asks the database for its one day.
    # ──────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _once(history, key, load):
        if history is None:
            return load()
        if key not in history:
            history[key] = load()
        return history[key]

    @classmethod
    def _fetch_latest_holding_valuations(cls, account_ids: list, as_of=None, history=None) -> dict:
        """
        Fetch latest Valuation per active Holding for all given account IDs.
        ONE query via LEFT JOIN on Valuation.
        Falls back to units * avg_cost for active holdings with zero Valuation rows.

        Returns: {account_id: list of {'value': Decimal, 'currency': str}}
        Note: the caller is responsible for FX conversion.
        """
        if as_of is None:
            rows = list(
                Holding.objects
                .filter(account_id__in=account_ids, is_active=True)
                .order_by('id', '-valuations__as_of_date', '-valuations__created_at')
                .values('id', 'account_id', 'currency', 'units', 'avg_cost', 'scheme_code', 'valuations__value',
                        'valuations__unit_nav')
            )
        else:
            # The latest valuation recorded on or before that day
            rows = [dict(r) for r in cls._once(history, 'holdings', lambda: list(
                Holding.objects.filter(account_id__in=account_ids, is_active=True)
                .order_by('id')
                .values('id', 'account_id', 'currency', 'units', 'avg_cost', 'scheme_code')
            ))]
            valuations = cls._once(history, 'holding_valuations', lambda: list(
                Valuation.objects.filter(holding_id__in=[r['id'] for r in rows],
                                         as_of_date__lte=history['last'] if history else as_of)
                .order_by('holding_id', '-as_of_date', '-created_at').values('holding_id', 'value', 'as_of_date')
            ))
            at_date = {}
            for v in valuations:
                if v['as_of_date'] <= as_of:
                    at_date.setdefault(v['holding_id'], v['value'])
            for r in rows:
                r['valuations__value'] = at_date.get(r['id'])
                r['valuations__unit_nav'] = None   # (a total recorded then says more than a price)
            # What was held that day: bought since is not counted, sold since is
            moves = cls._once(history, 'holding_moves', lambda: list(
                HoldingTransaction.objects.filter(holding_id__in=[r['id'] for r in rows], units__isnull=False)
                .order_by('date', 'id').values('holding_id', 'kind', 'date', 'units', 'amount', 'note')))
            held_then = cls._held_on(moves, as_of)
            for r in rows:
                if r['id'] in held_then:
                    r['units'], r['avg_cost'] = held_then[r['id']]

        scheme_codes = {r['scheme_code'] for r in rows if r['scheme_code']}
        nav_caches = {}
        if scheme_codes and as_of is None:               # (a past day never uses today's price)
            from .models import FundNAVCache
            nav_caches = dict(
                FundNAVCache.objects.filter(scheme_code__in=scheme_codes)
                .values_list('scheme_code', 'latest_nav')
            )

        seen_holdings: set = set()
        account_holding_vals: dict = {}
        for r in rows:
            hid = r['id']
            if hid in seen_holdings:
                continue
            seen_holdings.add(hid)

            acc_id = r['account_id']
            units = r['units'] or Decimal('0.00')
            avg_cost = r['avg_cost'] or Decimal('0.00')
            cost_basis = (units * avg_cost).quantize(Decimal('0.01'))

            val = r['valuations__value']
            if val is not None and r.get('valuations__unit_nav') is not None and units:
                val = (units * r['valuations__unit_nav']).quantize(Decimal('0.01'))
            if val is None:
                scheme_code = r['scheme_code']
                cache_nav = nav_caches.get(scheme_code) if (scheme_code and as_of is None) else None
                if cache_nav is not None:
                    val = (units * cache_nav).quantize(Decimal('0.01'))
                else:
                    val = cost_basis

            if acc_id not in account_holding_vals:
                account_holding_vals[acc_id] = []
            account_holding_vals[acc_id].append({
                'value': val,
                'cost_basis': cost_basis,
                'currency': r['currency'],
            })

        return account_holding_vals

    @staticmethod
    def _held_on(moves, day) -> dict:
        """{holding id: (units, average cost)} at the end of ``day``, from the holdings' purchases and sales in date order (the
        sums of holdings_service.recompute). What was held when tracking began counts for every day, like an opening balance."""
        from .holdings_service import opening_notes

        openings = opening_notes() if moves else set()
        held: dict = {}
        for row in moves:
            units, cost = held.setdefault(row['holding_id'], (Decimal('0'), Decimal('0')))
            if row['date'] > day and row['note'] not in openings:
                continue
            if row['kind'] == HoldingTransaction.SELL:
                sold = min(row['units'], units)
                cost, units = (cost - cost / units * sold if units > 0 else cost), units - sold
            else:
                cost, units = cost + row['amount'], units + row['units']
            held[row['holding_id']] = (units, cost)
        return {pk: (units, cost / units if units > 0 else Decimal('0')) for pk, (units, cost) in held.items()}

    @classmethod
    def _fetch_latest_asset_valuations(cls, asset_ids: list, as_of=None, history=None) -> dict:
        """
        Fetch latest AssetValuation per PhysicalAsset for all given asset IDs.
        ONE query. Returns: {asset_id: Decimal value}.
        """

        def load():
            valuations = AssetValuation.objects.filter(asset_id__in=asset_ids)
            if as_of is not None:
                valuations = valuations.filter(as_of_date__lte=history['last'] if history else as_of)
            return list(valuations.order_by('asset_id', '-as_of_date', '-created_at').values('asset_id', 'value', 'as_of_date'))

        rows = cls._once(history, 'asset_valuations', load)
        if as_of is not None:
            rows = [r for r in rows if r['as_of_date'] <= as_of]

        seen_assets: set = set()
        result: dict = {}
        for row in rows:
            aid = row['asset_id']
            if aid in seen_assets:
                continue
            seen_assets.add(aid)
            result[aid] = row['value']

        return result

    @classmethod
    def _loans_at(cls, loans, as_of, history, key):
        """The loans of a queryset with what was borrowed and repaid by the end of ``as_of``: annotate_loan_principal_totals,
        or with ``history`` the same totals added up from rows loaded once for all the days."""
        if history is None:
            return list(annotate_loan_principal_totals(loans, as_of=as_of))
        found = cls._once(history, (key, 'loans'), lambda: list(loans))
        ids = [loan.id for loan in found]
        until = {'date__lte': history['last']}
        moves = cls._once(history, (key, 'moves'), lambda: {
            'paid_principal': list(LoanRepayment.objects.filter(loan_id__in=ids, **until)
                                   .order_by().values_list('loan_id', 'date', 'principal_portion')),
            'capital_prepaid': list(CapitalEvent.objects.filter(linked_loan_id__in=ids, subtype__in=LOAN_PAYDOWN_SUBTYPES, **until)
                                    .order_by().values_list('linked_loan_id', 'date', 'amount')),
            'topups': list(LoanTopUp.objects.filter(loan_id__in=ids, **until)
                           .order_by().values_list('loan_id', 'date', 'amount', 'extra_months')),
            # (every payout, later ones too: a loan with payouts recorded owed nothing before the first of them)
            'payouts': list(LoanDisbursement.objects.filter(loan_id__in=ids, loan__pre_emi_enabled=True, is_deleted=False,
                                                            topup__isnull=True)
                            .order_by().values_list('loan_id', 'date', 'amount')),
        } if ids else {})
        for loan in found:
            for name in ('paid_principal', 'capital_prepaid'):
                setattr(loan, name, sum((amount or Decimal('0.00') for lid, day, amount in moves[name] if lid == loan.id and day <= as_of),
                                        Decimal('0.00')))
            topups = [row for row in moves['topups'] if row[0] == loan.id and row[1] <= as_of]
            loan.topped_up_principal = sum((row[2] or Decimal('0.00') for row in topups), Decimal('0.00'))
            loan.topped_up_months = sum(row[3] or 0 for row in topups)
            payouts = [row for row in moves['payouts'] if row[0] == loan.id]
            loan.staged_paid_out = (sum((row[2] for row in payouts if row[1] <= as_of), Decimal('0.00')) if payouts else None)
        return found

    @classmethod
    def _fetch_loan_outstanding(cls, loan_ids: list, as_of=None, history=None) -> dict:
        """
        Outstanding principal for each loan, in the loan's own currency. At most three queries.

        The rule is Loan.remaining_principal (initial principal - principal repaid - prepayments
        and down payments - principal already paid before tracking started), the same number the
        Loans page and account_valuation.get_current_loan show. For an EMI loan that has paid
        LoanScheduleInstallment rows (the app does not create them itself), the latest paid
        installment's scheduled balance is used instead, unless a prepayment came after it.

        Returns: {loan_id: Decimal outstanding_principal}
        """
        loans = cls._loans_at(Loan.objects.filter(id__in=loan_ids), as_of, history, 'linked')
        outstanding = {
            loan.id: loan.remaining_principal.quantize(Decimal('0.01')) for loan in loans
        }
        if as_of is not None:
            # A loan that had not started yet owed nothing
            for loan in loans:
                if loan.start_date and loan.start_date > as_of:
                    outstanding[loan.id] = Decimal('0.00')

        emi_loan_ids = [l.id for l in loans if l.repayment_type not in ('BULLET', 'INTEREST_ONLY')]
        if emi_loan_ids:
            latest: dict = {}
            installments = LoanScheduleInstallment.objects.filter(loan_id__in=emi_loan_ids, is_paid=True)
            if as_of is not None:
                installments = installments.filter(due_date__lte=history['last'] if history else as_of)
            for row in cls._once(history, 'installments', lambda: list(
                installments
                .order_by('loan_id', '-due_date', '-installment_no')
                .values('loan_id', 'due_date', 'scheduled_balance')
            )):
                if as_of is None or row['due_date'] <= as_of:
                    latest.setdefault(row['loan_id'], row)
            if latest:
                prepaid_after = set()
                for ev in cls._once(history, 'prepayments', lambda: list(CapitalEvent.objects.filter(
                    linked_loan_id__in=emi_loan_ids, subtype__in=LOAN_PAYDOWN_SUBTYPES
                ).values('linked_loan_id', 'date'))):
                    if ev['linked_loan_id'] not in latest or (as_of is not None and ev['date'] > as_of):
                        continue
                    if ev['date'] > latest[ev['linked_loan_id']]['due_date']:
                        prepaid_after.add(ev['linked_loan_id'])
                for loan_id, row in latest.items():
                    if loan_id not in prepaid_after:
                        outstanding[loan_id] = max(Decimal('0.00'), row['scheduled_balance'])
        return outstanding

    @classmethod
    def _roll_back_balances(cls, accounts, balances, as_of, history=None):
        """Balances as they stood at the end of ``as_of``.

        Journal entries are stamped with the time they were posted, not the date of the transaction, so a
        past balance is the balance now minus what the dated transactions after ``as_of`` did to it (the same
        rule reconciliation uses). Manual adjustments and the opening balance carry no transaction date and
        always count. Amounts in the account's own currency are summed in a grouped query; a foreign-currency
        transaction is taken back out at what the ledger recorded for it, not at today's exchange rate. A
        handful of queries, whatever the number of accounts or transactions."""
        by_id = {a.id: a for a in accounts}
        ids = list(by_id)
        # With a history the rows are loaded once, back to its first day, and keep their dates to be told apart below
        since = history['first'] if history else as_of
        by_day = ('date',) if history else ()

        def after(rows):
            return [r for r in rows if r['date'] > as_of] if history else rows

        net_after = {aid: Decimal("0.00") for aid in ids}

        def convert(amount, currency, account):
            if currency and currency != account.currency:
                return (amount * get_exchange_rate(currency, account.currency)).quantize(Decimal("0.01"))
            return amount

        # (model, ledger source type, account field, the transaction's own currency, the account's currency,
        #  direction of the money for the account, extra filters)
        specs = (
            (Expense, 'EXPENSE', 'account_id', 'currency', 'account__currency', -1, {}),
            (Income, 'INCOME', 'account_id', 'currency', 'account__currency', 1, {}),
            (GoalContribution, 'GOAL_CONTRIBUTION', 'account_id', 'goal__currency', 'account__currency', -1, {}),
            (LoanRepayment, 'LOAN_REPAYMENT', 'from_account_id', 'loan__currency', 'from_account__currency', -1, {}),
            (LoanDisbursement, 'LOAN_DISBURSEMENT', 'account_id', 'loan__currency', 'account__currency', 1, {}),
            (CapitalEvent, 'CAPITAL_EVENT', 'account_id', 'currency', 'account__currency', -1,
             {'include_in_net_worth': True}),
            (Transfer, 'TRANSFER', 'to_account_id', 'from_account__currency', 'to_account__currency', 1, {}),
        )
        for model, source_type, account_field, own_currency, account_currency, sign, extra in specs:
            later = model.objects.filter(
                **{f'{account_field}__in': ids, 'date__gt': since, 'is_deleted': False}, **extra
            )
            same_currency = {own_currency: F(account_currency)}
            # One query: the total of the entries in the account's own currency, and how many are in another one
            # (most people have none, so the second query below is usually not needed at all).
            foreign_seen = 0
            # (a gift received is the one big purchase that adds to the account, so its amount counts the other way)
            amount = (Case(When(subtype__in=CAPITAL_INFLOW_SUBTYPES, then=-F('amount')), default=F('amount'),
                           output_field=DecimalField(max_digits=15, decimal_places=2))
                      if model is CapitalEvent else F('amount'))
            for row in after(cls._once(history, ('later', source_type), lambda: list(
                    later.values(account_field, *by_day)
                    .annotate(total=Sum(amount, filter=Q(**same_currency)),
                              foreign=Count('pk', filter=~Q(**same_currency))).order_by()))):
                net_after[row[account_field]] += sign * (row['total'] or Decimal("0.00"))
                foreign_seen += row['foreign']
            if not foreign_seen:
                continue

            extra_fields = ('subtype',) if model is CapitalEvent else ()
            foreign = cls._once(history, ('foreign', source_type), lambda: list(
                later.exclude(**same_currency).values('id', account_field, 'amount', own_currency, *by_day, *extra_fields)))
            if not foreign:
                continue
            recorded = cls._once(history, ('recorded', source_type), lambda: cls._recorded_effects(
                source_type, [r['id'] for r in foreign], ids, by_id))
            for r in after(foreign):
                account = by_id[r[account_field]]
                effect = recorded.get((r['id'], account.id))
                if effect is None:   # nothing recorded for it: convert at today's rate
                    own_sign = capital_account_sign(r['subtype']) if model is CapitalEvent else sign
                    effect = own_sign * convert(r['amount'], r[own_currency], account)
                net_after[account.id] += effect

        # Money leaving an account by transfer is always in that account's own currency
        out_rows = cls._once(history, 'transfers_out', lambda: list(
            Transfer.objects.filter(from_account_id__in=ids, date__gt=since, is_deleted=False)
            .values('from_account_id', *by_day).annotate(total=Sum('amount')).order_by()
        ))
        for row in after(out_rows):
            net_after[row['from_account_id']] -= row['total'] or Decimal("0.00")

        # What a closed account was corrected by on closing is not one of its entries, and was not so before that day
        corrected = {a.id: a.closing_correction for a in accounts if a.closing_correction and a.closed_on and a.closed_on > as_of}
        return {aid: balances[aid] - net_after[aid] - corrected.get(aid, Decimal("0.00")) for aid in ids}

    @classmethod
    def _recorded_effects(cls, source_type, source_ids, account_ids, by_id):
        """{(transaction id, account id): signed amount in the account's currency} from the posted ledger."""
        effects: dict = {}
        rows = JournalLine.objects.filter(
            journal_entry__source_type=source_type,
            journal_entry__source_id__in=source_ids,
            journal_entry__status="POSTED",
            account_ref_id__in=account_ids,
        ).values('journal_entry__source_id', 'account_ref_id', 'direction', 'amount', 'currency')
        for row in rows:
            account = by_id[row['account_ref_id']]
            amount = row['amount']
            if row['currency'] and row['currency'] != account.currency:
                amount = (amount * get_exchange_rate(row['currency'], account.currency)).quantize(Decimal("0.01"))
            key = (row['journal_entry__source_id'], account.id)
            effects[key] = effects.get(key, Decimal("0.00")) + (amount if row['direction'] == 'DEBIT' else -amount)
        return effects

    @classmethod
    def _goal_reserves_base(cls, user, base_currency, as_of=None, history=None):
        """What the user's goals hold, in their currency (as of a past day when given)."""
        total = Decimal("0.00")
        if as_of is None:
            for goal in SavingsGoal.objects.filter(user=user):
                amount = goal.current_amount or Decimal("0.00")
                if goal.currency != base_currency:
                    amount = (amount * get_exchange_rate(goal.currency, base_currency)).quantize(Decimal("0.01"))
                total += amount
            return total
        rows = cls._once(history, 'goals', lambda: list(
            GoalContribution.objects.filter(goal__user=user, date__lte=history['last'] if history else as_of, is_deleted=False)
            .values('goal__currency', 'date').annotate(total=Sum('amount')).order_by()
        ))
        by_currency: dict = {}
        for row in rows:
            if row['date'] <= as_of:
                by_currency[row['goal__currency']] = by_currency.get(row['goal__currency'], Decimal("0.00")) + (row['total'] or Decimal("0.00"))
        for currency, amount in by_currency.items():
            if currency != base_currency:
                amount = (amount * get_exchange_rate(currency, base_currency)).quantize(Decimal("0.01"))
            total += amount
        return total

    @classmethod
    def _loans_outstanding_base(cls, user, base_currency, exclude_ids=(), as_of=None, history=None):
        """Outstanding principal of loans (in the user's currency) that no loan account stands for."""
        loans = Loan.objects.filter(user=user)
        if history is None:
            loans = loans.exclude(id__in=list(exclude_ids))
        if as_of is None:
            loans = loans.filter(is_active=True)
        else:
            loans = loans.filter(start_date__lte=history['last'] if history else as_of)
        total = Decimal("0.00")
        for loan in cls._loans_at(loans, as_of, history, 'unlinked'):
            # (with a history the loans are loaded once for all the days, and which ones an account stands for changes as accounts close)
            if loan.id in exclude_ids or (as_of is not None and loan.start_date > as_of):
                continue
            remaining = loan.remaining_principal.quantize(Decimal("0.01"))
            if remaining <= Decimal("0.00"):
                continue
            if loan.currency != base_currency:
                remaining = (remaining * get_exchange_rate(loan.currency, base_currency)).quantize(Decimal("0.01"))
            total += remaining
        return total

    @classmethod
    def _ledger_balances(cls, user, accounts) -> dict:
        """{account id: its balance now, in its own currency} from the posted ledger."""
        account_ids = [a.id for a in accounts]

        # Q2: all posted journal lines for all active accounts
        all_lines = JournalLine.objects.filter(
            account_ref_id__in=account_ids,
            journal_entry__status="POSTED",
        ).only("account_ref_id", "direction", "amount", "currency")

        lines_by_account: dict = {aid: [] for aid in account_ids}
        for line in all_lines:
            lines_by_account[line.account_ref_id].append(line)

        # Q3: opening entry account IDs for this user
        opening_account_ids = cls._get_opening_account_ids(user)

        # Compute ledger-derived balances for all accounts (no DB access)
        ledger_balances: dict = {}
        for account in accounts:
            lines = lines_by_account[account.id]
            debit = Decimal("0.00")
            credit = Decimal("0.00")
            for line in lines:
                converted = cls._line_amount_in_account_currency(line, account)
                if line.direction == "DEBIT":
                    debit += converted
                else:
                    credit += converted
            ledger_delta = (debit - credit).quantize(Decimal("0.01"))
            has_opening_entry = account.id in opening_account_ids
            balance = ledger_delta if has_opening_entry else account.balance

            cls._log_comparison(
                account=account,
                selected_balance=balance,
                ledger_delta=ledger_delta,
                used_fallback=not has_opening_entry,
                has_opening_entry=has_opening_entry,
            )
            ledger_balances[account.id] = balance
        return ledger_balances

    # ──────────────────────────────────────────────────────────────────────────
    # Main net-worth computation (set-based, ≤ 8 total queries)
    # ──────────────────────────────────────────────────────────────────────────

    @classmethod
    def get_net_worth(
        cls,
        user,
        as_of: date_type | None = None,
        include_categories: list[str] | None = None,
        exclude_categories: list[str] | None = None,
        detail: dict | None = None,
        only_account_ids: list[int] | None = None,
        history: dict | None = None,
    ):
        """
        Compute net worth for a user with optional category filtering.

        Args:
            user: Django User instance.
            as_of: Optional past date: the net worth at the end of that day. Balances are rolled back by the
                   transactions dated after it, deposits accrue only to it, holdings and assets use the latest
                   valuation on or before it, loans count only the repayments up to it, and FX rates are those
                   of that day. Today or later means the current net worth.
            include_categories: Optional list of category group names (e.g. 'Investments')
                                or account_type codes (e.g. 'MUTUAL_FUND').
                                If specified, only accounts in these categories are included.
            exclude_categories: Optional list of category group names or account_type codes
                                to exclude. Ignored if include_categories is specified.

            detail: Optional dict that is filled with 'assets' and 'liabilities' (both positive,
                    base currency) so that assets - liabilities == the returned net worth. Passed in with a 'ledger' key,
                    that is filled too: each account's own balance, before interest or market value.
            only_account_ids: Optional list of account ids: value only these accounts (the user's own, active ones;
                    any other id is ignored). Like a category filter it adds no goal reserves and no loans that
                    no account stands for, so the result is exactly the sum of those accounts. Family sharing
                    uses this to value just what a member has shared, with the same valuation rules as the
                    member's own net worth.
            history: only for get_net_worth_on_days, which values several past days from rows loaded once.

        Returns:
            (total_net_worth: Decimal, account_base_balances: dict)

        Query budget (NET_WORTH_EXTENDED_MODELS_ENABLED=True): ≤ 8
        Query budget (flag=False): ≤ 4 (backward identical to current)
        """
        _include_codes: set[str] | None = None
        _exclude_codes: set[str] | None = None
        if include_categories is not None:
            _include_codes = resolve_category_selector(include_categories)
        elif exclude_categories is not None:
            _exclude_codes = resolve_category_selector(exclude_categories)

        # Q1: accounts
        from .account_valuation import DepositMovements
        extended = getattr(settings, "NET_WORTH_EXTENDED_MODELS_ENABLED", False)

        today = timezone.localdate()
        historical = as_of is not None and as_of < today
        if not historical:
            as_of_cut = None
        else:
            as_of_cut = as_of

        # A past day also has the accounts that were closed after it
        open_then = Q(is_active=True)
        if as_of_cut is not None:
            open_then |= Q(closed_on__gt=history['first'] if history else as_of_cut)
        account_qs = user.accounts.filter(open_then).select_related('linked_loan', 'linked_physical_asset')
        if only_account_ids is not None:
            account_qs = account_qs.filter(id__in=list(only_account_ids))
        # (with a history: every account open on any of the days, loaded once, and the ones open on this day)
        loaded = cls._once(history, 'accounts', lambda: list(account_qs))
        accounts = [a for a in loaded if a.is_active or (as_of_cut is not None and a.closed_on and a.closed_on > as_of_cut)]

        if not accounts and only_account_ids is not None:
            # An empty selection is worth nothing: no goals or loans are added to it
            if detail is not None:
                detail['assets'] = detail['liabilities'] = Decimal("0.00")
            return Decimal("0.00"), {}
        if not accounts:
            return cls._net_worth_no_accounts(user, as_of=as_of_cut, extended=extended, detail=detail, history=history)

        base_currency = user.profile.currency
        account_ids = [a.id for a in accounts]
        account_map = {a.id: a for a in loaded}

        ledger_balances = cls._once(history, 'ledger_balances', lambda: cls._ledger_balances(user, loaded))
        if as_of_cut is not None:
            ledger_balances = cls._roll_back_balances(loaded, ledger_balances, as_of_cut, history=history)

        # ── Extended valuation data (fetched only when flag is on) ──────────
        holding_vals_by_account: dict = {}   # {account_id: list of {value, currency}}
        asset_val_map: dict = {}             # {asset_id: Decimal value}
        loan_outstanding_map: dict = {}      # {loan_id: Decimal outstanding}
        premiums_map: dict = {}              # {asset_id: {currency: Decimal}}

        if extended:
            # Q4: latest holding valuations (all accounts, one query)
            holdings_account_ids = [
                a.id for a in loaded
                if strategy_for(a.account_type) == STRATEGY.HOLDINGS
            ]
            if holdings_account_ids:
                holding_vals_by_account = cls._fetch_latest_holding_valuations(
                    holdings_account_ids, as_of=as_of_cut, history=history
                )

            # Q5: latest asset valuations (one query)
            asset_account_ids = [
                a.id for a in loaded
                if strategy_for(a.account_type) in (
                    STRATEGY.PHYSICAL_VALUATION, STRATEGY.INSURANCE_SURRENDER
                )
                and a.linked_physical_asset_id is not None
            ]
            physical_asset_ids = [
                account_map[aid].linked_physical_asset_id
                for aid in asset_account_ids
            ]
            if physical_asset_ids:
                asset_val_map = cls._fetch_latest_asset_valuations(physical_asset_ids, as_of=as_of_cut, history=history)

            # Q5b: premiums paid per savings policy (one query for all policies)
            from .account_valuation import is_protection_policy, premiums_by_day, premiums_paid_by_asset, premiums_until
            premium_asset_ids = [
                a.linked_physical_asset_id for a in loaded
                if strategy_for(a.account_type) == STRATEGY.INSURANCE_SURRENDER
                and a.linked_physical_asset_id is not None and not is_protection_policy(a)
            ]
            if premium_asset_ids:
                if history:
                    paid = cls._once(history, 'premiums', lambda: premiums_by_day(premium_asset_ids, history['last']))
                    premiums_map = premiums_until(paid, as_of_cut)
                else:
                    premiums_map = premiums_paid_by_asset(premium_asset_ids, as_of=as_of_cut)

            # Q6: loan outstanding (one query per strategy)
            loan_account_ids = [
                a.id for a in loaded
                if strategy_for(a.account_type) == STRATEGY.LOAN_OUTSTANDING
                and a.linked_loan_id is not None
            ]
            loan_ids = [account_map[aid].linked_loan_id for aid in loan_account_ids]
            if loan_ids:
                loan_outstanding_map = cls._fetch_loan_outstanding(loan_ids, as_of=as_of_cut, history=history)

        # Q7: FX rate map (one query, covers all currencies)
        all_currencies: set = {a.currency for a in loaded}
        if extended:
            # Include holding currencies
            for vals_list in holding_vals_by_account.values():
                for v in vals_list:
                    all_currencies.add(v['currency'])
            # Include linked loan currencies (already select_related — no extra queries)
            for aid in loan_account_ids:
                acct = account_map[aid]
                if acct.linked_loan is not None:
                    all_currencies.add(acct.linked_loan.currency)
            # Include linked physical asset currencies (already select_related — no extra queries)
            for aid in asset_account_ids:
                acct = account_map[aid]
                if acct.linked_physical_asset is not None:
                    all_currencies.add(acct.linked_physical_asset.currency)

        fx_map = FXService.build_rate_map(
            currencies=all_currencies,
            base_ccy=base_currency,
            as_of=as_of,
            **({'rows': cls._once(history, 'fx_rows', lambda: {})} if history else {}),
        )

        # ── Per-account valuation loop (zero DB queries inside) ─────────────
        total_assets = Decimal("0.00")
        total_liabilities = Decimal("0.00")
        account_base_balances: dict = {}

        # What moved in and out of the deposits, for all of them in a few queries rather than a few for each
        deposit_movements = cls._once(history, 'deposit_movements', lambda: DepositMovements.load(
            [a for a in loaded if classify(a.account_type)[1] == STRATEGY.DEPOSIT]))

        for account in accounts:
            kind, strategy = classify(account.account_type)
            ledger_bal = ledger_balances[account.id]

            if not extended:
                # Flag off: byte-identical to pre-change output
                # Legacy special case: INVESTMENT with holdings (preserves existing behavior)
                if account.account_type == 'INVESTMENT':
                    holdings = Holding.objects.filter(account=account, is_active=True)
                    if holdings.exists():
                        holdings_val = Decimal("0.00")
                        for holding in holdings:
                            latest_val = holding.valuations.order_by(
                                '-as_of_date', '-created_at'
                            ).first()
                            if latest_val:
                                val = latest_val.value_for(holding.units)
                                if holding.currency != base_currency:
                                    rate = get_exchange_rate(holding.currency, base_currency)
                                    val = (val * rate).quantize(Decimal("0.01"))
                                holdings_val += val
                        account_value = holdings_val
                    else:
                        account_value = FXService.convert_using_map(
                            ledger_bal, account.currency, fx_map
                        )
                else:
                    account_value = ledger_bal
                    if account.currency != base_currency:
                        account_value = FXService.convert_using_map(
                            account_value, account.currency, fx_map
                        )

                if _include_codes is not None and account.account_type not in _include_codes:
                    continue
                if _exclude_codes is not None and account.account_type in _exclude_codes:
                    continue

                account_base_balances[account.pk] = account_value
                total_assets += account_value  # pre-change: everything added to net_worth
                continue

            # ── Full extended valuation (flag on) ──────────────────────────
            is_accrued = getattr(account, 'show_accrued_balance', True)

            if strategy == STRATEGY.HOLDINGS:
                h_list = holding_vals_by_account.get(account.id, [])
                if is_accrued:
                    holdings_total = Decimal("0.00")
                    cost_basis_total = Decimal("0.00")
                    for hv in h_list:
                        val = hv['value']
                        c_val = hv['cost_basis']
                        if hv['currency'] != account.currency:
                            val = FXService.convert_using_map(val, hv['currency'], fx_map)
                            c_val = FXService.convert_using_map(c_val, hv['currency'], fx_map)
                        holdings_total += val
                        cost_basis_total += c_val
                    uninvested_cash = max(Decimal("0.00"), ledger_bal - cost_basis_total)
                    native_val = holdings_total + uninvested_cash
                else:
                    cost_basis_total = Decimal("0.00")
                    for hv in h_list:
                        c_val = hv['cost_basis']
                        if hv['currency'] != account.currency:
                            c_val = FXService.convert_using_map(c_val, hv['currency'], fx_map)
                        cost_basis_total += c_val
                    native_val = cost_basis_total
                account_value = FXService.convert_using_map(
                    native_val, account.currency, fx_map
                )

            elif strategy == STRATEGY.DEPOSIT:
                # Accrual if deposit fields set and show_accrued_balance is True, else baseline deposit
                if is_accrued:
                    native_val = _compute_deposit_value(account, ledger_bal, as_of_cut, movements=deposit_movements)
                else:
                    from .account_valuation import get_baseline_deposit
                    native_val = get_baseline_deposit(account, ledger_balance=ledger_bal, today=as_of_cut, movements=deposit_movements)
                account_value = FXService.convert_using_map(
                    native_val, account.currency, fx_map
                )

            elif strategy == STRATEGY.LOAN_OUTSTANDING:
                if account.linked_loan_id and account.linked_loan_id in loan_outstanding_map:
                    outstanding = loan_outstanding_map[account.linked_loan_id]
                    # Use the linked loan's currency; fall back to account currency if unavailable
                    loan_ccy = (
                        account.linked_loan.currency
                        if account.linked_loan is not None
                        else account.currency
                    )
                    account_value = FXService.convert_using_map(
                        outstanding, loan_ccy, fx_map
                    )
                else:
                    # No linked loan → use ledger balance (already negative for liabilities)
                    account_value = FXService.convert_using_map(
                        abs(ledger_bal), account.currency, fx_map
                    )

            elif strategy == STRATEGY.PHYSICAL_VALUATION:
                if is_accrued:
                    asset_id = account.linked_physical_asset_id
                    if asset_id and asset_id in asset_val_map:
                        asset_native_val = asset_val_map[asset_id]
                        # Use the linked physical asset's currency; fall back to account currency if unavailable
                        asset_ccy = (
                            account.linked_physical_asset.currency
                            if account.linked_physical_asset is not None
                            else account.currency
                        )
                        account_value = FXService.convert_using_map(
                            asset_native_val, asset_ccy, fx_map
                        )
                    else:
                        # Fallback: acquisition_cost from linked asset if available, else ledger balance
                        if (
                            account.linked_physical_asset_id is not None
                            and account.linked_physical_asset is not None
                            and account.linked_physical_asset.acquisition_cost is not None
                        ):
                            asset_ccy = account.linked_physical_asset.currency
                            account_value = FXService.convert_using_map(
                                account.linked_physical_asset.acquisition_cost,
                                asset_ccy, fx_map,
                            )
                        else:
                            account_value = FXService.convert_using_map(
                                ledger_bal, account.currency, fx_map
                            )
                else:
                    from .account_valuation import get_baseline_physical_valuation
                    native_val = get_baseline_physical_valuation(account, ledger_balance=ledger_bal) or Decimal("0.00")
                    account_value = FXService.convert_using_map(native_val, account.currency, fx_map)

            elif strategy == STRATEGY.INSURANCE_SURRENDER:
                from .account_valuation import get_premiums_paid, is_protection_policy
                if is_protection_policy(account):
                    # Term / health cover pays nothing back: premiums are a cost, not an asset
                    account_value = Decimal("0.00")
                elif is_accrued:
                    asset_id = account.linked_physical_asset_id
                    asset_native_val = asset_val_map.get(asset_id) if asset_id else None
                    if asset_native_val:
                        asset_ccy = (
                            account.linked_physical_asset.currency
                            if account.linked_physical_asset is not None
                            else account.currency
                        )
                        account_value = FXService.convert_using_map(
                            asset_native_val, asset_ccy, fx_map
                        )
                    else:
                        # No surrender value recorded (users cannot enter one; the form seeds 0.00):
                        # the premiums paid so far, matching the account detail page.
                        account_value = FXService.convert_using_map(
                            get_premiums_paid(account, ledger_bal, by_asset=premiums_map), account.currency, fx_map
                        )
                else:
                    from .account_valuation import get_baseline_insurance_surrender
                    native_val = get_baseline_insurance_surrender(
                        account, ledger_balance=ledger_bal, by_asset=premiums_map
                    ) or Decimal("0.00")
                    account_value = FXService.convert_using_map(native_val, account.currency, fx_map)

            elif strategy == STRATEGY.REVOLVING_CREDIT:
                # Ledger balance already negative when owed; use as-is
                account_value = FXService.convert_using_map(
                    ledger_bal, account.currency, fx_map
                )

            else:  # BALANCE (and unknown future codes)
                account_value = FXService.convert_using_map(
                    ledger_bal, account.currency, fx_map
                )

            if _include_codes is not None and account.account_type not in _include_codes:
                continue
            if _exclude_codes is not None and account.account_type in _exclude_codes:
                continue

            account_base_balances[account.pk] = account_value

            if kind == KIND.ASSET:
                total_assets += account_value
            else:
                if strategy == STRATEGY.REVOLVING_CREDIT:
                    # Cards carry a negative balance when owed; a positive one is credit in your
                    # favour (overpaid / refund pending) and must not be counted as debt.
                    if account_value > 0:
                        total_assets += account_value
                    else:
                        total_liabilities += -account_value
                else:
                    # Loans: the value is the outstanding principal, positive when owed.
                    total_liabilities += abs(account_value)

        if detail is not None and 'ledger' in detail:
            detail['ledger'] = dict(ledger_balances)

        # If category (or account) filtering was requested, return the filtered subset net worth directly
        if _include_codes is not None or _exclude_codes is not None or only_account_ids is not None:
            if not extended:
                return total_assets.quantize(Decimal("0.01")), account_base_balances
            else:
                total_net_worth = (total_assets - total_liabilities).quantize(Decimal("0.01"))
                if detail is not None:
                    detail['assets'] = total_assets.quantize(Decimal("0.01"))
                    detail['liabilities'] = total_liabilities.quantize(Decimal("0.01"))
                return total_net_worth, account_base_balances

        # ── Goals (internal earmarking) ─────────────────────────────────────
        # Goal reserves are already included in account balances (goal contributions debit
        # the account and credit the goal reserve ledger account). We preserve the existing
        # behavior of also summing goal current_amount to not reduce net worth for goal movement.
        goal_reserves_base = cls._goal_reserves_base(user, base_currency, as_of_cut, history=history)

        if not extended:
            # Pre-change path: subtract loan principal and add physical assets separately
            outstanding_loan_base = cls._loans_outstanding_base(user, base_currency, as_of=as_of_cut, history=history)

            physical_assets_base = Decimal("0.00")

            net_worth = (
                total_assets + goal_reserves_base - outstanding_loan_base + physical_assets_base
            ).quantize(Decimal("0.01"))
            if detail is not None:
                detail['unlinked_loans'] = outstanding_loan_base
            return net_worth, account_base_balances

        # Extended path: assets − liabilities gives clean net worth
        # (liabilities are already in total_liabilities, loans via LOAN_OUTSTANDING accounts)
        # For backward compatibility, also subtract outstanding principal of active loans
        # that are not linked to any LOAN_OUTSTANDING account.
        linked_loan_ids = {
            a.linked_loan_id for a in accounts
            if strategy_for(a.account_type) == STRATEGY.LOAN_OUTSTANDING
            and a.linked_loan_id is not None
        }
        unlinked_loans = cls._loans_outstanding_base(
            user, base_currency, exclude_ids=linked_loan_ids, as_of=as_of_cut, history=history
        )
        total_liabilities += unlinked_loans

        # Goals: already in account balances; keep legacy goal_reserves_base addend for now
        # to avoid disrupting the net-worth number for users who use goals.
        total_net_worth = (total_assets - total_liabilities + goal_reserves_base).quantize(
            Decimal("0.01")
        )
        if detail is not None:
            detail['assets'] = (total_assets + goal_reserves_base).quantize(Decimal("0.01"))
            detail['liabilities'] = total_liabilities.quantize(Decimal("0.01"))
            detail['unlinked_loans'] = unlinked_loans
        return total_net_worth, account_base_balances

    @classmethod
    def get_net_worth_on_days(cls, user, days, details=None) -> dict:
        """{day: (net worth, {account id: value})} for several past days, exactly what get_net_worth(user, as_of=day) says
        for each, but the entries are loaded once for all of them. The days must be before today. ``details``, a dict,
        is filled with {day: the ``detail`` of that day}."""
        days = sorted(set(days))
        if not days:
            return {}
        if days[-1] >= timezone.localdate():
            raise ValueError('get_net_worth_on_days is for days before today')
        history = {'first': days[0], 'last': days[-1]}
        if details is None:
            return {day: cls.get_net_worth(user, as_of=day, history=history) for day in days}
        return {day: cls.get_net_worth(user, as_of=day, history=history, detail=details.setdefault(day, {})) for day in days}

    @classmethod
    def _net_worth_no_accounts(cls, user, as_of, extended, detail=None, history=None):
        """Net worth computation when user has no active accounts."""
        base_currency = user.profile.currency

        goal_reserves_base = cls._goal_reserves_base(user, base_currency, as_of, history=history)
        outstanding_loan_base = cls._loans_outstanding_base(user, base_currency, as_of=as_of, history=history)

        physical_assets_base = Decimal("0.00")
        if extended:
            assets = PhysicalAsset.objects.filter(user=user, is_active=True)
            for asset in assets:
                valuations = asset.valuations.all()
                if as_of is not None:
                    valuations = valuations.filter(as_of_date__lte=as_of)
                latest_val = valuations.order_by('-as_of_date', '-created_at').first()
                if latest_val:
                    val = latest_val.value
                    if asset.currency != base_currency:
                        rate = get_exchange_rate(asset.currency, base_currency)
                        val = (val * rate).quantize(Decimal("0.01"))
                    physical_assets_base += val

        if detail is not None:
            detail['assets'] = (goal_reserves_base + physical_assets_base).quantize(Decimal("0.01"))
            detail['liabilities'] = outstanding_loan_base.quantize(Decimal("0.01"))
            detail['unlinked_loans'] = outstanding_loan_base
        return (
            goal_reserves_base - outstanding_loan_base + physical_assets_base
        ).quantize(Decimal("0.01")), {}

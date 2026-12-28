import hashlib
import logging
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

logger = logging.getLogger(__name__)

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from .fx import FXService
from .models import (
    capital_account_sign,
    Account,
    CapitalEvent,
    Expense,
    Income,
    JournalEntry,
    JournalLine,
    LedgerAccount,
    Loan,
    SavingsGoal,
    Transfer,
)


class LedgerPostingService:
    """Creates balanced journal entries with idempotent writes."""

    @staticmethod
    def _has_fk(obj, fk_name):
        fk_id = getattr(obj, f"{fk_name}_id", None)
        if fk_id is not None:
            return True
        return getattr(obj, fk_name, None) is not None

    @staticmethod
    def _to_base_amount(user, amount, currency):
        try:
            base_currency = user.profile.currency
        except Exception:
            # Fallback: use Indian Rupee as default if user has no profile
            base_currency = '₹'
        if currency == base_currency:
            return Decimal("1.0"), amount
        fx_rate = FXService.rate(currency, base_currency)
        base_amount = (amount * fx_rate).quantize(Decimal("0.01"))
        return fx_rate, base_amount

    @staticmethod
    def _normalize_code(value):
        return "".join(ch if ch.isalnum() else "_" for ch in value.strip().upper())

    # LedgerAccount.code and .name are length-limited columns (PostgreSQL enforces it), while a category,
    # income source, goal or loan name can be longer.
    CODE_MAX_LENGTH = 100
    NAME_MAX_LENGTH = 150

    @classmethod
    def _fit_code(cls, prefix, normalized):
        """prefix + normalized, shortened with a hash suffix only when it would not fit the column, so
        every code that already fits stays exactly as it was and two long values stay distinct."""
        code = f"{prefix}{normalized}"
        if len(code) <= cls.CODE_MAX_LENGTH:
            return code
        digest = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:8]
        return f"{code[:cls.CODE_MAX_LENGTH - len(digest) - 1]}_{digest}"

    @classmethod
    def _fit_name(cls, name):
        return name[:cls.NAME_MAX_LENGTH]

    @classmethod
    def _get_or_create_account_ledger(cls, user, account):
        code = f"USR:{user.id}:ASSET:ACCOUNT:{account.id}"
        defaults = {
            "user": user,
            "name": cls._fit_name(f"Asset - {account.name}"),
            "account_type": "ASSET",
            "currency": account.currency,
            "is_active": True,
        }
        ledger_account, _ = LedgerAccount.objects.get_or_create(code=code, defaults=defaults)
        return ledger_account

    @classmethod
    def _get_or_create_expense_ledger(cls, user, category, currency):
        normalized_category = cls._normalize_code(category or "UNCATEGORIZED")
        code = cls._fit_code(f"USR:{user.id}:EXPENSE:CATEGORY:", normalized_category)
        defaults = {
            "user": user,
            "name": cls._fit_name(f"Expense - {category or 'Uncategorized'}"),
            "account_type": "EXPENSE",
            "currency": currency,
            "is_active": True,
        }
        ledger_account, _ = LedgerAccount.objects.get_or_create(code=code, defaults=defaults)
        return ledger_account

    @classmethod
    def _get_or_create_income_ledger(cls, user, source, currency):
        normalized_source = cls._normalize_code(source or "OTHER")
        code = cls._fit_code(f"USR:{user.id}:INCOME:SOURCE:", normalized_source)
        defaults = {
            "user": user,
            "name": cls._fit_name(f"Income - {source or 'Other'}"),
            "account_type": "INCOME",
            "currency": currency,
            "is_active": True,
        }
        ledger_account, _ = LedgerAccount.objects.get_or_create(code=code, defaults=defaults)
        return ledger_account

    @classmethod
    def _get_or_create_loan_liability_ledger(cls, user, loan):
        code = f"USR:{user.id}:LIABILITY:LOAN:{loan.id}"
        defaults = {
            "user": user,
            "name": cls._fit_name(f"Loan Liability - {loan.name}"),
            "account_type": "LIABILITY",
            "currency": loan.currency,
            "is_active": True,
        }
        ledger_account, _ = LedgerAccount.objects.get_or_create(code=code, defaults=defaults)
        return ledger_account

    @classmethod
    def _get_or_create_goal_reserve_ledger(cls, user, goal):
        code = f"USR:{user.id}:ASSET:GOAL_RESERVE:{goal.id}"
        defaults = {
            "user": user,
            "name": cls._fit_name(f"Goal Reserve - {goal.name}"),
            "account_type": "ASSET",
            # Goal contributions may come from accounts with mixed currencies.
            "currency": None,
            "is_active": True,
        }
        ledger_account, _ = LedgerAccount.objects.get_or_create(code=code, defaults=defaults)
        return ledger_account

    @classmethod
    def _goal_amount_in_account_currency(cls, contribution):
        if not contribution.account:
            return contribution.amount, contribution.goal.currency
        if contribution.goal.currency == contribution.account.currency:
            return contribution.amount, contribution.goal.currency

        rate = FXService.rate(contribution.goal.currency, contribution.account.currency)
        converted = (contribution.amount * rate).quantize(Decimal("0.01"))
        return converted, contribution.account.currency

    @classmethod
    def _find_latest_forward_entry_lines(cls, source_type, source_id):
        """
        Find the lines of the most recent non-reversal posted JournalEntry
        for the given source_type and source_id.
        """
        entries = JournalEntry.objects.filter(
            source_type=source_type,
            source_id=source_id,
            status="POSTED"
        ).order_by('-created_at', '-id')

        target_entry = None
        for entry in entries:
            description = entry.description or ""
            metadata = entry.metadata or {}
            shadow_action = metadata.get("shadow_action", "")

            is_reversal = (
                description.startswith("Reversal:") or
                "REVERSE" in shadow_action or
                metadata.get("kind") == "REVERSAL"
            )
            if not is_reversal:
                target_entry = entry
                break

        if target_entry:
            return list(target_entry.lines.all())
        return None

    @classmethod
    def _build_reversal_lines_from_original(cls, source_type, source_id):
        """
        Find the latest forward (non-reversal) JournalEntry for this source,
        and build negated lines from its lines. Reuses exact stored fx_rate_to_base and base_amount.
        """
        lines = cls._find_latest_forward_entry_lines(source_type, source_id)
        if not lines:
            return None

        reversal_lines = []
        for line in lines:
            reversal_lines.append(
                JournalLine(
                    journal_entry=None,
                    ledger_account=line.ledger_account,
                    direction="CREDIT" if line.direction == "DEBIT" else "DEBIT",
                    amount=line.amount,
                    currency=line.currency,
                    fx_rate_to_base=line.fx_rate_to_base,
                    base_amount=line.base_amount,
                    account_ref=line.account_ref,
                )
            )
        return reversal_lines

    @classmethod
    def _build_line(cls, *, entry, ledger_account, direction, amount, currency, user, account_ref=None):
        if amount < 0:
            amount = abs(amount)
            direction = "CREDIT" if direction == "DEBIT" else "DEBIT"

        fx_rate, base_amount = cls._to_base_amount(user, amount, currency)

        # Account-side line denomination requirement:
        # Convert amount to account_ref's native currency while preserving base_amount.
        # Also recompute fx_rate_to_base against the converted currency so that
        # (amount, currency, fx_rate_to_base, base_amount) remain internally consistent.
        line_amount = amount
        line_currency = currency
        if account_ref and currency != account_ref.currency:
            try:
                cross_rate = FXService.rate(currency, account_ref.currency)
                line_amount = (amount * cross_rate).quantize(Decimal("0.01"))
                line_currency = account_ref.currency
                # The account-side line is the same value in the account's currency, so it keeps the base
                # amount of the transaction. Converting it to base again through a second route (and rounding
                # twice) gave the two sides different bases, and the entry was refused as unbalanced.
                if line_amount:
                    fx_rate = (base_amount / line_amount).quantize(Decimal("0.000001"))
            except Exception as e:
                # Fall back to transaction values on conversion error
                logger.warning("FX conversion error in _build_line (%s -> %s): %s", currency, account_ref.currency, e)

        return JournalLine(
            journal_entry=entry,
            ledger_account=ledger_account,
            direction=direction,
            amount=line_amount,
            currency=line_currency,
            fx_rate_to_base=fx_rate,
            base_amount=base_amount,
            account_ref=account_ref,
        )

    @staticmethod
    def _validate_balanced(lines):
        debit = sum((line.base_amount for line in lines if line.direction == "DEBIT"), Decimal("0.00"))
        credit = sum((line.base_amount for line in lines if line.direction == "CREDIT"), Decimal("0.00"))
        if debit.quantize(Decimal("0.01")) != credit.quantize(Decimal("0.01")):
            raise ValidationError("Unbalanced journal entry in base currency.")

    @staticmethod
    def _idempotency_key(source_type, source_id, version_token):
        return f"{source_type}:{source_id}:{version_token}"

    @classmethod
    def _create_entry(
        cls,
        *,
        user,
        source_type,
        source_id,
        idempotency_key,
        description,
        metadata,
        lines,
        status="POSTED",
    ):
        cls._validate_balanced(lines)
        with transaction.atomic():
            try:
                entry, created = JournalEntry.objects.get_or_create(
                    idempotency_key=idempotency_key,
                    defaults={
                        "user": user,
                        "source_type": source_type,
                        "source_id": source_id,
                        "description": description,
                        "metadata": metadata or {},
                        "status": status,
                    },
                )
            except IntegrityError:
                entry = JournalEntry.objects.get(idempotency_key=idempotency_key)
                created = False

            if not created:
                return entry, False

            for line in lines:
                line.journal_entry = entry
            JournalLine.objects.bulk_create(lines)

            # SPEC §4: Synchronously update cached_balance on affected LedgerAccount rows via F() expressions
            from django.db.models import F
            deltas: dict[int, Decimal] = {}
            for line in lines:
                delta = line.amount if line.direction == "DEBIT" else -line.amount
                deltas[line.ledger_account_id] = deltas.get(line.ledger_account_id, Decimal("0.00")) + delta

            for ledger_account_id, total_delta in deltas.items():
                if total_delta != Decimal("0.00"):
                    LedgerAccount.objects.filter(pk=ledger_account_id).update(
                        cached_balance=F('cached_balance') + total_delta
                    )

            return entry, True

    @classmethod
    def bulk_post(cls, items, *, kind):
        """Post many expenses (kind="EXPENSE") or many income rows (kind="INCOME") at once.

        The entries are exactly the ones post_expense/post_income write one at a time (same idempotency keys, same
        metadata, same lines, same cached-balance changes), in a handful of queries instead of about nine per row:
        ledger accounts are looked up once each, the entries and their lines are inserted in bulk, and each ledger
        account's cached balance is updated once with the sum of the changes. A row already posted under the same
        key is skipped, so running it twice is safe. Returns how many entries were written."""
        from .models import _build_ledger_version

        if not items:
            return 0
        asset_ledgers, other_ledgers = {}, {}
        prepared = []           # (entry, lines)
        for item in items:
            if item.account is None:
                raise ValidationError(f"{kind.title()} must be linked to an account for ledger posting.")
            user = item.user
            if item.account_id not in asset_ledgers:
                asset_ledgers[item.account_id] = cls._get_or_create_account_ledger(user, item.account)
            asset_ledger = asset_ledgers[item.account_id]
            if kind == "EXPENSE":
                memo_key = (item.category, item.currency)
                if memo_key not in other_ledgers:
                    other_ledgers[memo_key] = cls._get_or_create_expense_ledger(user, item.category, item.currency)
                lines = [
                    cls._build_line(entry=None, ledger_account=other_ledgers[memo_key], direction="DEBIT",
                                    amount=item.amount, currency=item.currency, user=user),
                    cls._build_line(entry=None, ledger_account=asset_ledger, direction="CREDIT", amount=item.amount,
                                    currency=item.currency, user=user, account_ref=item.account),
                ]
            else:
                memo_key = (item.source, item.currency)
                if memo_key not in other_ledgers:
                    other_ledgers[memo_key] = cls._get_or_create_income_ledger(user, item.source, item.currency)
                lines = [
                    cls._build_line(entry=None, ledger_account=asset_ledger, direction="DEBIT", amount=item.amount,
                                    currency=item.currency, user=user, account_ref=item.account),
                    cls._build_line(entry=None, ledger_account=other_ledgers[memo_key], direction="CREDIT",
                                    amount=item.amount, currency=item.currency, user=user),
                ]
            cls._validate_balanced(lines)
            version_token = _build_ledger_version(item, "CREATE")
            entry = JournalEntry(
                user=user, source_type=kind, source_id=item.id,
                idempotency_key=cls._idempotency_key(kind, item.id, f"{version_token}-POST"),
                description=item.description, metadata={"shadow_action": "CREATE", "version": version_token},
                status="POSTED",
            )
            prepared.append((entry, lines))

        with transaction.atomic():
            taken = set(JournalEntry.objects.filter(idempotency_key__in=[e.idempotency_key for e, _ in prepared])
                        .values_list("idempotency_key", flat=True))
            fresh = [(entry, lines) for entry, lines in prepared if entry.idempotency_key not in taken]
            if not fresh:
                return 0
            JournalEntry.objects.bulk_create([entry for entry, _ in fresh])
            all_lines = []
            deltas: dict[int, Decimal] = {}
            for entry, lines in fresh:
                for line in lines:
                    line.journal_entry = entry
                    all_lines.append(line)
                    delta = line.amount if line.direction == "DEBIT" else -line.amount
                    deltas[line.ledger_account_id] = deltas.get(line.ledger_account_id, Decimal("0.00")) + delta
            JournalLine.objects.bulk_create(all_lines)

            from django.db.models import F
            for ledger_account_id, total_delta in deltas.items():
                if total_delta != Decimal("0.00"):
                    LedgerAccount.objects.filter(pk=ledger_account_id).update(
                        cached_balance=F('cached_balance') + total_delta)
            return len(fresh)

    @classmethod
    def post_expense(cls, *, expense, idempotency_key, metadata=None):
        user = expense.user
        if expense.account is None:
            raise ValidationError("Expense must be linked to an account for ledger posting.")

        expense_ledger = cls._get_or_create_expense_ledger(user, expense.category, expense.currency)
        asset_ledger = cls._get_or_create_account_ledger(user, expense.account)

        lines = [
            cls._build_line(
                entry=None,
                ledger_account=expense_ledger,
                direction="DEBIT",
                amount=expense.amount,
                currency=expense.currency,
                user=user,
            ),
            cls._build_line(
                entry=None,
                ledger_account=asset_ledger,
                direction="CREDIT",
                amount=expense.amount,
                currency=expense.currency,
                user=user,
                account_ref=expense.account,
            ),
        ]

        return cls._create_entry(
            user=user,
            source_type="EXPENSE",
            source_id=expense.id,
            idempotency_key=idempotency_key,
            description=expense.description,
            metadata=metadata,
            lines=lines,
        )

    @classmethod
    def post_income(cls, *, income, idempotency_key, metadata=None):
        user = income.user
        if income.account is None:
            raise ValidationError("Income must be linked to an account for ledger posting.")

        asset_ledger = cls._get_or_create_account_ledger(user, income.account)
        income_ledger = cls._get_or_create_income_ledger(user, income.source, income.currency)

        lines = [
            cls._build_line(
                entry=None,
                ledger_account=asset_ledger,
                direction="DEBIT",
                amount=income.amount,
                currency=income.currency,
                user=user,
                account_ref=income.account,
            ),
            cls._build_line(
                entry=None,
                ledger_account=income_ledger,
                direction="CREDIT",
                amount=income.amount,
                currency=income.currency,
                user=user,
            ),
        ]

        return cls._create_entry(
            user=user,
            source_type="INCOME",
            source_id=income.id,
            idempotency_key=idempotency_key,
            description=income.description or income.source,
            metadata=metadata,
            lines=lines,
        )

    @classmethod
    def post_transfer(cls, *, transfer, idempotency_key, metadata=None):
        user = transfer.user
        source_ledger = cls._get_or_create_account_ledger(user, transfer.from_account)
        destination_ledger = cls._get_or_create_account_ledger(user, transfer.to_account)

        lines = [
            cls._build_line(
                entry=None,
                ledger_account=destination_ledger,
                direction="DEBIT",
                amount=transfer.amount,
                currency=transfer.from_account.currency,
                user=user,
                account_ref=transfer.to_account,
            ),
            cls._build_line(
                entry=None,
                ledger_account=source_ledger,
                direction="CREDIT",
                amount=transfer.amount,
                currency=transfer.from_account.currency,
                user=user,
                account_ref=transfer.from_account,
            ),
        ]

        return cls._create_entry(
            user=user,
            source_type="TRANSFER",
            source_id=transfer.id,
            idempotency_key=idempotency_key,
            description=transfer.description or "Account transfer",
            metadata=metadata,
            lines=lines,
        )

    @classmethod
    def post_loan_repayment(cls, *, repayment, idempotency_key, metadata=None):
        user = repayment.loan.user
        if repayment.from_account is None:
            raise ValidationError("Loan repayment must include a paying account for ledger posting.")

        paying_asset_ledger = cls._get_or_create_account_ledger(user, repayment.from_account)
        loan_liability_ledger = cls._get_or_create_loan_liability_ledger(user, repayment.loan)
        interest_expense_ledger = cls._get_or_create_expense_ledger(
            user,
            f"Loan Interest - {repayment.loan.name}",
            repayment.loan.currency,
        )

        lines = []
        if repayment.principal_portion > 0:
            lines.append(
                cls._build_line(
                    entry=None,
                    ledger_account=loan_liability_ledger,
                    direction="DEBIT",
                    amount=repayment.principal_portion,
                    currency=repayment.loan.currency,
                    user=user,
                )
            )

        if repayment.interest_portion > 0:
            lines.append(
                cls._build_line(
                    entry=None,
                    ledger_account=interest_expense_ledger,
                    direction="DEBIT",
                    amount=repayment.interest_portion,
                    currency=repayment.loan.currency,
                    user=user,
                )
            )

        lines.append(
            cls._build_line(
                entry=None,
                ledger_account=paying_asset_ledger,
                direction="CREDIT",
                amount=repayment.amount,
                currency=repayment.loan.currency,
                user=user,
                account_ref=repayment.from_account,
            )
        )

        return cls._create_entry(
            user=user,
            source_type="LOAN_REPAYMENT",
            source_id=repayment.id,
            idempotency_key=idempotency_key,
            description=f"Loan repayment for {repayment.loan.name}",
            metadata=metadata,
            lines=lines,
        )

    @classmethod
    def post_loan_disbursement(cls, *, disbursement, idempotency_key, metadata=None):
        """Money lent to the person arrives in an account: the account is debited (it holds more) and the loan's
        liability is credited (they owe more). The mirror of a repayment's principal."""
        loan = disbursement.loan
        user = loan.user
        if disbursement.account is None:
            raise ValidationError("A loan amount received must be linked to an account for ledger posting.")

        asset_ledger = cls._get_or_create_account_ledger(user, disbursement.account)
        loan_liability_ledger = cls._get_or_create_loan_liability_ledger(user, loan)
        lines = [
            cls._build_line(entry=None, ledger_account=asset_ledger, direction="DEBIT", amount=disbursement.amount,
                            currency=loan.currency, user=user, account_ref=disbursement.account),
            cls._build_line(entry=None, ledger_account=loan_liability_ledger, direction="CREDIT",
                            amount=disbursement.amount, currency=loan.currency, user=user),
        ]
        return cls._create_entry(
            user=user, source_type="LOAN_DISBURSEMENT", source_id=disbursement.id, idempotency_key=idempotency_key,
            description=f"Loan received: {loan.name}", metadata=metadata, lines=lines,
        )

    @classmethod
    def _post_loan_disbursement_reversal(cls, *, disbursement, idempotency_key, metadata=None):
        loan = disbursement.loan
        user = loan.user
        if disbursement.account is None:
            return None, False

        lines = cls._build_reversal_lines_from_original("LOAN_DISBURSEMENT", disbursement.id)
        if not lines:
            asset_ledger = cls._get_or_create_account_ledger(user, disbursement.account)
            loan_liability_ledger = cls._get_or_create_loan_liability_ledger(user, loan)
            lines = [
                cls._build_line(entry=None, ledger_account=asset_ledger, direction="CREDIT", amount=disbursement.amount,
                                currency=loan.currency, user=user, account_ref=disbursement.account),
                cls._build_line(entry=None, ledger_account=loan_liability_ledger, direction="DEBIT",
                                amount=disbursement.amount, currency=loan.currency, user=user),
            ]
        return cls._create_entry(
            user=user, source_type="LOAN_DISBURSEMENT", source_id=disbursement.id, idempotency_key=idempotency_key,
            description=f"Reversal: Loan received: {loan.name}", metadata=metadata, lines=lines, status="POSTED",
        )

    @classmethod
    def shadow_post_loan_disbursement_create(cls, *, disbursement, version_token):
        if not cls._has_fk(disbursement, "account"):
            return None, False
        return cls.post_loan_disbursement(
            disbursement=disbursement,
            idempotency_key=cls._idempotency_key("LOAN_DISBURSEMENT", disbursement.id, f"{version_token}-POST"),
            metadata={"shadow_action": "CREATE", "version": version_token},
        )

    @classmethod
    def shadow_post_loan_disbursement_delete(cls, *, disbursement, version_token):
        return cls._post_loan_disbursement_reversal(
            disbursement=disbursement,
            idempotency_key=cls._idempotency_key("LOAN_DISBURSEMENT", disbursement.id, f"{version_token}-REV"),
            metadata={"shadow_action": "DELETE_REVERSE", "version": version_token},
        )

    @classmethod
    def post_goal_contribution(cls, *, contribution, idempotency_key, metadata=None):
        user = contribution.goal.user
        if contribution.account is None:
            raise ValidationError("Goal contribution must include a source account for ledger posting.")

        source_asset_ledger = cls._get_or_create_account_ledger(user, contribution.account)
        goal_reserve_ledger = cls._get_or_create_goal_reserve_ledger(user, contribution.goal)
        amount, currency = cls._goal_amount_in_account_currency(contribution)

        lines = [
            cls._build_line(
                entry=None,
                ledger_account=goal_reserve_ledger,
                direction="DEBIT",
                amount=amount,
                currency=currency,
                user=user,
            ),
            cls._build_line(
                entry=None,
                ledger_account=source_asset_ledger,
                direction="CREDIT",
                amount=amount,
                currency=currency,
                user=user,
                account_ref=contribution.account,
            ),
        ]

        return cls._create_entry(
            user=user,
            source_type="GOAL_CONTRIBUTION",
            source_id=contribution.id,
            idempotency_key=idempotency_key,
            description=f"Goal contribution for {contribution.goal.name}",
            metadata=metadata,
            lines=lines,
        )

    @classmethod
    def post_opening_balance(cls, *, account, idempotency_key=None, metadata=None):
        """Backfills an opening balance adjustment entry for an account.

        For zero-balance accounts, posts a zero-amount marker entry so that
        LedgerReadService._get_opening_account_ids() finds this account and uses
        the ledger-derived balance (0.00) rather than falling back to account.balance.
        This closes the opening-entry gap: every account (including zero-balance and
        freshly created ones) now has an opening entry in the ledger.

        The zero-amount case produces two lines with amount=0, direction DEBIT/CREDIT —
        debit_total == credit_total == 0 which passes _validate_balanced correctly.
        """
        user = account.user

        # The opening balance is what the account held BEFORE the ledger started recording it. For a new
        # account that is its whole balance; for a legacy one that already has posted lines (transactions made
        # since ledger writing began), those lines are part of the balance already, so they are taken off.
        # Posting the full balance there counted every one of those transactions twice.
        already_posted = Decimal("0.00")
        existing_lines = JournalLine.objects.filter(
            account_ref_id=account.pk, journal_entry__status="POSTED"
        ).values("direction", "currency").annotate(total=Sum("amount")).order_by()
        for row in existing_lines:
            amount_in_account = row["total"]
            if row["currency"] and row["currency"] != account.currency:
                amount_in_account = (amount_in_account * FXService.rate(row["currency"], account.currency)).quantize(Decimal("0.01"))
            already_posted += amount_in_account if row["direction"] == "DEBIT" else -amount_in_account
        opening_balance = (account.balance - already_posted).quantize(Decimal("0.01"))
        amount = abs(opening_balance)

        asset_ledger = cls._get_or_create_account_ledger(user, account)
        equity_ledger, _ = LedgerAccount.objects.get_or_create(
            code=f"USR:{user.id}:EQUITY:OPENING_BALANCE",
            defaults={
                "user": user,
                "name": "Opening Balance Equity",
                "account_type": "EQUITY",
                "currency": account.currency,
                "is_active": True,
            },
        )

        if opening_balance >= 0:
            debit_ledger, credit_ledger = asset_ledger, equity_ledger
        else:
            debit_ledger, credit_ledger = equity_ledger, asset_ledger

        lines = [
            cls._build_line(
                entry=None,
                ledger_account=debit_ledger,
                direction="DEBIT",
                amount=amount,
                currency=account.currency,
                user=user,
                account_ref=account if debit_ledger == asset_ledger else None,
            ),
            cls._build_line(
                entry=None,
                ledger_account=credit_ledger,
                direction="CREDIT",
                amount=amount,
                currency=account.currency,
                user=user,
                account_ref=account if credit_ledger == asset_ledger else None,
            ),
        ]

        key = idempotency_key or cls._idempotency_key("ADJUSTMENT", account.id, "OPENING")
        payload = {
            "opening_account_id": account.id,
            "opening_balance": str(opening_balance),
            "currency": account.currency,
            "kind": "OPENING_BALANCE",
        }
        if metadata:
            payload.update(metadata)

        return cls._create_entry(
            user=user,
            source_type="ADJUSTMENT",
            source_id=account.id,
            idempotency_key=key,
            description=f"Opening balance backfill for {account.name}",
            metadata=payload,
            lines=lines,
        )

    @classmethod
    def post_account_balance_adjustment(cls, *, account, delta, version_token, metadata=None):
        """Posts an ADJUSTMENT entry when an account balance is manually edited."""
        user = account.user
        delta = Decimal(str(delta)).quantize(Decimal("0.01"))
        if delta == Decimal("0.00"):
            return None, False

        amount = abs(delta)
        asset_ledger = cls._get_or_create_account_ledger(user, account)
        equity_ledger, _ = LedgerAccount.objects.get_or_create(
            code=f"USR:{user.id}:EQUITY:MANUAL_BALANCE_ADJUSTMENT",
            defaults={
                "user": user,
                "name": "Manual Balance Adjustment Equity",
                "account_type": "EQUITY",
                "currency": account.currency,
                "is_active": True,
            },
        )

        # Positive delta means asset increased (debit asset, credit equity).
        if delta > 0:
            debit_ledger, credit_ledger = asset_ledger, equity_ledger
        else:
            debit_ledger, credit_ledger = equity_ledger, asset_ledger

        lines = [
            cls._build_line(
                entry=None,
                ledger_account=debit_ledger,
                direction="DEBIT",
                amount=amount,
                currency=account.currency,
                user=user,
                account_ref=account if debit_ledger == asset_ledger else None,
            ),
            cls._build_line(
                entry=None,
                ledger_account=credit_ledger,
                direction="CREDIT",
                amount=amount,
                currency=account.currency,
                user=user,
                account_ref=account if credit_ledger == asset_ledger else None,
            ),
        ]

        payload = {
            "kind": "MANUAL_BALANCE_EDIT",
            "account_id": account.id,
            "currency": account.currency,
            "delta": str(delta),
            "version": version_token,
        }
        if metadata:
            payload.update(metadata)

        return cls._create_entry(
            user=user,
            source_type="ADJUSTMENT",
            source_id=account.id,
            idempotency_key=cls._idempotency_key("ADJUSTMENT", account.id, version_token),
            description=f"Manual balance adjustment for {account.name}",
            metadata=payload,
            lines=lines,
        )

    @classmethod
    def _post_expense_reversal(cls, *, expense, idempotency_key, metadata=None):
        user = expense.user
        if expense.account is None:
            return None, False

        lines = cls._build_reversal_lines_from_original("EXPENSE", expense.id)
        if not lines:
            expense_ledger = cls._get_or_create_expense_ledger(user, expense.category, expense.currency)
            asset_ledger = cls._get_or_create_account_ledger(user, expense.account)
            lines = [
                cls._build_line(
                    entry=None,
                    ledger_account=asset_ledger,
                    direction="DEBIT",
                    amount=expense.amount,
                    currency=expense.currency,
                    user=user,
                    account_ref=expense.account,
                ),
                cls._build_line(
                    entry=None,
                    ledger_account=expense_ledger,
                    direction="CREDIT",
                    amount=expense.amount,
                    currency=expense.currency,
                    user=user,
                ),
            ]

        return cls._create_entry(
            user=user,
            source_type="EXPENSE",
            source_id=expense.id,
            idempotency_key=idempotency_key,
            description=f"Reversal: {expense.description}",
            metadata=metadata,
            lines=lines,
            status="POSTED",
        )

    @classmethod
    def _post_income_reversal(cls, *, income, idempotency_key, metadata=None):
        user = income.user
        if income.account is None:
            return None, False

        lines = cls._build_reversal_lines_from_original("INCOME", income.id)
        if not lines:
            asset_ledger = cls._get_or_create_account_ledger(user, income.account)
            income_ledger = cls._get_or_create_income_ledger(user, income.source, income.currency)
            lines = [
                cls._build_line(
                    entry=None,
                    ledger_account=income_ledger,
                    direction="DEBIT",
                    amount=income.amount,
                    currency=income.currency,
                    user=user,
                ),
                cls._build_line(
                    entry=None,
                    ledger_account=asset_ledger,
                    direction="CREDIT",
                    amount=income.amount,
                    currency=income.currency,
                    user=user,
                    account_ref=income.account,
                ),
            ]

        return cls._create_entry(
            user=user,
            source_type="INCOME",
            source_id=income.id,
            idempotency_key=idempotency_key,
            description=f"Reversal: {income.description or income.source}",
            metadata=metadata,
            lines=lines,
            status="POSTED",
        )

    @classmethod
    def _post_transfer_reversal(cls, *, transfer, idempotency_key, metadata=None):
        user = transfer.user
        lines = cls._build_reversal_lines_from_original("TRANSFER", transfer.id)
        if not lines:
            source_ledger = cls._get_or_create_account_ledger(user, transfer.from_account)
            destination_ledger = cls._get_or_create_account_ledger(user, transfer.to_account)
            lines = [
                cls._build_line(
                    entry=None,
                    ledger_account=source_ledger,
                    direction="DEBIT",
                    amount=transfer.amount,
                    currency=transfer.from_account.currency,
                    user=user,
                    account_ref=transfer.from_account,
                ),
                cls._build_line(
                    entry=None,
                    ledger_account=destination_ledger,
                    direction="CREDIT",
                    amount=transfer.amount,
                    currency=transfer.from_account.currency,
                    user=user,
                    account_ref=transfer.to_account,
                ),
            ]

        return cls._create_entry(
            user=user,
            source_type="TRANSFER",
            source_id=transfer.id,
            idempotency_key=idempotency_key,
            description=f"Reversal: {transfer.description or 'Account transfer'}",
            metadata=metadata,
            lines=lines,
            status="POSTED",
        )

    @classmethod
    def _post_loan_repayment_reversal(cls, *, repayment, idempotency_key, metadata=None):
        user = repayment.loan.user
        if repayment.from_account is None:
            return None, False

        lines = cls._build_reversal_lines_from_original("LOAN_REPAYMENT", repayment.id)
        if not lines:
            paying_asset_ledger = cls._get_or_create_account_ledger(user, repayment.from_account)
            loan_liability_ledger = cls._get_or_create_loan_liability_ledger(user, repayment.loan)
            interest_expense_ledger = cls._get_or_create_expense_ledger(
                user,
                f"Loan Interest - {repayment.loan.name}",
                repayment.loan.currency,
            )
            lines = [
                cls._build_line(
                    entry=None,
                    ledger_account=paying_asset_ledger,
                    direction="DEBIT",
                    amount=repayment.amount,
                    currency=repayment.loan.currency,
                    user=user,
                    account_ref=repayment.from_account,
                ),
                cls._build_line(
                    entry=None,
                    ledger_account=loan_liability_ledger,
                    direction="CREDIT",
                    amount=repayment.principal_portion,
                    currency=repayment.loan.currency,
                    user=user,
                ),
                cls._build_line(
                    entry=None,
                    ledger_account=interest_expense_ledger,
                    direction="CREDIT",
                    amount=repayment.interest_portion,
                    currency=repayment.loan.currency,
                    user=user,
                ),
            ]

        return cls._create_entry(
            user=user,
            source_type="LOAN_REPAYMENT",
            source_id=repayment.id,
            idempotency_key=idempotency_key,
            description=f"Reversal: Loan repayment for {repayment.loan.name}",
            metadata=metadata,
            lines=lines,
            status="POSTED",
        )

    @classmethod
    def _post_goal_contribution_reversal(cls, *, contribution, idempotency_key, metadata=None):
        user = contribution.goal.user
        if contribution.account is None:
            return None, False

        lines = cls._build_reversal_lines_from_original("GOAL_CONTRIBUTION", contribution.id)
        if not lines:
            source_asset_ledger = cls._get_or_create_account_ledger(user, contribution.account)
            goal_reserve_ledger = cls._get_or_create_goal_reserve_ledger(user, contribution.goal)
            amount, currency = cls._goal_amount_in_account_currency(contribution)
            lines = [
                cls._build_line(
                    entry=None,
                    ledger_account=source_asset_ledger,
                    direction="DEBIT",
                    amount=amount,
                    currency=currency,
                    user=user,
                    account_ref=contribution.account,
                ),
                cls._build_line(
                    entry=None,
                    ledger_account=goal_reserve_ledger,
                    direction="CREDIT",
                    amount=amount,
                    currency=currency,
                    user=user,
                ),
            ]

        return cls._create_entry(
            user=user,
            source_type="GOAL_CONTRIBUTION",
            source_id=contribution.id,
            idempotency_key=idempotency_key,
            description=f"Reversal: Goal contribution for {contribution.goal.name}",
            metadata=metadata,
            lines=lines,
            status="POSTED",
        )

    @classmethod
    def shadow_post_expense_create(cls, *, expense, version_token):
        if not cls._has_fk(expense, "account"):
            return None, False

        idempotency_key = cls._idempotency_key("EXPENSE", expense.id, f"{version_token}-POST")
        return cls.post_expense(
            expense=expense,
            idempotency_key=idempotency_key,
            metadata={"shadow_action": "CREATE", "version": version_token},
        )

    @classmethod
    def shadow_post_expense_update(cls, *, expense, previous_expense, version_token):
        cls._post_expense_reversal(
            expense=previous_expense,
            idempotency_key=cls._idempotency_key("EXPENSE", expense.id, f"{version_token}-REV"),
            metadata={"shadow_action": "UPDATE_REVERSE", "version": version_token},
        )
        if not cls._has_fk(expense, "account"):
            return None, False

        return cls.post_expense(
            expense=expense,
            idempotency_key=cls._idempotency_key("EXPENSE", expense.id, f"{version_token}-POST"),
            metadata={"shadow_action": "UPDATE_POST", "version": version_token},
        )

    @classmethod
    def shadow_post_expense_delete(cls, *, expense, version_token):
        return cls._post_expense_reversal(
            expense=expense,
            idempotency_key=cls._idempotency_key("EXPENSE", expense.id, f"{version_token}-REV"),
            metadata={"shadow_action": "DELETE_REVERSE", "version": version_token},
        )

    @classmethod
    def shadow_post_income_create(cls, *, income, version_token):
        if not cls._has_fk(income, "account"):
            return None, False

        idempotency_key = cls._idempotency_key("INCOME", income.id, f"{version_token}-POST")
        return cls.post_income(
            income=income,
            idempotency_key=idempotency_key,
            metadata={"shadow_action": "CREATE", "version": version_token},
        )

    @classmethod
    def shadow_post_income_update(cls, *, income, previous_income, version_token):
        cls._post_income_reversal(
            income=previous_income,
            idempotency_key=cls._idempotency_key("INCOME", income.id, f"{version_token}-REV"),
            metadata={"shadow_action": "UPDATE_REVERSE", "version": version_token},
        )
        if not cls._has_fk(income, "account"):
            return None, False

        return cls.post_income(
            income=income,
            idempotency_key=cls._idempotency_key("INCOME", income.id, f"{version_token}-POST"),
            metadata={"shadow_action": "UPDATE_POST", "version": version_token},
        )

    @classmethod
    def shadow_post_income_delete(cls, *, income, version_token):
        return cls._post_income_reversal(
            income=income,
            idempotency_key=cls._idempotency_key("INCOME", income.id, f"{version_token}-REV"),
            metadata={"shadow_action": "DELETE_REVERSE", "version": version_token},
        )

    @classmethod
    def shadow_post_transfer_create(cls, *, transfer, version_token):
        idempotency_key = cls._idempotency_key("TRANSFER", transfer.id, f"{version_token}-POST")
        return cls.post_transfer(
            transfer=transfer,
            idempotency_key=idempotency_key,
            metadata={"shadow_action": "CREATE", "version": version_token},
        )

    @classmethod
    def shadow_post_transfer_update(cls, *, transfer, previous_transfer, version_token):
        cls._post_transfer_reversal(
            transfer=previous_transfer,
            idempotency_key=cls._idempotency_key("TRANSFER", transfer.id, f"{version_token}-REV"),
            metadata={"shadow_action": "UPDATE_REVERSE", "version": version_token},
        )
        return cls.post_transfer(
            transfer=transfer,
            idempotency_key=cls._idempotency_key("TRANSFER", transfer.id, f"{version_token}-POST"),
            metadata={"shadow_action": "UPDATE_POST", "version": version_token},
        )

    @classmethod
    def shadow_post_transfer_delete(cls, *, transfer, version_token):
        return cls._post_transfer_reversal(
            transfer=transfer,
            idempotency_key=cls._idempotency_key("TRANSFER", transfer.id, f"{version_token}-REV"),
            metadata={"shadow_action": "DELETE_REVERSE", "version": version_token},
        )

    @classmethod
    def shadow_post_loan_repayment_create(cls, *, repayment, version_token):
        if not cls._has_fk(repayment, "from_account"):
            return None, False

        idempotency_key = cls._idempotency_key("LOAN_REPAYMENT", repayment.id, f"{version_token}-POST")
        return cls.post_loan_repayment(
            repayment=repayment,
            idempotency_key=idempotency_key,
            metadata={"shadow_action": "CREATE", "version": version_token},
        )

    @classmethod
    def shadow_post_loan_repayment_update(cls, *, repayment, previous_repayment, version_token):
        cls._post_loan_repayment_reversal(
            repayment=previous_repayment,
            idempotency_key=cls._idempotency_key("LOAN_REPAYMENT", repayment.id, f"{version_token}-REV"),
            metadata={"shadow_action": "UPDATE_REVERSE", "version": version_token},
        )
        if not cls._has_fk(repayment, "from_account"):
            return None, False

        return cls.post_loan_repayment(
            repayment=repayment,
            idempotency_key=cls._idempotency_key("LOAN_REPAYMENT", repayment.id, f"{version_token}-POST"),
            metadata={"shadow_action": "UPDATE_POST", "version": version_token},
        )

    @classmethod
    def shadow_post_loan_repayment_delete(cls, *, repayment, version_token):
        return cls._post_loan_repayment_reversal(
            repayment=repayment,
            idempotency_key=cls._idempotency_key("LOAN_REPAYMENT", repayment.id, f"{version_token}-REV"),
            metadata={"shadow_action": "DELETE_REVERSE", "version": version_token},
        )

    @classmethod
    def shadow_post_goal_contribution_create(cls, *, contribution, version_token):
        if not cls._has_fk(contribution, "account"):
            return None, False

        return cls.post_goal_contribution(
            contribution=contribution,
            idempotency_key=cls._idempotency_key("GOAL_CONTRIBUTION", contribution.id, f"{version_token}-POST"),
            metadata={"shadow_action": "CREATE", "version": version_token},
        )

    @classmethod
    def shadow_post_goal_contribution_update(cls, *, contribution, previous_contribution, version_token):
        cls._post_goal_contribution_reversal(
            contribution=previous_contribution,
            idempotency_key=cls._idempotency_key("GOAL_CONTRIBUTION", contribution.id, f"{version_token}-REV"),
            metadata={"shadow_action": "UPDATE_REVERSE", "version": version_token},
        )
        if not cls._has_fk(contribution, "account"):
            return None, False

        return cls.post_goal_contribution(
            contribution=contribution,
            idempotency_key=cls._idempotency_key("GOAL_CONTRIBUTION", contribution.id, f"{version_token}-POST"),
            metadata={"shadow_action": "UPDATE_POST", "version": version_token},
        )

    @classmethod
    def shadow_post_goal_contribution_delete(cls, *, contribution, version_token):
        return cls._post_goal_contribution_reversal(
            contribution=contribution,
            idempotency_key=cls._idempotency_key("GOAL_CONTRIBUTION", contribution.id, f"{version_token}-REV"),
            metadata={"shadow_action": "DELETE_REVERSE", "version": version_token},
        )


    # ------------------------------------------------------------------ #
    #  Capital Event ledger helpers                                        #
    # ------------------------------------------------------------------ #

    @classmethod
    def _get_or_create_capital_event_ledger(cls, user, subtype, currency):
        normalized = cls._normalize_code(subtype or "OTHER")
        # (a gift received brings money in, so it is filed on an income ledger, not an expense one)
        kind = "INCOME" if capital_account_sign(subtype) > 0 else "EXPENSE"
        code = cls._fit_code(f"USR:{user.id}:{kind}:CAPITAL_EVENT:", normalized)
        defaults = {
            "user": user,
            "name": cls._fit_name(f"Capital Event - {subtype or 'Other'}"),
            "account_type": kind,
            "currency": currency,
            "is_active": True,
        }
        ledger_account, _ = LedgerAccount.objects.get_or_create(code=code, defaults=defaults)
        return ledger_account

    @classmethod
    def post_capital_event(cls, *, event, idempotency_key, metadata=None):
        user = event.user
        if event.account is None:
            raise ValidationError("Capital event must be linked to an account for ledger posting.")
        if not getattr(event, "include_in_net_worth", True):
            return None, False       # left out of cash flow / net worth: it never moved the account, so the ledger has nothing
        capital_ledger = cls._get_or_create_capital_event_ledger(user, event.subtype, event.currency)
        asset_ledger = cls._get_or_create_account_ledger(user, event.account)
        money_in = capital_account_sign(event.subtype) > 0       # a gift received adds to the account; the rest take from it
        lines = [
            cls._build_line(
                entry=None,
                ledger_account=capital_ledger,
                direction="CREDIT" if money_in else "DEBIT",
                amount=event.amount,
                currency=event.currency,
                user=user,
            ),
            cls._build_line(
                entry=None,
                ledger_account=asset_ledger,
                direction="DEBIT" if money_in else "CREDIT",
                amount=event.amount,
                currency=event.currency,
                user=user,
                account_ref=event.account,
            ),
        ]
        return cls._create_entry(
            user=user,
            source_type="CAPITAL_EVENT",
            source_id=event.id,
            idempotency_key=idempotency_key,
            description=event.note or event.get_subtype_display(),
            metadata=metadata,
            lines=lines,
        )

    @classmethod
    def _post_capital_event_reversal(cls, *, event, idempotency_key, metadata=None):
        user = event.user
        if event.account is None:
            return None, False

        if not getattr(event, "include_in_net_worth", True):
            return None, False       # left out of cash flow / net worth: it never moved the account, so nothing to take back
        lines = cls._build_reversal_lines_from_original("CAPITAL_EVENT", event.id)
        if not lines:
            capital_ledger = cls._get_or_create_capital_event_ledger(user, event.subtype, event.currency)
            asset_ledger = cls._get_or_create_account_ledger(user, event.account)
            money_in = capital_account_sign(event.subtype) > 0
            lines = [
                cls._build_line(
                    entry=None,
                    ledger_account=asset_ledger,
                    direction="CREDIT" if money_in else "DEBIT",
                    amount=event.amount,
                    currency=event.currency,
                    user=user,
                    account_ref=event.account,
                ),
                cls._build_line(
                    entry=None,
                    ledger_account=capital_ledger,
                    direction="DEBIT" if money_in else "CREDIT",
                    amount=event.amount,
                    currency=event.currency,
                    user=user,
                ),
            ]

        return cls._create_entry(
            user=user,
            source_type="CAPITAL_EVENT",
            source_id=event.id,
            idempotency_key=idempotency_key,
            description=f"Reversal: {event.note or event.get_subtype_display()}",
            metadata=metadata,
            lines=lines,
            status="POSTED",
        )

    @classmethod
    def shadow_post_capital_event_create(cls, *, event, version_token):
        if not cls._has_fk(event, "account"):
            return None, False
        return cls.post_capital_event(
            event=event,
            idempotency_key=cls._idempotency_key("CAPITAL_EVENT", event.id, f"{version_token}-POST"),
            metadata={"shadow_action": "CREATE", "version": version_token},
        )

    @classmethod
    def shadow_post_capital_event_update(cls, *, event, previous_event, version_token):
        cls._post_capital_event_reversal(
            event=previous_event,
            idempotency_key=cls._idempotency_key("CAPITAL_EVENT", event.id, f"{version_token}-REV"),
            metadata={"shadow_action": "UPDATE_REVERSE", "version": version_token},
        )
        if not cls._has_fk(event, "account"):
            return None, False
        return cls.post_capital_event(
            event=event,
            idempotency_key=cls._idempotency_key("CAPITAL_EVENT", event.id, f"{version_token}-POST"),
            metadata={"shadow_action": "UPDATE_POST", "version": version_token},
        )

    @classmethod
    def shadow_post_capital_event_delete(cls, *, event, version_token):
        return cls._post_capital_event_reversal(
            event=event,
            idempotency_key=cls._idempotency_key("CAPITAL_EVENT", event.id, f"{version_token}-REV"),
            metadata={"shadow_action": "DELETE_REVERSE", "version": version_token},
        )

    @staticmethod
    def _capital_event_like(data):
        from django.contrib.auth.models import User as _User
        user = _User.objects.get(pk=data["user_id"])
        account = Account.objects.filter(pk=data.get("account_id")).first() if data.get("account_id") else None
        linked_loan = Loan.objects.filter(pk=data.get("linked_loan_id")).first() if data.get("linked_loan_id") else None
        subtype = data.get("subtype", "other")
        subtype_map = dict(CapitalEvent.SUBTYPE_CHOICES)
        obj = SimpleNamespace(
            id=data["source_id"],
            user=user,
            amount=Decimal(data["amount"]),
            currency=data["currency"],
            subtype=subtype,
            note=data.get("note", ""),
            account=account,
            linked_loan=linked_loan,
            include_in_net_worth=data.get("include_in_net_worth", True),
        )
        obj.get_subtype_display = lambda: subtype_map.get(subtype, subtype)
        return obj

    @staticmethod
    def _expense_like(data):
        user = Expense._meta.get_field("user").remote_field.model.objects.get(pk=data["user_id"])
        account = Account.objects.filter(pk=data.get("account_id")).first() if data.get("account_id") else None
        return SimpleNamespace(
            id=data["source_id"],
            user=user,
            amount=Decimal(data["amount"]),
            currency=data["currency"],
            category=data.get("category"),
            description=data.get("description"),
            account=account,
        )

    @staticmethod
    def _income_like(data):
        user = Income._meta.get_field("user").remote_field.model.objects.get(pk=data["user_id"])
        account = Account.objects.filter(pk=data.get("account_id")).first() if data.get("account_id") else None
        return SimpleNamespace(
            id=data["source_id"],
            user=user,
            amount=Decimal(data["amount"]),
            currency=data["currency"],
            source=data.get("source"),
            description=data.get("description"),
            account=account,
        )

    @staticmethod
    def _transfer_like(data):
        user = Transfer._meta.get_field("user").remote_field.model.objects.get(pk=data["user_id"])
        from_account = Account.objects.get(pk=data["from_account_id"])
        to_account = Account.objects.get(pk=data["to_account_id"])
        return SimpleNamespace(
            id=data["source_id"],
            user=user,
            amount=Decimal(data["amount"]),
            description=data.get("description"),
            from_account=from_account,
            to_account=to_account,
        )

    @staticmethod
    def _repayment_like(data):
        loan = Loan.objects.get(pk=data["loan_id"])
        from_account = Account.objects.filter(pk=data.get("from_account_id")).first() if data.get("from_account_id") else None
        return SimpleNamespace(
            id=data["source_id"],
            loan=loan,
            amount=Decimal(data["amount"]),
            principal_portion=Decimal(data["principal_portion"]),
            interest_portion=Decimal(data["interest_portion"]),
            from_account=from_account,
        )

    @staticmethod
    def _disbursement_like(data):
        loan = Loan.objects.get(pk=data["loan_id"])
        account = Account.objects.filter(pk=data.get("account_id")).first() if data.get("account_id") else None
        return SimpleNamespace(id=data["source_id"], loan=loan, amount=Decimal(data["amount"]), account=account)

    @staticmethod
    def _goal_contribution_like(data):
        goal = SavingsGoal.objects.get(pk=data["goal_id"])
        account = Account.objects.filter(pk=data.get("account_id")).first() if data.get("account_id") else None
        return SimpleNamespace(
            id=data["source_id"],
            goal=goal,
            account=account,
            amount=Decimal(data["amount"]),
        )

    @classmethod
    def retry_shadow_failure(cls, failure):
        payload = failure.payload or {}
        handler = payload.get("handler")
        version_token = payload.get("version_token")

        if not handler or not version_token:
            raise ValidationError("Invalid retry payload.")

        if handler == "expense_create":
            expense = cls._expense_like(payload["expense"])
            cls.shadow_post_expense_create(expense=expense, version_token=version_token)
            return
        if handler == "expense_update":
            expense = cls._expense_like(payload["expense"])
            previous = cls._expense_like(payload["previous_expense"])
            cls.shadow_post_expense_update(expense=expense, previous_expense=previous, version_token=version_token)
            return
        if handler == "expense_delete":
            expense = cls._expense_like(payload["expense"])
            cls.shadow_post_expense_delete(expense=expense, version_token=version_token)
            return

        if handler == "income_create":
            income = cls._income_like(payload["income"])
            cls.shadow_post_income_create(income=income, version_token=version_token)
            return
        if handler == "income_update":
            income = cls._income_like(payload["income"])
            previous = cls._income_like(payload["previous_income"])
            cls.shadow_post_income_update(income=income, previous_income=previous, version_token=version_token)
            return
        if handler == "income_delete":
            income = cls._income_like(payload["income"])
            cls.shadow_post_income_delete(income=income, version_token=version_token)
            return

        if handler == "transfer_create":
            transfer = cls._transfer_like(payload["transfer"])
            cls.shadow_post_transfer_create(transfer=transfer, version_token=version_token)
            return
        if handler == "transfer_update":
            transfer = cls._transfer_like(payload["transfer"])
            previous = cls._transfer_like(payload["previous_transfer"])
            cls.shadow_post_transfer_update(transfer=transfer, previous_transfer=previous, version_token=version_token)
            return
        if handler == "transfer_delete":
            transfer = cls._transfer_like(payload["transfer"])
            cls.shadow_post_transfer_delete(transfer=transfer, version_token=version_token)
            return

        if handler == "loan_repayment_create":
            repayment = cls._repayment_like(payload["loan_repayment"])
            cls.shadow_post_loan_repayment_create(repayment=repayment, version_token=version_token)
            return
        if handler == "loan_repayment_update":
            repayment = cls._repayment_like(payload["loan_repayment"])
            previous = cls._repayment_like(payload["previous_loan_repayment"])
            cls.shadow_post_loan_repayment_update(repayment=repayment, previous_repayment=previous, version_token=version_token)
            return
        if handler == "loan_repayment_delete":
            repayment = cls._repayment_like(payload["loan_repayment"])
            cls.shadow_post_loan_repayment_delete(repayment=repayment, version_token=version_token)
            return

        if handler == "loan_disbursement_create":
            cls.shadow_post_loan_disbursement_create(
                disbursement=cls._disbursement_like(payload["loan_disbursement"]), version_token=version_token)
            return
        if handler == "loan_disbursement_delete":
            cls.shadow_post_loan_disbursement_delete(
                disbursement=cls._disbursement_like(payload["loan_disbursement"]), version_token=version_token)
            return

        if handler == "goal_contribution_create":
            contribution = cls._goal_contribution_like(payload["goal_contribution"])
            cls.shadow_post_goal_contribution_create(contribution=contribution, version_token=version_token)
            return
        if handler == "goal_contribution_update":
            contribution = cls._goal_contribution_like(payload["goal_contribution"])
            previous = cls._goal_contribution_like(payload["previous_goal_contribution"])
            cls.shadow_post_goal_contribution_update(
                contribution=contribution,
                previous_contribution=previous,
                version_token=version_token,
            )
            return
        if handler == "goal_contribution_delete":
            contribution = cls._goal_contribution_like(payload["goal_contribution"])
            cls.shadow_post_goal_contribution_delete(contribution=contribution, version_token=version_token)
            return


        if handler == "capital_event_create":
            event = cls._capital_event_like(payload["capital_event"])
            cls.shadow_post_capital_event_create(event=event, version_token=version_token)
            return
        if handler == "capital_event_update":
            event = cls._capital_event_like(payload["capital_event"])
            previous = cls._capital_event_like(payload.get("previous_capital_event") or payload["capital_event"])
            cls.shadow_post_capital_event_update(event=event, previous_event=previous, version_token=version_token)
            return
        if handler == "capital_event_delete":
            event = cls._capital_event_like(payload["capital_event"])
            cls.shadow_post_capital_event_delete(event=event, version_token=version_token)
            return

        raise ValidationError(f"Unsupported retry handler: {handler}")

    @classmethod
    def process_failure(cls, failure):
        failure.status = "RETRYING"
        failure.attempts += 1
        failure.last_attempt_at = timezone.now()
        failure.save(update_fields=["status", "attempts", "last_attempt_at", "updated_at"])

        try:
            cls.retry_shadow_failure(failure)
            failure.status = "RESOLVED"
            failure.resolved_at = timezone.now()
            failure.error_message = ""
            failure.save(update_fields=["status", "resolved_at", "error_message", "updated_at"])
        except Exception as exc:
            failure.error_message = str(exc)
            if failure.attempts >= failure.max_attempts:
                failure.status = "FAILED"
                failure.next_retry_at = None
            else:
                failure.status = "PENDING"
                backoff_minutes = min(60, 2 ** (failure.attempts - 1))
                failure.next_retry_at = timezone.now() + timedelta(minutes=backoff_minutes)
            failure.save(update_fields=["status", "error_message", "next_retry_at", "updated_at"])
            raise

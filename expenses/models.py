from __future__ import annotations

import logging
import os
import uuid
from datetime import date, timedelta
from decimal import Decimal

import sentry_sdk
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.contrib.auth.models import User
from django.contrib.postgres.indexes import GinIndex
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from finance_tracker.plans import get_limit

from .colours import CHOICES as COLOUR_CHOICES, FOREST
from .utils import get_exchange_rate

CURRENCY_CHOICES = [
    ('₹', _('Indian Rupee (₹)')),
    ('$', _('US Dollar ($)')),
    ('€', _('Euro (€)')),
    ('£', _('Pound Sterling (£)')),
    ('¥', _('Japanese Yen (¥)')),
    ('A$', _('Australian Dollar (A$)')),
    ('C$', _('Canadian Dollar (C$)')),
    ('CHF', _('Swiss Franc (CHF)')),
    ('元', _('Chinese Yuan (元)')),
    ('₩', _('South Korean Won (₩)')),
]

CAPITAL_SUBTYPE_CHOICES = [
    ('loan_down_payment', _('Loan Down Payment')),
    ('loan_prepayment', _('Loan Prepayment')),
    ('large_purchase', _('Large Purchase')),
    ('medical_lump_sum', _('Medical Lump Sum')),
    ('gift_given', _('Gift Given')),
    ('gift_received', _('Gift Received')),
    ('investment_lump_sum', _('Investment Lump Sum')),
    ('investment_loss', _('Investment loss')),     # made by selling a holding for less than it cost; not chosen by hand
    ('other', _('Other')),
]

from .capital_kinds import CAPITAL_INFLOW_SUBTYPES, LOAN_PAYDOWN_SUBTYPES, capital_account_sign  # noqa: E402,F401  (re-exported)


logger = logging.getLogger(__name__)


def _build_ledger_version(instance, action):
    action_prefix = (action or 'OP').upper()
    updated_at = getattr(instance, 'updated_at', None)
    created_at = getattr(instance, 'created_at', None)
    if action_prefix == 'CREATE':
        ts = updated_at or created_at or timezone.now()
    else:
        # For models without updated_at, use current time for mutable operations
        # so idempotency keys don't collide across multiple updates/deletes.
        ts = updated_at or timezone.now()
    return f"{action_prefix}-{int(ts.timestamp() * 1000000)}"


def _run_ledger_shadow(posting_fn, source_type=None, source_id=None, action=None, payload=None):
    if not getattr(settings, 'LEDGER_WRITE_ENABLED', False):
        return
    try:
        posting_fn()
    except Exception as exc:
        error_code = getattr(exc, 'code', 'UNKNOWN_LEDGER_ERR')
        with sentry_sdk.push_scope() as scope:
            scope.set_tag("error_code", error_code)
            logger.exception('Ledger shadow posting failed.')
            
        LedgerPostingFailure.objects.create(
            source_type=source_type or 'ADJUSTMENT',
            source_id=source_id or 0,
            action=action or 'UNKNOWN',
            payload=payload or {},
            error_message=str(exc),
            status='PENDING',
            next_retry_at=timezone.now(),
        )
        if getattr(settings, 'LEDGER_ENFORCE_BALANCED_WRITE', False):
            raise ValidationError(_('Unable to save transaction right now. Please try again.'))


def _undo_amount(source_type, source_id, account, *, inflow, fallback):
    """The amount (in the account's currency, positive) a transaction put into or took out of ``account``.

    Read from the ledger so that editing or deleting a foreign-currency transaction returns exactly what it
    moved, whatever the exchange rate is now. ``fallback`` (the amount converted at today's rate) is used when
    the ledger has no record of it."""
    from .ledger_read_service import LedgerReadService

    try:
        effect = LedgerReadService.recorded_effect_on_account(source_type, source_id, account)
    except Exception:
        return fallback
    if effect is None:
        return fallback
    amount = effect if inflow else -effect
    return amount if amount > 0 else fallback


def _already_deleted(entry):
    """True when another request deleted this entry while this one waited for its account (a double tap, a request
    sent twice). Asked once the account is locked: giving the money back a second time would make the balance wrong."""
    still_there = type(entry)._base_manager.filter(pk=entry.pk)
    if any(field.name == 'is_deleted' for field in entry._meta.fields):
        still_there = still_there.filter(is_deleted=False)
    return not still_there.exists()


def still_there(entry):
    """Locks the entry and says whether it is still there, before it is turned into something else or taken back. Of two requests
    that arrive together the second waits here, and finds it gone. Inside a transaction."""
    return type(entry).objects.select_related(None).select_for_update().filter(pk=entry.pk).exists()


def _ledger_inputs_unchanged(old, new):
    """True when an edit changes nothing the ledger records (amounts, currency, accounts, the category or
    source the entry is filed under). Such an edit (a new description, date or note) must neither
    repost the entry nor re-value what the account was charged at today's exchange rate."""
    return all(getattr(old, f) == getattr(new, f) for f in new.LEDGER_FIELDS)


class SoftDeleteManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)

class FinanceBaseManager(models.Manager):
    def get_monthly_summary(self, user, year, month):
        return self.filter(
            user=user, 
            date__year=year, 
            date__month=month
        ).aggregate(
            total=models.Sum('base_amount'),
            count=models.Count('id')
        )

class ExpenseManager(FinanceBaseManager):
    def get_queryset(self):
        return super().get_queryset().select_related('account')

    def get_monthly_summary(self, user, year, month):
        # what the expenses really cost: the amount less anything refunded against them
        return self.filter(
            user=user,
            date__year=year,
            date__month=month
        ).aggregate(
            total=models.Sum(models.F('base_amount') - models.F('refunded_base')),
            count=models.Count('id')
        )

    def get_category_breakdown(self, user, year, month):
        return self.filter(
            user=user, 
            date__year=year, 
            date__month=month
        ).values('category').annotate(
            total=models.Sum(models.F('base_amount') - models.F('refunded_base'))
        ).order_by('-total')

class IncomeManager(FinanceBaseManager):
    def get_queryset(self):
        return super().get_queryset().select_related('account')


class TransferManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related('from_account', 'to_account')


class GoalContributionManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related('goal', 'account')


class Account(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    # Grouped account types — imported from account_types.py (single source of truth).
    # Legacy codes (CASH, BANK, CREDIT_CARD, INVESTMENT, FIXED_DEPOSIT, OTHER) are
    # retained in the 'Legacy' group so existing rows validate and forms keep working.
    from .account_types import (
        ACCOUNT_TYPES,  # noqa: E402 (class-level import is intentional)
    )

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='accounts')
    name = models.CharField(max_length=100, verbose_name=_('Account Name'))
    # max_length widened from 20 → 32 (longest new code is 15 chars; safe Postgres metadata-only alter)
    account_type = models.CharField(
        max_length=32,
        choices=ACCOUNT_TYPES,
        default='SAVINGS_ACCOUNT',
        verbose_name=_('Account Type'),
    )
    balance = models.DecimalField(
        max_digits=15, decimal_places=2, default=Decimal('0.00'),
        verbose_name=_('Current Balance'),
    )
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default='₹', verbose_name=_('Currency'))

    is_active = models.BooleanField(default=True)
    # The day it was closed (see account_closing.py). Empty for an open account, and for one removed before this existed that never
    # had an entry. What the balance was corrected by on closing is kept, so its past balances and a reopening can leave it out.
    closed_on = models.DateField(null=True, blank=True, verbose_name=_('Closed on'))
    closing_correction = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    is_pinned = models.BooleanField(default=False, verbose_name=_('Is Pinned'))
    include_in_available_cash = models.BooleanField(
        default=True, verbose_name=_('Count in available cash'),
        help_text=_('Turn off for a cash or bank account you keep apart from everyday spending (an investment pot, an emergency fund).'))

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # ── Optional FK links for LOAN_OUTSTANDING / PHYSICAL_VALUATION / INSURANCE_SURRENDER ──
    # Nullable by default → falls back to ledger balance, so existing accounts are unaffected.
    linked_loan = models.ForeignKey(
        'Loan',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='linked_accounts',
        verbose_name=_('Linked Loan'),
        help_text=_('Link to a Loan record for LOAN_OUTSTANDING valuation strategy.'),
    )
    linked_physical_asset = models.ForeignKey(
        'PhysicalAsset',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='linked_accounts',
        verbose_name=_('Linked Physical Asset'),
        help_text=_('Link to a PhysicalAsset for PHYSICAL_VALUATION / INSURANCE_SURRENDER strategy.'),
    )

    # ── Optional DEPOSIT accrual fields (all nullable) ───────────────────────────────────────
    # When set, the DEPOSIT strategy computes principal*(1+r)^t-style accrual.
    # When unset (default), DEPOSIT == ledger balance (fully backward compatible).
    COMPOUNDING_CHOICES = [
        ('SIMPLE', _('Simple Interest')),
        ('QUARTERLY', _('Quarterly Compounding')),
        ('MONTHLY', _('Monthly Compounding')),
        ('ANNUAL', _('Annual Compounding')),
    ]
    deposit_principal = models.DecimalField(
        max_digits=15, decimal_places=2,
        null=True, blank=True,
        verbose_name=_('Deposit Principal'),
    )
    deposit_rate = models.DecimalField(
        max_digits=7, decimal_places=4,
        null=True, blank=True,
        verbose_name=_('Annual Interest Rate (%)'),
    )
    deposit_start_date = models.DateField(
        null=True, blank=True,
        verbose_name=_('Deposit Start Date'),
    )
    deposit_compounding = models.CharField(
        max_length=10,
        choices=COMPOUNDING_CHOICES,
        null=True, blank=True,
        verbose_name=_('Compounding Frequency'),
    )
    deposit_maturity_date = models.DateField(
        null=True, blank=True,
        verbose_name=_('Deposit Maturity Date'),
    )
    # How often a fixed deposit pays its interest out to another account. Empty (the default) means the interest is
    # added to the deposit and paid at maturity. A deposit that pays out stays worth its principal.
    PAYOUT_CHOICES = [
        ('MONTHLY', _('Every month')),
        ('QUARTERLY', _('Every 3 months')),
        ('ANNUAL', _('Every year')),
    ]
    deposit_payout = models.CharField(
        max_length=10,
        choices=PAYOUT_CHOICES,
        null=True, blank=True,
        verbose_name=_('Interest Payout'),
    )
    show_accrued_balance = models.BooleanField(
        default=True,
        verbose_name=_('Show Accrued Balance'),
        help_text=_('If enabled, the dashboard and account lists will display the projected accrued balance instead of the ledger balance.')
    )
    rd_installment_amount = models.DecimalField(
        max_digits=15, decimal_places=2,
        null=True, blank=True,
        verbose_name=_('RD Installment Amount'),
    )
    rd_installment_day = models.PositiveIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(28)],
        verbose_name=_('RD Installment Day'),
    )
    deposit_closed_date = models.DateField(
        null=True, blank=True,
        verbose_name=_('Deposit Closed Date'),
    )
    record_maturity_income = models.BooleanField(
        default=False,
        verbose_name=_('Record Interest Earned as Income'),
        help_text=_('If enabled, accrued interest is recorded as Income under Investment Returns.')
    )
    credit_limit = models.DecimalField(
        max_digits=15, decimal_places=2,
        null=True, blank=True,
        verbose_name=_('Credit Limit'),
    )
    # Cards that use one limit between them have the same group, and own_limit says this one does not (see shared_limits.py)
    limit_group = models.UUIDField(null=True, blank=True, editable=False, db_index=True)
    # (the default is in the database too: the version of the app before this one adds accounts without naming the column)
    own_limit = models.BooleanField(default=False, db_default=False, editable=False)
    credit_card_billing_day = models.PositiveIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        verbose_name=_('Credit Card Billing Day'),
    )
    credit_card_due_day = models.PositiveIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        verbose_name=_('Credit Card Payment Due Day'),
    )

    def get_account_type_display(self) -> str:
        if self.account_type == 'CREDIT_CARD':
            return 'Credit Card'
        return self._get_FIELD_display(self._meta.get_field('account_type'))

    @property
    def account_type_display(self) -> str:
        return self.get_account_type_display()

    @property
    def next_billing_date(self) -> date | None:
        from .account_types import STRATEGY, strategy_for
        from .utils import get_safe_date

        if self.credit_card_billing_day is None:
            return None
        if strategy_for(self.account_type) != STRATEGY.REVOLVING_CREDIT:
            return None

        today = timezone.localdate()
        target_date = get_safe_date(today.year, today.month, self.credit_card_billing_day)
        if target_date < today:
            if today.month == 12:
                target_date = get_safe_date(today.year + 1, 1, self.credit_card_billing_day)
            else:
                target_date = get_safe_date(today.year, today.month + 1, self.credit_card_billing_day)
        return target_date

    @property
    def counts_as_available_cash(self) -> bool:
        """Whether this account's balance is part of "available cash": an active cash or bank account not set aside."""
        from .account_types import available_cash_codes
        return bool(self.is_active and self.include_in_available_cash and self.account_type in available_cash_codes())

    @property
    def is_set_aside(self) -> bool:
        """A cash or bank account the person has kept out of available cash."""
        from .account_types import available_cash_codes
        return self.account_type in available_cash_codes() and not self.include_in_available_cash

    @property
    def has_credit_limit(self) -> bool:
        return self.credit_limit is not None and self.credit_limit > Decimal('0.00')

    @property
    def used_credit(self) -> Decimal:
        """What is owed on this card, never less than zero."""
        bal = getattr(self, 'display_balance', self.balance)
        if bal is None:
            return Decimal('0.00')
        try:
            # What is owed is a negative balance. A positive one is credit in the holder's favour (an overpayment or
            # refund), which uses none of the limit.
            return max(Decimal('0.00'), -Decimal(str(bal)))
        except Exception:
            return Decimal('0.00')

    @property
    def limit_mates(self) -> list:
        """The other cards that share this one's limit."""
        if not self.limit_group:
            return []
        if '_limit_mates' not in self.__dict__:
            from .shared_limits import attach
            attach([self])
        return self._limit_mates

    @property
    def limit_used(self) -> Decimal:
        """How much of the limit is in use: what is owed on this card and on those that share the limit. (A card in credit does
        not make room for the others.)"""
        return self._limit_used if self.limit_mates else self.used_credit

    @property
    def available_credit(self) -> Decimal:
        """Remaining available credit limit."""
        if not self.has_credit_limit:
            return Decimal('0.00')
        return max(Decimal('0.00'), Decimal(str(self.credit_limit)) - self.limit_used)

    @property
    def credit_utilization_pct(self) -> Decimal:
        """Credit limit utilization percentage (0-100+)."""
        if not self.has_credit_limit or not self.credit_limit:
            return Decimal('0.0')
        try:
            used = self.limit_used
            pct = (used / Decimal(str(self.credit_limit))) * Decimal('100')
            return pct.quantize(Decimal('0.1'))
        except Exception:
            return Decimal('0.0')

    @property
    def is_deposit_type(self) -> bool:
        return self.account_type in {'FD', 'RD', 'FIXED_DEPOSIT', 'SCSS', 'NSC', 'KVP'}

    @property
    def days_to_maturity(self) -> int | None:
        """Days until a deposit matures (negative once it has), or None when it has no maturity date or is closed."""
        if not self.is_deposit_type or not self.deposit_maturity_date or self.deposit_closed_date:
            return None
        return (self.deposit_maturity_date - timezone.localdate()).days

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'name'],
                condition=models.Q(is_active=True),
                name='unique_account_per_user'
            ),
        ]
        indexes = [
            models.Index(fields=['user', 'account_type', 'is_active'], name='acc_user_type_active_idx'),
        ]

    def save(self, *args, **kwargs):
        left = self.limit_group if not self.is_active or self.account_type != 'CREDIT_CARD' else None
        if left:                    # (closed, or not a card any more: the others keep the limit)
            self.limit_group = None
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = {*kwargs['update_fields'], 'limit_group'}
        super().save(*args, **kwargs)
        if left:
            from .shared_limits import tidy
            tidy(left)
        if not self.is_active and self.linked_physical_asset_id:
            if self.linked_physical_asset.is_active:
                from .activity import quiet
                self.linked_physical_asset.is_active = False
                with quiet():           # (the account's own line says it)
                    self.linked_physical_asset.save(update_fields=['is_active'])

    def delete(self, *args, **kwargs):
        from .account_closing import closed_accounts_may_change
        with transaction.atomic(), closed_accounts_may_change():        # (its entries go with it)
            for expense in self.expenses.all():
                expense.delete()
            for income in self.incomes.all():
                income.delete()
            for transfer in self.transfers_out.all():
                transfer.delete()
            for transfer in self.transfers_in.all():
                transfer.delete()
            for contribution in self.goal_contributions.all():
                contribution.delete()
            for repayment in self.loan_repayments.all():
                repayment.delete()
            super().delete(*args, **kwargs)
            if self.limit_group:
                from .shared_limits import tidy
                tidy(self.limit_group)

    @property
    def formatted_balance(self) -> str:
        from .utils import format_indian_number
        if str(self.currency).upper() in ['INR', '₹']:
            return format_indian_number(self.balance)
        return f"{float(self.balance):,.2f}"

    def __str__(self):
        return f"{self.name} ({self.currency}{self.formatted_balance})"


class LedgerAccount(models.Model):
    ACCOUNT_TYPE_CHOICES = [
        ('ASSET', _('Asset')),
        ('LIABILITY', _('Liability')),
        ('INCOME', _('Income')),
        ('EXPENSE', _('Expense')),
        ('EQUITY', _('Equity')),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='ledger_accounts',
    )
    code = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=150)
    account_type = models.CharField(max_length=20, choices=ACCOUNT_TYPE_CHOICES)
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, null=True, blank=True)
    cached_balance = models.DecimalField(
        max_digits=15, decimal_places=2, null=True, blank=True,
        verbose_name=_('Cached Balance'),
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['user', 'account_type']),
            models.Index(fields=['is_active']),
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"


class JournalEntry(models.Model):
    SOURCE_TYPE_CHOICES = [
        ('EXPENSE', _('Expense')),
        ('INCOME', _('Income')),
        ('TRANSFER', _('Transfer')),
        ('LOAN_REPAYMENT', _('Loan Repayment')),
        ('LOAN_DISBURSEMENT', _('Loan received')),
        ('GOAL_CONTRIBUTION', _('Goal Contribution')),
        ('ADJUSTMENT', _('Adjustment')),
        ('CAPITAL_EVENT', _('Big purchase')),
    ]
    STATUS_CHOICES = [
        ('POSTED', _('Posted')),
        ('REVERSED', _('Reversed')),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='journal_entries')
    posted_at = models.DateTimeField(default=timezone.now)
    source_type = models.CharField(max_length=30, choices=SOURCE_TYPE_CHOICES)
    source_id = models.BigIntegerField()
    idempotency_key = models.CharField(max_length=255, unique=True)
    description = models.TextField(blank=True, null=True)
    metadata = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='POSTED')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['user', 'posted_at']),
            models.Index(fields=['source_type', 'source_id']),
            models.Index(fields=['status']),
            models.Index(fields=['user', 'source_type', 'status']),
            GinIndex(fields=['metadata'], name='journalentry_metadata_gin'),
        ]

    def __str__(self):
        return f"{self.source_type}:{self.source_id} ({self.status})"


class JournalLine(models.Model):
    DIRECTION_CHOICES = [
        ('DEBIT', _('Debit')),
        ('CREDIT', _('Credit')),
    ]

    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name='lines')
    ledger_account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name='journal_lines')
    direction = models.CharField(max_length=10, choices=DIRECTION_CHOICES)
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES)
    fx_rate_to_base = models.DecimalField(max_digits=15, decimal_places=6, default=Decimal('1.0'))
    base_amount = models.DecimalField(max_digits=15, decimal_places=2)
    account_ref = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='journal_lines',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['ledger_account', 'journal_entry']),
            models.Index(fields=['account_ref']),
        ]

    def __str__(self):
        return f"{self.direction} {self.amount} {self.currency}"


class LedgerPostingFailure(models.Model):
    STATUS_CHOICES = [
        ('PENDING', _('Pending')),
        ('RETRYING', _('Retrying')),
        ('RESOLVED', _('Resolved')),
        ('FAILED', _('Failed')),
    ]

    source_type = models.CharField(max_length=30, choices=JournalEntry.SOURCE_TYPE_CHOICES)
    source_id = models.BigIntegerField()
    action = models.CharField(max_length=30)
    payload = models.JSONField(default=dict, blank=True)
    error_message = models.TextField()
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=5)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING')
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['status', 'next_retry_at']),
            models.Index(fields=['source_type', 'source_id']),
        ]

    def __str__(self):
        return f"{self.source_type}:{self.source_id} {self.action} ({self.status})"


class LedgerReconciliationReport(models.Model):
    STATUS_CHOICES = [
        ('MATCH', _('Match')),
        ('DRIFT', _('Drift')),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='ledger_reconciliation_reports')
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='ledger_reconciliation_reports')
    as_of_date = models.DateField()
    account_balance = models.DecimalField(max_digits=15, decimal_places=2)
    ledger_balance = models.DecimalField(max_digits=15, decimal_places=2)
    drift_amount = models.DecimalField(max_digits=15, decimal_places=2)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['user', 'as_of_date']),
            models.Index(fields=['account', 'as_of_date']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"{self.user_id}:{self.account_id}:{self.as_of_date} ({self.status})"

class Household(models.Model):
    """A family that shares part of its finances (docs/FAMILY_SHARING.md). Members each keep their own account."""

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=100, default='Our family', verbose_name=_('Family name'))
    # PROTECT, not CASCADE: deleting an owner must never silently end everyone else's family. The account
    # deletion flow hands the family on first (households.leave); anything else is refused.
    owner = models.ForeignKey(User, on_delete=models.PROTECT, related_name='owned_households')
    # Bumped whenever a share, a member or a plan changes, so cached family totals are never read stale
    cache_version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.owner_id})"


class HouseholdMember(models.Model):
    """One person in a household. A user belongs to at most one household (the one-to-one enforces it)."""

    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name='members')
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='household_membership')
    joined_at = models.DateTimeField(default=timezone.now)
    # Off by default: when this member shares something new, tell the other members in the app
    notify_new_shares = models.BooleanField(default=False)
    # Gentle notes on the family inventory: on by default, and each person can switch them off for themselves
    gentle_notes = models.BooleanField(default=True)

    class Meta:
        ordering = ['joined_at', 'id']

    def __str__(self):
        return f"{self.user_id} in {self.household_id}"


class FamilyShare(models.Model):
    """One account its owner has chosen to show to their household. No row means private.

    Family members only ever see a fixed set of fields of a shared account (expenses/family/summary.py), and the
    ``alias`` is what they see as its name, so a personal account name never has to be revealed.
    """

    AMOUNTS, LIST_ONLY = 'AMOUNTS', 'LIST'
    LEVEL_CHOICES = [
        (AMOUNTS, _('Show amounts')),
        (LIST_ONLY, _('List only')),
    ]

    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name='shares')
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='family_shares')
    account = models.OneToOneField(Account, on_delete=models.CASCADE, related_name='family_share')
    level = models.CharField(max_length=8, choices=LEVEL_CHOICES, default=AMOUNTS)
    alias = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    # When the family first got to see amounts for this account; the shared history never reaches back before it
    amounts_since = models.DateTimeField(default=timezone.now)
    # What the account was worth (negative if owed) on that day: the first point of the shared history, so the line
    # exists from day one instead of after the first month-end. Null for shares made before this was recorded.
    amounts_start_value = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at', 'id']
        indexes = [models.Index(fields=['household', 'owner'], name='famshare_household_owner_idx')]

    def __str__(self):
        return f"{self.owner_id} shares account {self.account_id} ({self.level})"


class GentleNoteDismissal(models.Model):
    """A gentle note one person has dismissed. The key says what the note was about, so the same note stays away
    and a note about something new can still appear."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='gentle_note_dismissals')
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name='note_dismissals')
    key = models.CharField(max_length=120)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'key'], name='unique_gentle_note_dismissal')]

    def __str__(self):
        return f"{self.user_id} dismissed {self.key}"


class EmergencySheet(models.Model):
    """What someone wants their family to find if something happens to them: which accounts and policies exist,
    who the nominee is, where documents are. Never account numbers or passwords. Independent of any plan: it
    must still open when a subscription has lapsed."""

    REQUEST, ALWAYS = 'REQUEST', 'ALWAYS'
    MODE_CHOICES = [
        (REQUEST, _('On request, with a delay')),
        (ALWAYS, _('Always visible to them')),
    ]

    owner = models.OneToOneField(User, on_delete=models.CASCADE, related_name='emergency_sheet')
    mode = models.CharField(max_length=8, choices=MODE_CHOICES, default=REQUEST)
    documents_note = models.TextField(blank=True, max_length=1000)
    contacts_note = models.TextField(blank=True, max_length=1000)
    # How long access given by a request lasts (None: until the owner withdraws it); not used in the always mode
    access_days = models.PositiveSmallIntegerField(null=True, blank=True)
    # Show the nicknames the owner uses for family sharing instead of the real account names
    use_nicknames = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Emergency sheet of {self.owner_id} ({self.mode})"


class EmergencySheetItem(models.Model):
    """An account on the sheet (no row, no mention) and who is the nominee for it."""

    sheet = models.ForeignKey(EmergencySheet, on_delete=models.CASCADE, related_name='items')
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='emergency_items')
    nominee = models.CharField(max_length=100, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['sheet', 'account'], name='unique_emergency_sheet_account')]

    def __str__(self):
        return f"{self.account_id} on sheet {self.sheet_id}"


class EmergencyAllowed(models.Model):
    """A person who may ask for (or, in the always-visible mode, open) a sheet."""

    sheet = models.ForeignKey(EmergencySheet, on_delete=models.CASCADE, related_name='allowed')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='emergency_allowed')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['sheet', 'user'], name='unique_emergency_allowed')]

    def __str__(self):
        return f"{self.user_id} may ask for sheet {self.sheet_id}"


class EmergencyRequest(models.Model):
    """A request for a sheet. If the owner does not answer by ``release_at`` the requester gets it."""

    PENDING, APPROVED, DENIED, CANCELLED = 'PENDING', 'APPROVED', 'DENIED', 'CANCELLED'
    STATUS_CHOICES = [(PENDING, 'Pending'), (APPROVED, 'Approved'), (DENIED, 'Denied'), (CANCELLED, 'Cancelled')]

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    sheet = models.ForeignKey(EmergencySheet, on_delete=models.CASCADE, related_name='requests')
    requester = models.ForeignKey(User, on_delete=models.CASCADE, related_name='emergency_requests')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    created_at = models.DateTimeField(default=timezone.now)
    release_at = models.DateTimeField()
    decided_at = models.DateTimeField(null=True, blank=True)
    release_noted = models.BooleanField(default=False)     # the owner was told that the delay ran out
    expires_at = models.DateTimeField(null=True, blank=True)   # when the access this request gives ends (None: never)
    expiry_noted = models.BooleanField(default=False)      # the owner was told that access is about to end

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['sheet', 'requester', 'status'], name='emreq_sheet_req_status_idx')]

    def __str__(self):
        return f"{self.requester_id} asked for sheet {self.sheet_id} ({self.status})"


class FamilyShareEvent(models.Model):
    """What an owner shared, changed or stopped sharing, for the owner's own "Sharing activity" list."""

    SHARED, CHANGED, STOPPED = 'SHARED', 'CHANGED', 'STOPPED'
    KIND_CHOICES = [(SHARED, 'Shared'), (CHANGED, 'Changed'), (STOPPED, 'Stopped')]

    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='family_share_events')
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    item_name = models.CharField(max_length=100)
    level = models.CharField(max_length=8, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f"{self.owner_id} {self.kind} {self.item_name}"


class HouseholdInvitation(models.Model):
    """A single-use invitation link. Only a hash of the token is stored, so a link cannot be read back."""

    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name='invitations')
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    email = models.EmailField(blank=True)
    token_hash = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='household_invitations_sent')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name='household_invitations_accepted')
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def is_open(self):
        return self.accepted_at is None and self.cancelled_at is None and self.expires_at > timezone.now()

    def __str__(self):
        return f"Invitation to {self.household_id} for {self.email or 'a link'}"


class AccountReconciliation(models.Model):
    """A user-submitted check of an account's balance against a bank statement."""

    STATUS_CHOICES = [
        ('MATCHED', _('Matched')),
        ('ADJUSTED', _('Adjusted')),
        ('OPEN', _('Left open')),
        ('ACCEPTED', _('Kept app balance')),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='account_reconciliations')
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='reconciliations')
    statement_date = models.DateField()
    statement_balance = models.DecimalField(max_digits=15, decimal_places=2)
    # What the app showed for the account on statement_date when the check was confirmed.
    app_balance = models.DecimalField(max_digits=15, decimal_places=2)
    difference = models.DecimalField(max_digits=15, decimal_places=2)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    adjustment_entry = models.ForeignKey(
        'JournalEntry', null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-statement_date', '-created_at']
        indexes = [
            models.Index(fields=['account', '-statement_date'], name='acc_recon_acct_date_idx'),
        ]

    def __str__(self):
        return f"{self.account_id}:{self.statement_date} ({self.status})"


class Expense(models.Model):
    LEDGER_FIELDS = ('amount', 'currency', 'account_id', 'category')
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    date = models.DateField(verbose_name=_('Date'))
    amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Amount'))
    description = models.TextField(verbose_name=_('Description'))
    category = models.CharField(max_length=255, verbose_name=_('Category'))
    category_fk = models.ForeignKey('Category', on_delete=models.SET_NULL, null=True, blank=True, related_name='expenses', verbose_name=_('Category FK'))
    client_dedup_key = models.CharField(max_length=255, null=True, blank=True, verbose_name=_('Client Deduplication Key'))

    PAYMENT_OPTIONS = [
        ('Cash', _('Cash')),
        ('Credit Card', _('Credit Card')),
        ('Debit Card', _('Debit Card')),
        ('UPI', _('UPI')),
        ('NetBanking', _('NetBanking')),
    ]
    payment_method = models.CharField(max_length=50, choices=PAYMENT_OPTIONS, default='Cash', verbose_name=_('Payment Method'))
    
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default='₹', verbose_name=_('Currency'))
    exchange_rate = models.DecimalField(max_digits=15, decimal_places=6, default=1.0, verbose_name=_('Exchange Rate'))
    base_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0.0, verbose_name=_('Amount in Base Currency'))
    # Money paid back against this expense (income entries linked to it), in base currency. Kept up to date by
    # Income (expenses/refunds.py); reports add up base_amount - refunded_base so the cost shown is the real one.
    refunded_base = models.DecimalField(max_digits=15, decimal_places=2, default=0, editable=False, verbose_name=_('Refunded (base currency)'))

    account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, related_name='expenses', verbose_name=_('Account'))
    linked_physical_asset = models.ForeignKey('PhysicalAsset', on_delete=models.SET_NULL, null=True, blank=True, related_name='expenses', verbose_name=_('Linked Physical Asset'))
    import_batch = models.ForeignKey('ImportBatch', on_delete=models.SET_NULL, null=True, blank=True, related_name='expenses', verbose_name=_('Import'))

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = ExpenseManager()
    active = SoftDeleteManager()

    @property
    def net_base_amount(self):
        """What this expense really cost (base currency): the amount less anything refunded against it."""
        return (self.base_amount or Decimal('0')) - (self.refunded_base or Decimal('0'))

    def save(self, *args, **kwargs):
        with transaction.atomic():
            old_instance = None
            kept_amount = None  # the amount already applied to the account, when this save leaves it unchanged
            # Handle balance reversal for updates
            if self.pk:
                old_instance = Expense.objects.select_related(None).select_for_update().get(pk=self.pk)
                if old_instance.user_id == self.user_id:
                    old_instance.user = self.user           # (not looked up again for the ledger)
                if old_instance.account_id:
                    old_account = Account.objects.select_for_update().get(pk=old_instance.account_id)
                    # Convert old amount to account currency for reversal
                    reversal_amount = old_instance.amount
                    if old_instance.currency != old_account.currency:
                        rate = get_exchange_rate(old_instance.currency, old_account.currency)
                        reversal_amount = (old_instance.amount * rate).quantize(Decimal('0.01'))
                    reversal_amount = _undo_amount('EXPENSE', old_instance.pk, old_account, inflow=False, fallback=reversal_amount)
                    kept_amount = reversal_amount

                    old_account.balance += reversal_amount
                    old_account.save(update_fields=['balance', 'updated_at'])
                    old_instance.account = old_account
                self._row_before = old_instance                     # (for account_closing.guard_save, which would look it up again)

            if old_instance is not None:
                self.refunded_base = old_instance.refunded_base    # owned by Income; never overwritten from a stale copy

            if getattr(self, 'category_fk', None):
                self.category = self.category_fk.name
            elif self.category:
                self.category = self.category.strip()
            
            # Multi-currency normalization
            base_currency = self.user.profile.currency
            if self.currency == base_currency:
                self.exchange_rate = Decimal('1.0')
                self.base_amount = self.amount
            else:
                self.exchange_rate = get_exchange_rate(self.currency, base_currency)
                self.base_amount = (self.amount * self.exchange_rate).quantize(Decimal('0.01'))
                
            super().save(*args, **kwargs)
            
            # Apply new balance
            if self.account:
                locked_account = Account.objects.select_for_update().get(pk=self.account_id)
                # Convert current amount to account currency
                apply_amount = self.amount
                if self.currency != locked_account.currency:
                    rate = get_exchange_rate(self.currency, locked_account.currency)
                    apply_amount = (self.amount * rate).quantize(Decimal('0.01'))
                
                if kept_amount is not None and _ledger_inputs_unchanged(old_instance, self):
                    apply_amount = kept_amount
                locked_account.balance -= apply_amount
                locked_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                if old_instance is not None and _ledger_inputs_unchanged(old_instance, self):
                    return None  # nothing the ledger records has changed

                version_token = _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE')
                if old_instance is None:
                    LedgerPostingService.shadow_post_expense_create(
                        expense=self,
                        version_token=version_token,
                    )
                else:
                    LedgerPostingService.shadow_post_expense_update(
                        expense=self,
                        previous_expense=old_instance,
                        version_token=version_token,
                    )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='EXPENSE',
                source_id=self.id,
                action='CREATE' if old_instance is None else 'UPDATE',
                payload={
                    'handler': 'expense_create' if old_instance is None else 'expense_update',
                    'version_token': _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE'),
                    'expense': {
                        'user_id': self.user_id,
                        'amount': str(self.amount),
                        'currency': self.currency,
                        'category': self.category,
                        'description': self.description,
                        'account_id': self.account_id,
                        'source_id': self.id,
                    },
                    'previous_expense': {
                        'user_id': old_instance.user_id,
                        'amount': str(old_instance.amount),
                        'currency': old_instance.currency,
                        'category': old_instance.category,
                        'description': old_instance.description,
                        'account_id': old_instance.account_id,
                        'source_id': old_instance.id,
                    } if old_instance else None,
                },
            )
            
            FinancialAuditLog.objects.create(
                user=self.user,
                model_name='Expense',
                object_id=self.id,
                object_uuid=self.uuid,
                action='CREATE' if old_instance is None else 'UPDATE',
                diff={
                    'before': {'amount': str(old_instance.amount), 'category': old_instance.category} if old_instance else None,
                    'after': {'amount': str(self.amount), 'category': self.category}
                }
            )

            from django.core.cache import cache
            cache.delete(f"filter_merchants:{self.user_id}")
            cache.delete(f"filter_categories:{self.user_id}")
            if old_instance and old_instance.user_id != self.user_id:
                cache.delete(f"filter_merchants:{old_instance.user_id}")
                cache.delete(f"filter_categories:{old_instance.user_id}")

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            if self.account:
                locked_account = Account.objects.select_for_update().get(pk=self.account_id)
                if _already_deleted(self):
                    return 0, {}
                # Convert to account currency for deletion reversal
                apply_amount = self.amount
                if self.currency != locked_account.currency:
                    rate = get_exchange_rate(self.currency, locked_account.currency)
                    apply_amount = (self.amount * rate).quantize(Decimal('0.01'))
                apply_amount = _undo_amount('EXPENSE', self.pk, locked_account, inflow=False, fallback=apply_amount)

                locked_account.balance += apply_amount
                locked_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                LedgerPostingService.shadow_post_expense_delete(
                    expense=self,
                    version_token=_build_ledger_version(self, 'DELETE'),
                )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='EXPENSE',
                source_id=self.id,
                action='DELETE',
                payload={
                    'handler': 'expense_delete',
                    'version_token': _build_ledger_version(self, 'DELETE'),
                    'expense': {
                        'user_id': self.user_id,
                        'amount': str(self.amount),
                        'currency': self.currency,
                        'category': self.category,
                        'description': self.description,
                        'account_id': self.account_id,
                        'source_id': self.id,
                    },
                },
            )
            
            if getattr(settings, 'SOFT_DELETE_ENABLED', False):
                self.is_deleted = True
                self.deleted_at = timezone.now()
                self.save(update_fields=['is_deleted', 'deleted_at'])
                
                FinancialAuditLog.objects.create(
                    user=self.user,
                    model_name='Expense',
                    object_id=self.id,
                    object_uuid=self.uuid,
                    action='DELETE',
                    diff={'deleted': True}
                )
            else:
                super().delete(*args, **kwargs)

            from django.core.cache import cache
            cache.delete(f"filter_merchants:{self.user_id}")
            cache.delete(f"filter_categories:{self.user_id}")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'client_dedup_key'], name='idx_expense_client_dedup', condition=models.Q(client_dedup_key__isnull=False)),
        ]
        indexes = [
            models.Index(fields=['user', 'category']),
            models.Index(fields=['user', 'payment_method']),
            models.Index(fields=['user', 'date']),
            models.Index(fields=['user', '-date'], name='expense_user_date_idx'),
            models.Index(fields=['user', 'account']),
            models.Index(fields=['linked_physical_asset']),
        ]

    def __str__(self):
        return f"{self.date} - {self.description} - {self.amount}"

_NOT_LOADED = object()


class Category(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    name = models.CharField(max_length=255, verbose_name=_('Category Name'))
    icon = models.CharField(max_length=50, default='bi-tag', verbose_name=_('Icon'))
    limit = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True, verbose_name=_('Monthly Limit'))
    is_interest_category = models.BooleanField(default=False, verbose_name=_('Is Interest Category'))

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        # a field that was not loaded (.only()/.defer()) has no original to compare with
        instance._orig_limit = instance.__dict__['limit'] if 'limit' in instance.__dict__ else _NOT_LOADED
        instance._orig_name = instance.__dict__.get('name')
        return instance

    def save(self, *args, **kwargs):
        if self.name:
            self.name = self.name.strip()
        is_new = self._state.adding
        super().save(*args, **kwargs)
        from django.core.cache import cache
        cache.delete(f"filter_categories:{self.user_id}")
        # `limit` is a legacy mirror: budget readers use expenses.budget_resolver. Keep the two in
        # step so every writer (forms, admin, demo data, tests) lands in the versioned tables.
        orig_name = getattr(self, '_orig_name', None)
        orig_limit = getattr(self, '_orig_limit', None)
        if not is_new and orig_name and orig_name.strip().lower() != self.name.lower():
            from .budget_writes import rename_category_history
            rename_category_history(self.user, orig_name, self.name, self)
        limit_changed = ('limit' in self.__dict__) if orig_limit is _NOT_LOADED else (self.limit != orig_limit)
        if is_new or limit_changed:
            from .budget_writes import sync_legacy_limit
            sync_legacy_limit(self)
        self._orig_limit, self._orig_name = self.__dict__.get('limit', _NOT_LOADED), self.name

    def delete(self, *args, **kwargs):
        user_id = self.user_id
        super().delete(*args, **kwargs)
        from django.core.cache import cache
        cache.delete(f"filter_categories:{user_id}")

    class Meta:
        verbose_name_plural = 'Categories'
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'name'],
                name='unique_category'
            )
        ]

    def __str__(self):
        return self.name


class BudgetLimitVersion(models.Model):
    """A recurring budget limit that applies from `effective_from` (a month's 1st) until a later
    version replaces it. `amount` NULL means "no limit from this month on".

    Rows are keyed by the normalised category name (spend is keyed by name too), so history
    survives a category being deleted; `category` is only a convenience link and is kept in sync
    on rename. Read through expenses.budget_resolver, never directly.
    """
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='budget_limit_versions')
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    category_name = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    effective_from = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'category_name', 'effective_from'],
                name='unique_budget_version',
            ),
            models.CheckConstraint(
                condition=models.Q(amount__isnull=True) | models.Q(amount__gte=0),
                name='budget_version_amount_gte_0',
            ),
        ]
        indexes = [
            models.Index(fields=['user', 'category_name', '-effective_from'], name='budget_ver_lookup_idx'),
        ]

    def __str__(self):
        return f"{self.category_name} from {self.effective_from}: {self.amount}"


class BudgetMonthOverride(models.Model):
    """A one-month budget limit that beats the recurring version for that month only.
    `amount` NULL means "no limit this month"."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='budget_month_overrides')
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    category_name = models.CharField(max_length=255)
    month = models.DateField()
    amount = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'category_name', 'month'],
                name='unique_budget_override',
            ),
            models.CheckConstraint(
                condition=models.Q(amount__isnull=True) | models.Q(amount__gte=0),
                name='budget_override_amount_gte_0',
            ),
        ]

    def __str__(self):
        return f"{self.category_name} for {self.month}: {self.amount}"


class BudgetSuggestionDismissal(models.Model):
    """A budget suggestion the user dismissed, so it is not shown again (`key` names the suggestion)."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='budget_suggestion_dismissals')
    key = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'key'], name='unique_budget_suggestion_dismissal'),
        ]

    KEEP_MONTHS = 3
    KEEP_MAX = 100

    def __str__(self):
        return f"{self.user_id}: {self.key}"

    @classmethod
    def prune(cls, user):
        """Keys name a month and only matter while that month is current, so drop old ones (and cap the
        total) to keep the table from growing for ever."""
        today = timezone.localdate()
        idx = today.year * 12 + today.month - 1 - cls.KEEP_MONTHS
        cutoff = f"{idx // 12}-{idx % 12 + 1:02d}"
        rows = cls.objects.filter(user=user)
        stale = [pk for pk, key in rows.values_list('pk', 'key') if key.rsplit(':', 1)[-1] < cutoff]
        if stale:
            cls.objects.filter(pk__in=stale).delete()
        extra = list(cls.objects.filter(user=user).order_by('-created_at', '-pk').values_list('pk', flat=True)[cls.KEEP_MAX:])
        if extra:
            cls.objects.filter(pk__in=extra).delete()


class NothingSpentDay(models.Model):
    """A day this person told us they spent nothing on. It fills the day like an entry does, and stops that day's reminder.

    A note about the day, not money: an expense added to the same day later simply counts instead."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='nothing_spent_days')
    date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'date'], name='unique_nothing_spent_day')]

    def __str__(self):
        return f'{self.user_id}: {self.date}'


class ExpenseKeywordHint(models.Model):
    """What a user usually picks for a merchant/keyword ("swiggy" -> Food, SBI, UPI).

    Written by the New Expense composer on every add, so a correction simply replaces the
    previous suggestion.  Read by the quick-add parser to fill fields the text did not name.
    """
    MAX_PER_USER = 300

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='expense_keyword_hints')
    keyword = models.CharField(max_length=60)
    category = models.CharField(max_length=255, blank=True, default='')
    account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    payment_method = models.CharField(max_length=50, blank=True, default='')
    use_count = models.PositiveIntegerField(default=1)
    last_used = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'keyword'], name='unique_expense_keyword_hint'),
        ]
        indexes = [
            models.Index(fields=['user', '-last_used'], name='kwhint_user_recent_idx'),
        ]

    def __str__(self):
        return f"{self.keyword} -> {self.category}"


class Income(models.Model):
    LEDGER_FIELDS = ('amount', 'currency', 'account_id', 'source')
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    SOURCE_TYPE_CHOICES = [
        ('Salary', _('Salary')),
        ('Freelance / Consulting', _('Freelance / Consulting')),
        ('Business', _('Business')),
        ('Investment Returns', _('Investment Returns')),
        ('Rental Income', _('Rental Income')),
        ('Cashback & Rewards', _('Cashback & Rewards')),
        ('Refund / Reimbursement', _('Refund / Reimbursement')),
        ('Other', _('Other')),
    ]

    INCOME_GROUP_TYPES = {
        'EARNED': ['Salary', 'Freelance / Consulting', 'Business'],
        'PASSIVE': ['Investment Returns', 'Rental Income'],
        'ONE_OFF': ['Cashback & Rewards', 'Refund / Reimbursement', 'Other'],
    }

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    date = models.DateField(verbose_name=_('Date'))
    amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Amount'))
    description = models.TextField(blank=True, null=True, verbose_name=_('Description'))
    source = models.CharField(max_length=255, verbose_name=_('Source')) # e.g. Salary, Freelance, Dividend
    source_type = models.CharField(
        max_length=50,
        choices=SOURCE_TYPE_CHOICES,
        default='Salary',
        verbose_name=_('Source Type')
    )
    source_fk = models.ForeignKey('Category', on_delete=models.SET_NULL, null=True, blank=True, related_name='incomes', verbose_name=_('Source FK'))
    client_dedup_key = models.CharField(max_length=255, null=True, blank=True, verbose_name=_('Client Deduplication Key'))
    
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default='₹', verbose_name=_('Currency'))
    exchange_rate = models.DecimalField(max_digits=15, decimal_places=6, default=1.0, verbose_name=_('Exchange Rate'))
    base_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0.0, verbose_name=_('Amount in Base Currency'))

    account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, related_name='incomes', verbose_name=_('Account'))
    import_batch = models.ForeignKey('ImportBatch', on_delete=models.SET_NULL, null=True, blank=True, related_name='incomes', verbose_name=_('Import'))

    # Optional: this money is paying back (part of) a capital event, e.g. friends settling a trip you paid for.
    # The account balance is credited as for any income, but in the reports the amount is taken off that
    # event instead of counting as income. Empty (every existing row) means an ordinary income entry.
    refund_for_capital_event = models.ForeignKey(
        'CapitalEvent', on_delete=models.SET_NULL, null=True, blank=True, related_name='refunds',
        verbose_name=_('Refund for'))
    # ...or an expense (a repaid group dinner). Only one of the two is ever set. The expense's own month, category and
    # budget then show what it really cost (Expense.refunded_base).
    refund_for_expense = models.ForeignKey(
        'Expense', on_delete=models.SET_NULL, null=True, blank=True, related_name='refunds',
        verbose_name=_('Refund for expense'))

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = IncomeManager()
    active = SoftDeleteManager()

    def save(self, *args, **kwargs):
        with transaction.atomic():
            old_instance = None
            kept_amount = None  # the amount already applied to the account, when this save leaves it unchanged
            # Handle balance reversal for updates
            if self.pk:
                old_instance = Income.objects.select_related(None).select_for_update().get(pk=self.pk)
                if old_instance.account_id:
                    old_account = Account.objects.select_for_update().get(pk=old_instance.account_id)
                    # Convert to account currency for reversal
                    reversal_amount = old_instance.amount
                    if old_instance.currency != old_account.currency:
                        rate = get_exchange_rate(old_instance.currency, old_account.currency)
                        reversal_amount = (old_instance.amount * rate).quantize(Decimal('0.01'))
                    
                    reversal_amount = _undo_amount('INCOME', old_instance.pk, old_account, inflow=True, fallback=reversal_amount)
                    kept_amount = reversal_amount
                    old_account.balance -= reversal_amount
                    old_account.save(update_fields=['balance', 'updated_at'])

            if not self.source:
                self.source = self.source_type or 'Salary'
            if getattr(self, 'source_fk', None):
                self.source = self.source_fk.name
            elif self.source:
                self.source = self.source.strip()
                
            # Multi-currency normalization
            base_currency = self.user.profile.currency
            if self.currency == base_currency:
                self.exchange_rate = Decimal('1.0')
                self.base_amount = self.amount
            else:
                self.exchange_rate = get_exchange_rate(self.currency, base_currency)
                self.base_amount = (self.amount * self.exchange_rate).quantize(Decimal('0.01'))

            super().save(*args, **kwargs)

            # The expense this pays back (or no longer pays back, or no longer counts for) shows what it really cost
            from .refunds import recompute_expense_refunds
            recompute_expense_refunds({self.refund_for_expense_id, old_instance.refund_for_expense_id if old_instance else None})

            # Apply new balance
            if self.account:
                locked_account = Account.objects.select_for_update().get(pk=self.account_id)
                # Convert to account currency
                apply_amount = self.amount
                if self.currency != locked_account.currency:
                    rate = get_exchange_rate(self.currency, locked_account.currency)
                    apply_amount = (self.amount * rate).quantize(Decimal('0.01'))
                    
                if kept_amount is not None and _ledger_inputs_unchanged(old_instance, self):
                    apply_amount = kept_amount
                locked_account.balance += apply_amount
                locked_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                if old_instance is not None and _ledger_inputs_unchanged(old_instance, self):
                    return None  # nothing the ledger records has changed

                version_token = _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE')
                if old_instance is None:
                    LedgerPostingService.shadow_post_income_create(
                        income=self,
                        version_token=version_token,
                    )
                else:
                    LedgerPostingService.shadow_post_income_update(
                        income=self,
                        previous_income=old_instance,
                        version_token=version_token,
                    )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='INCOME',
                source_id=self.id,
                action='CREATE' if old_instance is None else 'UPDATE',
                payload={
                    'handler': 'income_create' if old_instance is None else 'income_update',
                    'version_token': _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE'),
                    'income': {
                        'user_id': self.user_id,
                        'amount': str(self.amount),
                        'currency': self.currency,
                        'source': self.source,
                        'description': self.description,
                        'account_id': self.account_id,
                        'source_id': self.id,
                    },
                    'previous_income': {
                        'user_id': old_instance.user_id,
                        'amount': str(old_instance.amount),
                        'currency': old_instance.currency,
                        'source': old_instance.source,
                        'description': old_instance.description,
                        'account_id': old_instance.account_id,
                        'source_id': old_instance.id,
                    } if old_instance else None,
                },
            )
            
            FinancialAuditLog.objects.create(
                user=self.user,
                model_name='Income',
                object_id=self.id,
                object_uuid=self.uuid,
                action='CREATE' if old_instance is None else 'UPDATE',
                diff={
                    'before': {'amount': str(old_instance.amount), 'source': old_instance.source} if old_instance else None,
                    'after': {'amount': str(self.amount), 'source': self.source}
                }
            )

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            if self.account:
                locked_account = Account.objects.select_for_update().get(pk=self.account_id)
                if _already_deleted(self):
                    return 0, {}
                # Convert to account currency for deletion reversal
                apply_amount = self.amount
                if self.currency != locked_account.currency:
                    rate = get_exchange_rate(self.currency, locked_account.currency)
                    apply_amount = (self.amount * rate).quantize(Decimal('0.01'))
                
                apply_amount = _undo_amount('INCOME', self.pk, locked_account, inflow=True, fallback=apply_amount)
                locked_account.balance -= apply_amount
                locked_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                LedgerPostingService.shadow_post_income_delete(
                    income=self,
                    version_token=_build_ledger_version(self, 'DELETE'),
                )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='INCOME',
                source_id=self.id,
                action='DELETE',
                payload={
                    'handler': 'income_delete',
                    'version_token': _build_ledger_version(self, 'DELETE'),
                    'income': {
                        'user_id': self.user_id,
                        'amount': str(self.amount),
                        'currency': self.currency,
                        'source': self.source,
                        'description': self.description,
                        'account_id': self.account_id,
                        'source_id': self.id,
                    },
                },
            )
            
            if getattr(settings, 'SOFT_DELETE_ENABLED', False):
                self.is_deleted = True
                self.deleted_at = timezone.now()
                self.save(update_fields=['is_deleted', 'deleted_at'])
                
                FinancialAuditLog.objects.create(
                    user=self.user,
                    model_name='Income',
                    object_id=self.id,
                    object_uuid=self.uuid,
                    action='DELETE',
                    diff={'deleted': True}
                )
            else:
                refunded_expense_id = self.refund_for_expense_id
                super().delete(*args, **kwargs)
                from .refunds import recompute_expense_refunds
                recompute_expense_refunds({refunded_expense_id})

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'client_dedup_key'], name='idx_income_client_dedup', condition=models.Q(client_dedup_key__isnull=False)),
        ]
        indexes = [
            models.Index(fields=['user', 'source']),
            models.Index(fields=['user', 'date']),
            models.Index(fields=['user', 'account']),
        ]

    def __str__(self):
        return f"{self.date} - {self.source} - {self.amount}"

INCOME_GROUP_TYPES = Income.INCOME_GROUP_TYPES

class Transfer(models.Model):
    LEDGER_FIELDS = ('amount', 'from_account_id', 'to_account_id')
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    from_account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='transfers_out', verbose_name=_('From Account'))
    to_account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='transfers_in', verbose_name=_('To Account'))
    amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Amount'))
    date = models.DateField(default=timezone.now, verbose_name=_('Date'))
    description = models.TextField(blank=True, null=True, verbose_name=_('Description'))
    client_dedup_key = models.CharField(max_length=255, null=True, blank=True, verbose_name=_('Client Deduplication Key'))
    
    objects = TransferManager()
    
    exchange_rate = models.DecimalField(max_digits=15, decimal_places=6, default=1.0, verbose_name=_('Exchange Rate'))
    converted_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0.0, verbose_name=_('Amount in Base Currency'))
    import_batch = models.ForeignKey('ImportBatch', on_delete=models.SET_NULL, null=True, blank=True, related_name='transfers', verbose_name=_('Import'))
    # the schedule that posted this transfer (an instalment of a SIP), so a schedule's history survives edits to the schedule
    recurring_schedule = models.ForeignKey('RecurringTransaction', on_delete=models.SET_NULL, null=True, blank=True, related_name='posted_transfers', verbose_name=_('Posted by schedule'))
    # The due date a schedule's transfer stands for, only when it was made later than it was due (it waited for money)
    scheduled_for = models.DateField(null=True, blank=True, editable=False)
    # Into a deposit with a principal typed on it: is this that money (True) or new money (False)? None: not said (principal_question.py)
    part_of_principal = models.BooleanField(null=True, blank=True, editable=False)

    @property
    def base_amount(self):
        return self.converted_amount

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = TransferManager()
    active = SoftDeleteManager()

    def clean(self):
        if self.from_account_id and self.to_account_id and self.from_account_id == self.to_account_id:
            raise ValidationError({'to_account': _('Source and destination accounts must be different.')})

        if self.user_id and self.from_account_id and self.from_account.user_id != self.user_id:
            raise ValidationError({'from_account': _('From account must belong to the current user.')})

        if self.user_id and self.to_account_id and self.to_account.user_id != self.user_id:
            raise ValidationError({'to_account': _('To account must belong to the current user.')})

        self._check_no_loan()
        self._check_available_balance()

    def _check_no_loan(self):
        """(One made before this was refused stays editable, and a schedule set up then goes on.)"""
        from .transfer_notes import LOAN_ENDS, is_a_loans_account
        if self.recurring_schedule_id:
            return
        errors = {end: refusal(getattr(self, end)) for end, refusal in LOAN_ENDS if getattr(self, f'{end}_id') and is_a_loans_account(getattr(self, end))}
        if errors and self.pk:
            old = Transfer.objects.filter(pk=self.pk).values('to_account_id', 'from_account_id').first() or {}
            errors = {end: text for end, text in errors.items() if old.get(f'{end}_id') != getattr(self, f'{end}_id')}
        if errors:
            raise ValidationError(errors)

    def _check_available_balance(self):
        """Money cannot be moved out of a cash or bank account that does not have it: neither now, nor on the day of
        the transfer (a back-dated transfer must not leave the account short on that day). Cards, loans and the other
        account types may go below zero, and rows brought in by an import are history, so they are not checked."""
        from .account_types import available_cash_codes
        if self.import_batch_id or getattr(self, '_skip_balance_check', False):
            return
        if not (self.from_account_id and self.amount and self.amount > 0):
            return
        account = self.from_account
        if account.account_type not in available_cash_codes():
            return
        from .ledger_read_service import LedgerReadService
        old = (Transfer.objects.filter(pk=self.pk, is_deleted=False).values('amount', 'from_account_id', 'date').first()
               if self.pk else None)
        old_amount = old['amount'] if old and old['from_account_id'] == account.id else Decimal('0')
        today = timezone.localdate()
        day = self.date.date() if hasattr(self.date, 'date') else self.date
        if old_amount and self.amount <= old_amount and day and day >= old['date']:
            return                                   # no more money leaves than before, so an account already short stays editable
        fresh = Account.objects.get(pk=account.pk)
        available = LedgerReadService.get_account_balance(fresh) + old_amount       # the old copy is being replaced
        label = None
        if day and day < today:
            then = LedgerReadService._roll_back_balances([fresh], {fresh.id: available - old_amount}, day)[fresh.id]
            if old and old['from_account_id'] == account.id and old['date'] <= day:
                then += old_amount
            if then < available:
                available, label = then, day
        if self.amount - available > Decimal('0.005'):
            from .holdings_service import money
            figure = money(max(available, Decimal('0')), account.currency)
            if label:
                message = _('%(account)s only had %(left)s available on %(date)s, so %(amount)s cannot be moved out of it on that day.')
            else:
                message = _('%(account)s has only %(left)s available, so %(amount)s cannot be moved out of it.')
            raise ValidationError({'amount': message % {
                'account': account.name, 'left': figure, 'amount': money(self.amount, account.currency),
                'date': label.strftime('%d %b %Y') if label else ''}})

    def save(self, *args, **kwargs):
        self.full_clean()
        with transaction.atomic():
            old_instance = None
            kept_amount = None
            # Revert-and-Apply pattern for updates
            if self.pk:
                old_instance = Transfer.objects.select_related('from_account', 'to_account').select_for_update().get(pk=self.pk)
                old_from_account = Account.objects.select_for_update().get(pk=old_instance.from_account_id)
                old_to_account = Account.objects.select_for_update().get(pk=old_instance.to_account_id)
                # (what was said of it was of the account it went to; and it may have been said since this copy was read)
                self.part_of_principal = old_instance.part_of_principal if old_instance.to_account_id == self.to_account_id else None
                # Revert old
                old_from_account.balance += old_instance.amount
                old_from_account.save(update_fields=['balance', 'updated_at'])
                
                # Convert from_account's amount to to_account's currency for reversal
                reversal_to_amount = old_instance.amount
                if old_instance.from_account.currency != old_instance.to_account.currency:
                    rate = get_exchange_rate(old_instance.from_account.currency, old_instance.to_account.currency)
                    reversal_to_amount = (old_instance.amount * rate).quantize(Decimal('0.01'))
                
                reversal_to_amount = _undo_amount('TRANSFER', old_instance.pk, old_to_account, inflow=True, fallback=reversal_to_amount)
                kept_amount = reversal_to_amount
                old_to_account.balance -= reversal_to_amount
                old_to_account.save(update_fields=['balance', 'updated_at'])

            # Multi-currency normalization (Transfers use the currency of the from_account usually)
            currency = self.from_account.currency
                
            base_currency = self.user.profile.currency
            if currency == base_currency:
                self.exchange_rate = Decimal('1.0')
                self.converted_amount = self.amount
            else:
                self.exchange_rate = get_exchange_rate(currency, base_currency)
                self.converted_amount = (self.amount * self.exchange_rate).quantize(Decimal('0.01'))

            super().save(*args, **kwargs)

            # Apply new
            from_account = Account.objects.select_for_update().get(pk=self.from_account_id)
            to_account = Account.objects.select_for_update().get(pk=self.to_account_id)
            
            from_account.balance -= self.amount # amount is in from_account currency
            from_account.save(update_fields=['balance', 'updated_at'])
            
            # Convert to to_account currency
            to_apply_amount = self.amount
            if from_account.currency != to_account.currency:
                rate = get_exchange_rate(from_account.currency, to_account.currency)
                to_apply_amount = (self.amount * rate).quantize(Decimal('0.01'))
                
            if kept_amount is not None and _ledger_inputs_unchanged(old_instance, self):
                to_apply_amount = kept_amount

            to_account.balance += to_apply_amount
            to_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                if old_instance is not None and _ledger_inputs_unchanged(old_instance, self):
                    return None  # nothing the ledger records has changed

                version_token = _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE')
                if old_instance is None:
                    LedgerPostingService.shadow_post_transfer_create(
                        transfer=self,
                        version_token=version_token,
                    )
                else:
                    LedgerPostingService.shadow_post_transfer_update(
                        transfer=self,
                        previous_transfer=old_instance,
                        version_token=version_token,
                    )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='TRANSFER',
                source_id=self.id,
                action='CREATE' if old_instance is None else 'UPDATE',
                payload={
                    'handler': 'transfer_create' if old_instance is None else 'transfer_update',
                    'version_token': _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE'),
                    'transfer': {
                        'user_id': self.user_id,
                        'amount': str(self.amount),
                        'description': self.description,
                        'from_account_id': self.from_account_id,
                        'to_account_id': self.to_account_id,
                        'source_id': self.id,
                    },
                    'previous_transfer': {
                        'user_id': old_instance.user_id,
                        'amount': str(old_instance.amount),
                        'description': old_instance.description,
                        'from_account_id': old_instance.from_account_id,
                        'to_account_id': old_instance.to_account_id,
                        'source_id': old_instance.id,
                    } if old_instance else None,
                },
            )
            
            FinancialAuditLog.objects.create(
                user=self.user,
                model_name='Transfer',
                object_id=self.id,
                object_uuid=self.uuid,
                action='CREATE' if old_instance is None else 'UPDATE',
                diff={
                    'before': {'amount': str(old_instance.amount)} if old_instance else None,
                    'after': {'amount': str(self.amount)}
                }
            )

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            from_account = Account.objects.select_for_update().get(pk=self.from_account_id)
            if _already_deleted(self):
                return 0, {}
            to_account = Account.objects.select_for_update().get(pk=self.to_account_id)
            from_account.balance += self.amount
            from_account.save(update_fields=['balance', 'updated_at'])
            
            # Convert for reversal
            to_revert_amount = self.amount
            if from_account.currency != to_account.currency:
                rate = get_exchange_rate(from_account.currency, to_account.currency)
                to_revert_amount = (self.amount * rate).quantize(Decimal('0.01'))
                
            to_revert_amount = _undo_amount('TRANSFER', self.pk, to_account, inflow=True, fallback=to_revert_amount)
            to_account.balance -= to_revert_amount
            to_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                LedgerPostingService.shadow_post_transfer_delete(
                    transfer=self,
                    version_token=_build_ledger_version(self, 'DELETE'),
                )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='TRANSFER',
                source_id=self.id,
                action='DELETE',
                payload={
                    'handler': 'transfer_delete',
                    'version_token': _build_ledger_version(self, 'DELETE'),
                    'transfer': {
                        'user_id': self.user_id,
                        'amount': str(self.amount),
                        'description': self.description,
                        'from_account_id': self.from_account_id,
                        'to_account_id': self.to_account_id,
                        'source_id': self.id,
                    },
                },
            )
            
            if getattr(settings, 'SOFT_DELETE_ENABLED', False):
                self.is_deleted = True
                self.deleted_at = timezone.now()
                self.save(update_fields=['is_deleted', 'deleted_at'])
                
                FinancialAuditLog.objects.create(
                    user=self.user,
                    model_name='Transfer',
                    object_id=self.id,
                    object_uuid=self.uuid,
                    action='DELETE',
                    diff={'deleted': True}
                )
            else:
                super().delete(*args, **kwargs)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(from_account=models.F('to_account')),
                name='transfer_accounts_must_differ',
            ),
            models.UniqueConstraint(fields=['user', 'client_dedup_key'], name='idx_transfer_client_dedup', condition=models.Q(client_dedup_key__isnull=False)),
        ]
        indexes = [
            models.Index(fields=['user', 'date']),
            models.Index(fields=['user', 'to_account']),
            models.Index(fields=['user', 'from_account']),
        ]

    def __str__(self):
        return f"{self.date} - Transfer {self.amount} from {self.from_account.name} to {self.to_account.name}"

class RecurringTransaction(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    FREQUENCY_CHOICES = [
        ('DAILY', _('Daily')),
        ('WEEKLY', _('Weekly')),
        ('BIWEEKLY', _('Bi-Weekly (Every 2 Weeks)')),
        ('MONTHLY', _('Monthly')),
        ('BIMONTHLY', _('Bi-Monthly (Every 2 Months)')),
        ('QUARTERLY', _('Quarterly (Every 3 Months)')),
        ('SEMIANNUALLY', _('Semi-Annually (Every 6 Months)')),
        ('YEARLY', _('Yearly')),
    ]
    TRANSACTION_TYPE_CHOICES = [
        ('EXPENSE', _('Expense')),
        ('INCOME', _('Income')),
        ('TRANSFER', _('Transfer')),
        ('LOAN', _('Loan Repayment')),
        ('CAPITAL', _('Big purchase')),
        ('INSURANCE_PREMIUM', _('Insurance Premium')),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    transaction_type = models.CharField(max_length=20, choices=TRANSACTION_TYPE_CHOICES, verbose_name=_('Transaction Type'))
    amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Amount'))
    description = models.TextField(verbose_name=_('Description'))
    category = models.CharField(max_length=255, blank=True, null=True, verbose_name=_('Category'))
    category_fk = models.ForeignKey('Category', on_delete=models.SET_NULL, null=True, blank=True, related_name='recurring_transactions', verbose_name=_('Category FK'))
    source = models.CharField(max_length=255, blank=True, null=True, verbose_name=_('Source'))
    source_fk = models.ForeignKey('Category', on_delete=models.SET_NULL, null=True, blank=True, related_name='recurring_transactions_as_source', verbose_name=_('Source FK'))
    
    payment_method = models.CharField(max_length=50, choices=Expense.PAYMENT_OPTIONS, default='Cash', verbose_name=_('Payment Method'))
    
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default='₹', verbose_name=_('Currency'))
    exchange_rate = models.DecimalField(max_digits=15, decimal_places=6, default=1.0, verbose_name=_('Exchange Rate'))
    base_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0.0, verbose_name=_('Amount in Base Currency'))

    account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_('Account'))
    loan = models.ForeignKey('Loan', on_delete=models.CASCADE, null=True, blank=True, related_name='recurring_schedules', verbose_name=_('Loan'))
    physical_asset = models.ForeignKey('PhysicalAsset', on_delete=models.CASCADE, null=True, blank=True, related_name='recurring_schedules', verbose_name=_('Insurance Policy'))
    # The fixed deposit whose interest this schedule records (set by the FD setup). The schedule follows the deposit:
    # it ends when the deposit is closed or matures, and goes with it when the deposit is deleted.
    payout_for = models.ForeignKey(Account, on_delete=models.CASCADE, null=True, blank=True, related_name='payout_schedules', verbose_name=_('Pays out interest of'))

    # Capital event-specific fields
    capital_subtype = models.CharField(
        max_length=30,
        choices=CAPITAL_SUBTYPE_CHOICES,
        blank=True,
        null=True,
        verbose_name=_('Big purchase type'),
    )
    exclude_from_averages = models.BooleanField(default=True, verbose_name=_('Exclude from Averages & Trends'))
    exclude_from_budget = models.BooleanField(default=True, verbose_name=_('Exclude from Budget'))
    include_in_net_worth = models.BooleanField(default=True, verbose_name=_('Include in Cash Flow / Net Worth'))

    # Transfer-specific fields
    from_account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, related_name='recurring_transfers_out', verbose_name=_('From Account'))
    to_account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, related_name='recurring_transfers_in', verbose_name=_('To Account'))

    frequency = models.CharField(max_length=15, choices=FREQUENCY_CHOICES, verbose_name=_('Frequency'))
    start_date = models.DateField(verbose_name=_('Start Date'))
    end_date = models.DateField(null=True, blank=True, verbose_name=_('End Date'))
    is_last_day_of_month = models.BooleanField(default=False, verbose_name=_('Repeat on last day of month'))
    is_last_working_day = models.BooleanField(default=False, verbose_name=_('Repeat on last working day of month'))
    last_processed_date = models.DateField(null=True, blank=True)
    next_due_date = models.DateField(null=True, blank=True, db_index=True, verbose_name=_('Next Due Date'))
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_investment_transfer(self) -> bool:
        """A scheduled transfer that puts money into an investment or deposit account (see transfer_kinds)."""
        from .transfer_kinds import is_investment_move
        if self.transaction_type != 'TRANSFER' or not self.from_account_id or not self.to_account_id:
            return False
        return is_investment_move(self.from_account.account_type, self.to_account.account_type)

    @property
    def fund_split_total(self) -> Decimal:
        """What the fund rows add up to each time (uses the prefetched splits, so a list of schedules costs no queries)."""
        return sum((split.amount for split in self.fund_splits.all()), Decimal('0.00'))

    @property
    def fund_cash_remainder(self) -> Decimal:
        """The part of each transfer the funds leave out: it stays as cash in the investment account."""
        return max(Decimal(self.amount or 0) - self.fund_split_total, Decimal('0.00'))

    def clean(self):
        super().clean()
        if getattr(self, 'source_fk_id', None):
            qs = RecurringTransaction.objects.filter(source_fk_id=self.source_fk_id)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError({'source_fk': _('Another recurring transaction already uses this source.')})

    @staticmethod
    def _next_last_working_day(current_date):
        """First "last working day (Mon-Fri) of a month" strictly after ``current_date``.

        Exactly one date per month: the last weekday of that month."""
        import calendar

        year, month = current_date.year, current_date.month
        for _ in range(3):
            day = date(year, month, calendar.monthrange(year, month)[1])
            while day.weekday() >= 5:
                day -= timedelta(days=1)
            if day > current_date:
                return day
            month += 1
            if month > 12:
                year, month = year + 1, 1
        return current_date + timedelta(days=30)

    @staticmethod
    def _next_month_step(current_date, start_date, step_months):
        """First occurrence strictly after ``current_date`` of a schedule that repeats every
        ``step_months`` months from ``start_date``, keeping the start's day of month (clamped to
        short months: a 31st becomes the 30th/28th, then goes back to the 31st)."""
        import calendar

        def occurrence(n):
            months = start_date.month - 1 + n * step_months
            year, month = start_date.year + months // 12, months % 12 + 1
            return date(year, month, min(start_date.day, calendar.monthrange(year, month)[1]))

        months_between = (current_date.year - start_date.year) * 12 + current_date.month - start_date.month
        n = max(0, months_between // step_months)
        while occurrence(n) <= current_date:
            n += 1
        return occurrence(n)

    @staticmethod
    def get_next_date(current_date, frequency, start_date=None, is_last_day_of_month=False, is_last_working_day=False):
        """
        Calculate the next occurrence date after current_date for a given frequency.
        Uses dateutil.rrule for RFC 5545 recurrence compliance.
        """
        from datetime import datetime, time

        from dateutil.rrule import DAILY, MONTHLY, WEEKLY, rrule

        if not start_date:
            start_date = current_date

        dt_start = datetime.combine(start_date, time.min)
        dt_current = datetime.combine(current_date, time.min)

        if frequency == 'DAILY':
            rule = rrule(DAILY, interval=1, dtstart=dt_start)
        elif frequency == 'WEEKLY':
            rule = rrule(WEEKLY, interval=1, dtstart=dt_start)
        elif frequency == 'BIWEEKLY':
            rule = rrule(WEEKLY, interval=2, dtstart=dt_start)
        elif frequency == 'MONTHLY':
            if is_last_working_day:
                return RecurringTransaction._next_last_working_day(current_date)
            elif is_last_day_of_month:
                rule = rrule(MONTHLY, interval=1, dtstart=dt_start, bymonthday=-1)
                next_dt = rule.after(dt_current)
                if next_dt:
                    return next_dt.date()
            else:
                return RecurringTransaction._next_month_step(current_date, start_date, 1)
        elif frequency == 'BIMONTHLY':
            return RecurringTransaction._next_month_step(current_date, start_date, 2)
        elif frequency == 'QUARTERLY':
            return RecurringTransaction._next_month_step(current_date, start_date, 3)
        elif frequency == 'SEMIANNUALLY':
            return RecurringTransaction._next_month_step(current_date, start_date, 6)
        elif frequency == 'YEARLY':
            return RecurringTransaction._next_month_step(current_date, start_date, 12)
        else:
            return current_date + timedelta(days=365)

        next_dt = rule.after(dt_current)
        if next_dt:
            return next_dt.date()
        return current_date + timedelta(days=30)

    @classmethod
    def emi_schedules(cls):
        """The monthly EMI schedules, the one in force for a loan first."""
        return cls.objects.filter(transaction_type='LOAN', frequency='MONTHLY').order_by('-is_active', '-id')

    def first_due_date(self):
        """The first occurrence: the start date, or for "last day / last working day of the month"
        schedules the first such day on or after the start date (never both the start and month-end)."""
        if self.frequency == 'MONTHLY' and (self.is_last_day_of_month or self.is_last_working_day):
            return self.get_next_date(
                self.start_date - timedelta(days=1), self.frequency, self.start_date,
                self.is_last_day_of_month, self.is_last_working_day,
            )
        return self.start_date

    def _calculate_next_due_date(self):
        if not self.last_processed_date or self.last_processed_date < self.start_date:
            due = self.first_due_date()
        else:
            due = self.get_next_date(
                self.last_processed_date,
                self.frequency,
                self.start_date,
                self.is_last_day_of_month,
                self.is_last_working_day,
            )
        if self.end_date and due and due > self.end_date:
            return None
        return due

    def save(self, *args, **kwargs):
        # Calculate next_due_date
        self.next_due_date = self._calculate_next_due_date()

        # Multi-currency normalization
        base_currency = self.user.profile.currency
        if self.currency == base_currency:
            self.exchange_rate = Decimal('1.0')
            self.base_amount = self.amount
        else:
            self.exchange_rate = get_exchange_rate(self.currency, base_currency)
            self.base_amount = (self.amount * self.exchange_rate).quantize(Decimal('0.01'))
            
        if getattr(self, 'category_fk', None):
            self.category = self.category_fk.name
        elif self.category:
            self.category = self.category.strip()
            
        if getattr(self, 'source_fk', None):
            self.source = self.source_fk.name
        elif self.source:
            self.source = self.source.strip()

        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            update_fields_set = set(update_fields)
            # Columns recomputed above must be written even when the caller lists only a few fields.
            update_fields_set.update({'next_due_date', 'exchange_rate', 'base_amount'})
            kwargs['update_fields'] = list(update_fields_set)
            
        super().save(*args, **kwargs)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'transaction_type', 'amount', 'currency', 'description', 'frequency', 'start_date'],
                condition=models.Q(is_active=True),
                name='unique_recurring_transaction'
            )
        ]
        indexes = [
            models.Index(fields=['user', 'is_active']),
            models.Index(fields=['user', 'is_active', 'transaction_type'], name='rt_user_active_type_idx'),
            models.Index(fields=['next_due_date'], name='rt_next_due_date_idx'),
            models.Index(fields=['user', 'is_active', 'next_due_date'], name='rt_user_active_due_idx'),
        ]

    @property
    def monthly_equivalent(self):
        """Calculate monthly equivalent cost/income in base currency."""
        from .recurring_utils import calculate_recurring_equivalents
        amt = self.base_amount if self.base_amount is not None else self.amount
        return calculate_recurring_equivalents(self.frequency, amt)[0]

    @property
    def yearly_equivalent(self):
        """Calculate yearly equivalent cost/income in base currency."""
        from .recurring_utils import calculate_recurring_equivalents
        amt = self.base_amount if self.base_amount is not None else self.amount
        return calculate_recurring_equivalents(self.frequency, amt)[1]

    def __str__(self):
        return f"{self.transaction_type} - {self.description} ({self.frequency})"
        
class UserProfile(models.Model):
    LANGUAGE_CHOICES = [
        ('en', 'English'),
        ('hi', 'Hindi'),
        ('mr', 'Marathi'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default='₹')
    language = models.CharField(max_length=5, choices=LANGUAGE_CHOICES, default='en')
    has_seen_tutorial = models.BooleanField(default=False)
    
    PERSONA_CHOICES = [
        ('SALARIED', 'Salaried professional'),
        ('FREELANCER', 'Freelancer / Consultant'),
        ('FAMILY', 'Managing family finances'),
        ('STUDENT', 'Student / Just starting out'),
    ]
    persona = models.CharField(max_length=20, choices=PERSONA_CHOICES, blank=True, null=True)
    dismissed_onboarding_checklist = models.BooleanField(default=False)
    # Set when onboarding finishes, cleared when the person finishes or skips the app tour on their first visit to
    # the dashboard. A separate flag, because has_seen_tutorial also means "this account was set up" elsewhere.
    app_tour_pending = models.BooleanField(default=False)
    # What this person has answered or dismissed (the cookie choice, the daily-reminder card, announcements, the year
    # in review banner), kept with the account so a new phone or browser does not ask again. See expenses/prompts.py.
    prompt_state = models.JSONField(default=dict, blank=True)

    # DPDPA Consent Fields
    consent_granted = models.BooleanField(default=False)
    consent_timestamp = models.DateTimeField(null=True, blank=True)
    consent_version = models.CharField(max_length=10, null=True, blank=True)

    # Subscription Fields
    TIER_CHOICES = [
        ('FREE', 'Free'),
        ('PLUS', 'Plus'),
        ('PRO', 'Pro'),
    ]
    tier = models.CharField(max_length=10, choices=TIER_CHOICES, default='FREE')
    subscription_end_date = models.DateTimeField(null=True, blank=True)
    is_lifetime = models.BooleanField(default=False)
    razorpay_order_id = models.CharField(max_length=100, blank=True, null=True)
    razorpay_subscription_id = models.CharField(max_length=100, blank=True, null=True)
    razorpay_customer_id = models.CharField(max_length=100, blank=True, null=True)
    cancel_at_cycle_end = models.BooleanField(default=False)
    # Its payments kept failing and Razorpay stopped trying. It can start again, so it is still the person's to cancel.
    subscription_halted = models.BooleanField(default=False)
    has_used_trial = models.BooleanField(default=False)
    timezone = models.CharField(max_length=64, blank=True, default='')      # the browser's, for what runs without one (an assistant's "today")

    # Lifecycle email drip tracking
    last_drip_email_day = models.IntegerField(default=0)
    expiry_reminder_sent = models.BooleanField(default=False)
    daily_reminder = models.BooleanField(default=True, verbose_name=_('Daily Expense Reminder'))
    reminder_amounts = models.BooleanField(default=True, verbose_name=_('Show amounts in the reminder'))
    
    # Which dashboard this person sees: a calm one with what is needed each day, or the one with every chart.
    # New accounts start on the simple one; the first-time setup and Settings > Profile offer both.
    SIMPLE_DASHBOARD, DETAILED_DASHBOARD = 'SIMPLE', 'DETAILED'
    DASHBOARD_VIEW_CHOICES = [(SIMPLE_DASHBOARD, _('Simple')), (DETAILED_DASHBOARD, _('Detailed'))]
    dashboard_view = models.CharField(
        max_length=10, choices=DASHBOARD_VIEW_CHOICES, default=SIMPLE_DASHBOARD, verbose_name=_('Dashboard'),
        help_text=_('Simple shows what you need each day. Detailed shows every chart and breakdown.'))
    # The app's colours for this person, on every device (see expenses/colours.py)
    colour_theme = models.CharField(max_length=10, choices=COLOUR_CHOICES, default=FOREST, verbose_name=_('Colours'))
    # The wallet that acts out what was just added, on a phone (components/expense_composer.html)
    wallet_animations = models.BooleanField(default=True, verbose_name=_('Wallet animations'))
    # Which cards the Simple dashboard shows, their order and options (see expenses/simple_layout.py). Empty means the standard layout.
    simple_layout = models.JSONField(default=dict, blank=True)

    # Salary settings
    count_loan_payments_as_spending = models.BooleanField(
        default=False, verbose_name=_('Count all loan payments as spending'),
        help_text=_('Off: only the interest part of an EMI counts as spending, because the rest repays borrowed money and raises your net worth. '
                    'On: the whole EMI, and loan prepayments and down payments, count as spending, so your savings are what is left after every loan payment.'))
    salary_date = models.IntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text=_('Day of month when salary is received (1-31). Default is 1st of every month.')
    )
    onboarding_completed_at = models.DateTimeField(null=True, blank=True)

    # Insights Engine: the person's choices (see expenses/insights/prefs.py) and whether the stored insights
    # need a refresh. Kept on the profile because the profile is already loaded on every request.
    insights_prefs = models.JSONField(default=dict, blank=True)
    alert_prefs = models.JSONField(default=dict, blank=True)      # which alerts, and what the lock screen may show (alerts.py)
    insights_generated_at = models.DateTimeField(null=True, blank=True)
    insights_stale = models.BooleanField(default=True)

    @property
    def pays_by_subscription(self):
        """True while Razorpay charges this person by itself. A one-time payment made meanwhile does not change that: it used to
        hide the subscription, so a second one could be started and deleting the account left the first one charging.

        A subscription whose last charge is longer ago than its period has ended, even if we were never told."""
        if not self.razorpay_subscription_id:
            return False
        charges = list(PaymentHistory.objects.filter(
            user_id=self.user_id, status='SUCCESS', order_id=self.razorpay_subscription_id).values_list('created_at', 'duration'))
        if not charges:
            return False
        period = 31 if any(duration == 'MONTHLY' for _when, duration in charges) else 366
        return max(when for when, _duration in charges) > timezone.now() - timedelta(days=period + 7)

    @property
    def bought_time_on_top(self):
        """Subscribed, and a one-time payment came after the last charge: the end date is not the next billing date."""
        latest = (PaymentHistory.objects.filter(user_id=self.user_id, status='SUCCESS')
                  .order_by('-created_at', '-id').values_list('order_id', flat=True).first())
        return bool(latest and latest != self.razorpay_subscription_id)

    @property
    def is_pro(self):
        """Check if user has active Pro access (either lifetime or valid subscription)."""
        if self.tier == 'PRO':
            if self.is_lifetime:
                return True
            if not self.subscription_end_date:
                return True
            if self.subscription_end_date > timezone.now():
                return True
        return False
    
    @property
    def is_plus(self):
        """Check if user has active Plus access (or higher)."""
        if self.tier in ['PLUS', 'PRO']:
            if self.is_lifetime:
                return True
            if not self.subscription_end_date:
                return True # Assume active if no end date set manually
            if self.subscription_end_date > timezone.now():
                return True
        return False

    def plan_has(self, feature):
        """Is this feature in the person's plan now? The names are the keys of `limits` in finance_tracker/plans.py."""
        return bool(get_limit(self.active_tier, feature))

    @property
    def has_net_worth_access(self):
        """Net worth is a paid feature."""
        return get_limit(self.active_tier, 'net_worth')

    def can_add_account(self):
        """Checks account limit based on tier."""
        limit = get_limit(self.active_tier, 'accounts')
        if limit == -1: return True
        return self.user.accounts.filter(is_active=True).count() < limit

    def can_add_expense(self, on=None):
        """Is there room for one more expense in the month of ``on`` (today when left out)? The number is per calendar month
        of the expense's own date, so a full month cannot be filled further by dating an entry elsewhere and moving it."""
        limit = get_limit(self.active_tier, 'expenses_per_month')
        if limit == -1: return True

        on = on or timezone.localdate()
        month_count = Expense.objects.filter(
            user=self.user,
            date__year=on.year,
            date__month=on.month
        ).count()
        return month_count < limit

    def can_add_recurring(self):
        """Checks recurring transaction limit based on tier."""
        limit = get_limit(self.active_tier, 'recurring_transactions')
        if limit == -1: return True
        from .plan_locks import counted_schedules
        return counted_schedules(self.user).count() < limit

    def can_add_category(self):
        """Checks category limit based on tier."""
        limit = get_limit(self.active_tier, 'budget_categories')
        if limit == -1: return True
        return self.user.category_set.count() < limit

    def can_add_goal(self):
        """Checks savings goal limit based on tier."""
        limit = get_limit(self.active_tier, 'savings_goals')
        if limit == -1: return True
        return self.user.savings_goals.count() < limit

    @property
    def can_track_loans(self):
        """Checks if loan tracking feature is enabled for the user's tier."""
        return get_limit(self.active_tier, 'loans') != 0

    def can_add_loan(self):
        """Checks loan limit based on tier."""
        limit = get_limit(self.active_tier, 'loans')
        if limit == -1:
            return True
        # Only loans still being repaid use up the quota: closing a loan frees its slot.
        return self.user.loans.filter(is_active=True).count() < limit

    def is_recurring_locked(self, obj):
        """Check if a specific recurring transaction is locked based on tier limits."""
        limit = get_limit(self.active_tier, 'recurring_transactions')
        if limit == -1: return False
        
        if not obj or not obj.pk:
            return False

        from django.db.models import Q

        from .plan_locks import counted_schedules
        # Same rule as the list page and the posting engine: only ACTIVE schedules use up the quota,
        # oldest first. A cancelled schedule, or one waiting for a locked account or loan, must not lock a newer one that works.
        counted = counted_schedules(self.user)
        if obj.is_active and not counted.filter(pk=obj.pk).exists():
            return False                    # (it waits, and can be opened to choose another account)
        earlier_count = counted.filter(
            Q(created_at__lt=obj.created_at) | Q(created_at=obj.created_at, id__lt=obj.id),
        ).count()
        return earlier_count >= limit

    def is_account_locked(self, account):
        """Check if a specific account is locked based on tier limits."""
        limit = get_limit(self.active_tier, 'accounts')
        if limit == -1: return False
        
        # Order by created_at so the 'oldest' accounts stay unlocked
        accounts = list(self.user.accounts.filter(is_active=True).order_by('created_at', 'id'))
        if account in accounts and accounts.index(account) >= limit:
            return True
        return False

    def is_goal_locked(self, goal, ordered_goals=None):
        """Check if a specific savings goal is locked based on tier limits."""
        limit = get_limit(self.active_tier, 'savings_goals')
        if limit == -1:
            return False

        if not goal or not getattr(goal, 'pk', None):
            return False

        goals = ordered_goals if ordered_goals is not None else list(
            self.user.savings_goals.order_by('created_at', 'id')
        )
        if goal in goals and goals.index(goal) >= limit:
            return True
        return False

    def is_loan_locked(self, loan):
        """Is this loan beyond what the plan allows? Oldest first, counting the loans still being repaid (as can_add_loan does):
        a paid-off loan can still be looked at. A plan without loans locks them all."""
        limit = get_limit(self.active_tier, 'loans')
        if limit == -1 or not loan or not loan.pk:
            return False
        if limit == 0:
            return True
        if not loan.is_active:
            return False
        from .plan_locks import open_loans
        return not open_loans(self.user).filter(pk=loan.pk).exists()

    @property
    def active_tier(self):
        """Returns the actual active tier string (respecting subscription expiry)."""
        if self.is_pro:
            return 'PRO'
        if self.is_plus:
            return 'PLUS'
        return 'FREE'
    
    @property
    def has_ai_access(self):
        """Checks if AI insights is allowed for the user's tier."""
        from finance_tracker.plans import get_limit
        return get_limit(self.active_tier, 'ai_insights')

    @property
    def net_worth_history_limit(self):
        """Returns the number of months of net worth history allowed for the user's tier."""
        from finance_tracker.plans import get_limit
        return get_limit(self.active_tier, 'net_worth_history')

    @property
    def active_tier_display(self):
        """Returns the actual active tier display name (respecting subscription expiry)."""
        tier = self.active_tier
        return dict(self.TIER_CHOICES).get(tier, 'Free')

    @property
    def subscription_expired(self):
        """Check if the user was on a paid tier but it has now expired."""
        if self.tier in ['PRO', 'PLUS'] and self.active_tier == 'FREE':
            if self.subscription_end_date and self.subscription_end_date < timezone.now():
                return True
        return False

    @property
    def last_tier_display(self):
        """Returns the display name of the tier the user was on before expiry."""
        return dict(self.TIER_CHOICES).get(self.tier, 'Pro')

    @property
    def can_start_trial(self):
        """Check if user is eligible to start a free 7-day Pro trial."""
        return self.tier == 'FREE' and not self.has_used_trial

    @property
    def on_trial(self):
        """In the free week of Pro, and nothing paid yet."""
        return bool(self.has_used_trial and self.is_pro and not self.is_lifetime and self.subscription_end_date
                    and self.subscription_end_date <= timezone.now() + timedelta(days=7) and not self._has_paid)

    @property
    def _has_paid(self):
        return PaymentHistory.objects.filter(user_id=self.user_id, status='SUCCESS').exists()

    @property
    def auto_renews(self):
        """An active plan that Razorpay will charge again by itself."""
        return bool(self.pays_by_subscription and not self.cancel_at_cycle_end and not self.subscription_halted
                    and self.subscription_end_date and self.subscription_end_date > timezone.now())

    @property
    def can_cancel_subscription(self):
        """There is a subscription that can still charge. (A halted one can, however long ago its last charge was.)"""
        return bool(self.razorpay_subscription_id and not self.cancel_at_cycle_end and (self.subscription_halted or self.pays_by_subscription))

    @property
    def can_add_time(self):
        """An active paid plan that will simply end: one more payment now is added after the time left. A plan that was
        granted is offered this only in its last week, because paying starts a new period at once (see _paid_period_start)."""
        if self.active_tier == 'FREE' or self.is_lifetime or not self.subscription_end_date or self.auto_renews or self.on_trial:
            return False
        return self._has_paid or self.subscription_end_date <= timezone.now() + timedelta(days=7)

    def __str__(self):
        return f"{self.user.username}'s Profile ({self.tier})"

class PaymentHistory(models.Model):
    # Payment records outlive the account: deleting an account keeps the record of what was paid (for accounts
    # and disputes) but unlinks it from the person, leaving only the e-mail address and user name it was made
    # under.
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    user_email = models.CharField(max_length=254, blank=True, default='')
    user_username = models.CharField(max_length=150, blank=True, default='')
    order_id = models.CharField(max_length=100)
    payment_id = models.CharField(max_length=100, blank=True, null=True)
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    tier = models.CharField(max_length=10) # PLUS, PRO
    duration = models.CharField(max_length=10, default='YEARLY')  # MONTHLY, YEARLY
    status = models.CharField(max_length=20, default='PENDING') # PENDING, SUCCESS, FAILED
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        who = self.user.username if self.user_id else (self.user_username or 'deleted account')
        return f"{who} - {self.tier} ({self.duration}) - {self.status}"

class SubscriptionToStop(models.Model):
    """A subscription that must be cancelled at Razorpay and could not be yet (see subscription_gateway.py). It holds no person: the
    account may be deleted by now."""
    subscription_id = models.CharField(max_length=100, unique=True)
    attempts = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    last_tried_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _('Subscription to stop')
        verbose_name_plural = _('Subscriptions to stop')

    def __str__(self):
        return self.subscription_id


class SubscriptionPlan(models.Model):
    DURATION_CHOICES = [
        ('MONTHLY', 'Monthly'),
        ('YEARLY', 'Yearly'),
    ]
    TIER_CHOICES = [
        ('PLUS', 'Plus'),
        ('PRO', 'Pro'),
    ]
    tier = models.CharField(max_length=10, choices=TIER_CHOICES)
    duration = models.CharField(max_length=10, choices=DURATION_CHOICES, default='YEARLY')
    name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=15, decimal_places=2, help_text="Price in INR")
    razorpay_plan_id = models.CharField(max_length=100, blank=True, null=True)
    features = models.TextField(help_text="Comma separated features", blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['tier', 'duration'],
                name='unique_plan_tier_duration'
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.get_duration_display()}) - ₹{self.price}"

class InsightState(models.Model):
    """One insight shown (or about to be shown) to one person, and what they did with it.

    `rule_id` + `dedupe_key` name the insight (the key carries the subject and the period, so a new period is a
    new row). `payload` is the finished insight, already worded in `lang`, so a page, a notification and an email
    all read the same thing without recomputing it. Only the person's own row holds amounts; nothing here is logged.
    """
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='insight_states')
    rule_id = models.CharField(max_length=64)
    dedupe_key = models.CharField(max_length=120)
    payload = models.JSONField(default=dict)
    lang = models.CharField(max_length=5, default='en')
    priority = models.PositiveSmallIntegerField(default=50)
    valid_until = models.DateField()
    generated_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    locked = models.BooleanField(default=False, help_text=_('Above the plan: only the figure-free preview is kept'))

    first_shown = models.DateTimeField(null=True, blank=True)
    last_shown = models.DateTimeField(null=True, blank=True)
    times_shown = models.PositiveIntegerField(default=0)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    snoozed_until = models.DateTimeField(null=True, blank=True)
    acted_at = models.DateTimeField(null=True, blank=True)
    bell_at = models.DateTimeField(null=True, blank=True)
    push_at = models.DateTimeField(null=True, blank=True)
    email_at = models.DateTimeField(null=True, blank=True)
    note_on = models.DateField(null=True, blank=True)       # the day it was Today's note

    KEEP_DAYS = 60

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'rule_id', 'dedupe_key'], name='unique_insight_state'),
        ]
        indexes = [
            models.Index(fields=['user', 'valid_until'], name='insight_user_valid_idx'),
        ]

    def __str__(self):
        return f"{self.user_id}: {self.rule_id} {self.dedupe_key}"


class InsightFeedback(models.Model):
    """"Was this helpful?" per rule: one yes or no, never free text."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='insight_feedback')
    rule_id = models.CharField(max_length=64)
    helpful = models.BooleanField()
    not_helpful_count = models.PositiveSmallIntegerField(default=0, help_text=_('Two "not helpful" votes mute the rule for this person'))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'rule_id'], name='unique_insight_feedback'),
        ]

    def __str__(self):
        return f"{self.user_id}: {self.rule_id} {'helpful' if self.helpful else 'not helpful'}"


class Notification(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    NOTIFICATION_TYPES = [
        ('RECURRING', _('Recurring Transaction')),
        ('ANALYTICS', _('AI Analytics/Insights')),
        ('MILESTONE', _('Financial Milestone')),
        ('SYSTEM', _('System/Subscription Alert')),
        ('INSIGHT', _('Insight')),
    ]
    
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    title = models.CharField(max_length=255)
    message = models.TextField()
    notification_type = models.CharField(max_length=20, choices=NOTIFICATION_TYPES, default='SYSTEM')
    slug = models.CharField(max_length=255, null=True, blank=True, help_text=_("Used for deduplication (same slug shouldn't repeat in a month)"))
    link = models.CharField(max_length=500, null=True, blank=True, help_text=_("URL for redirection when clicked"))
    metadata = models.JSONField(null=True, blank=True)
    
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    # What the alert is about (expenses/alerts.py). Empty for the ones other parts of the app create.
    kind = models.CharField(max_length=20, blank=True, default='')
    needs_you = models.BooleanField(default=False)                    # there is something to do, and a button for it
    expires_on = models.DateField(null=True, blank=True)              # the last day it is about something ahead
    snoozed_until = models.DateField(null=True, blank=True)           # "Remind me tomorrow"
    pushed_at = models.DateTimeField(null=True, blank=True)
    # Optional link to the transaction that triggered it
    related_transaction = models.ForeignKey('RecurringTransaction', on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['user', 'is_read', 'created_at'], name='notif_user_read_at_idx'),
            models.Index(fields=['user', 'slug'], name='notif_user_slug_idx'),
        ]

    def __str__(self):
        return f"Notification for {self.user.username}: {self.title} ({self.notification_type})"

class SavingsGoal(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='savings_goals')
    name = models.CharField(max_length=255, verbose_name=_('Goal Name'))
    target_amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Target Amount'))
    current_amount = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal('0.00'), verbose_name=_('Current Amount'))
    target_date = models.DateField(blank=True, null=True, verbose_name=_('Target Date'))
    color = models.CharField(max_length=20, default='primary', verbose_name=_('Color Theme'))
    is_completed = models.BooleanField(default=False)
    
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default='₹', verbose_name=_('Currency'))
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def progress_percentage(self):
        if self.target_amount > 0:
            percentage = (self.current_amount / self.target_amount) * 100
            if percentage > 100:
                return 100
            return round(percentage, 1)
        return 0
        
    def save(self, *args, **kwargs):
        self.is_completed = bool(self.target_amount > 0 and self.current_amount >= self.target_amount)
        if kwargs.get('update_fields') is not None:
            # A partial save (the contribution code only names current_amount) must still store the
            # flag it just recomputed, or the database says "open" for a goal that has been reached.
            kwargs['update_fields'] = set(kwargs['update_fields']) | {'is_completed'}
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            for contribution in self.contributions.all():
                contribution.delete()
            super().delete(*args, **kwargs)

    @property
    def estimated_completion_date(self):
        if self.is_completed:
            return timezone.localdate()
            
        contributions = list(self.contributions.all())
        if not contributions or self.target_amount <= self.current_amount:
            return None
            
        first_contribution = min(contributions, key=lambda c: (c.date, c.id))
        today = timezone.localdate()
        days_elapsed = max((today - first_contribution.date).days, 1)
        
        total_contributed = sum(c.amount for c in contributions)
        avg_daily = total_contributed / Decimal(days_elapsed)
        
        remaining_amount = self.target_amount - self.current_amount
        if avg_daily <= 0 or remaining_amount <= 0:
            return None
            
        import math
        from datetime import timedelta
        days_left = max(math.ceil(float(remaining_amount / avg_daily)), 1)
        return today + timedelta(days=days_left)

    def __str__(self):
        return self.name

    class Meta:
        indexes = [
            models.Index(fields=['user', 'is_completed'], name='savingsgoal_user_comp_idx'),
        ]

class GoalContribution(models.Model):
    LEDGER_FIELDS = ('amount', 'account_id', 'goal_id')
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    goal = models.ForeignKey(SavingsGoal, on_delete=models.CASCADE, related_name='contributions')
    account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, related_name='goal_contributions', verbose_name=_('From Account'))
    amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Contribution Amount'))
    date = models.DateField(default=timezone.now, verbose_name=_('Date'))
    
    created_at = models.DateTimeField(auto_now_add=True)

    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = GoalContributionManager()
    active = SoftDeleteManager()

    class Meta:
        indexes = [
            models.Index(fields=['goal', 'date'], name='goalcontrib_goal_date_idx'),
        ]

    def save(self, *args, **kwargs):
        with transaction.atomic():
            locked_goal = SavingsGoal.objects.select_for_update().get(pk=self.goal_id)
            self.goal = locked_goal
            old_instance = None
            kept_amount = None  # the amount already applied to the account, when this save leaves it unchanged
            if self.pk:
                # of=('self',): the account link is nullable, and PostgreSQL cannot lock the nullable side of an outer join.
                old_instance = GoalContribution.objects.select_related('goal', 'account').select_for_update(of=('self',)).get(pk=self.pk)
                # Revert old balance and goal amount
                if old_instance.account_id:
                    old_account = Account.objects.select_for_update().get(pk=old_instance.account_id)
                    # Convert goal currency to account currency for reversal
                    reversal_amount = old_instance.amount
                    if old_instance.goal.currency != old_account.currency:
                        rate = get_exchange_rate(old_instance.goal.currency, old_account.currency)
                        reversal_amount = (old_instance.amount * rate).quantize(Decimal('0.01'))
                        
                    reversal_amount = _undo_amount('GOAL_CONTRIBUTION', old_instance.pk, old_account, inflow=False, fallback=reversal_amount)
                    kept_amount = reversal_amount
                    old_account.balance += reversal_amount
                    old_account.save(update_fields=['balance', 'updated_at'])
                locked_goal.current_amount -= old_instance.amount
            
            super().save(*args, **kwargs)
            
            # Apply new balance and goal amount
            if self.account:
                locked_account = Account.objects.select_for_update().get(pk=self.account_id)
                # Convert goal currency to account currency
                apply_amount = self.amount
                if self.goal.currency != locked_account.currency:
                    rate = get_exchange_rate(self.goal.currency, locked_account.currency)
                    apply_amount = (self.amount * rate).quantize(Decimal('0.01'))
                
                if kept_amount is not None and _ledger_inputs_unchanged(old_instance, self):
                    apply_amount = kept_amount
                locked_account.balance -= apply_amount
                locked_account.save(update_fields=['balance', 'updated_at'])
            
            locked_goal.current_amount += self.amount
            locked_goal.save(update_fields=['current_amount', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                if old_instance is not None and _ledger_inputs_unchanged(old_instance, self):
                    return None  # nothing the ledger records has changed

                version_token = _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE')
                if old_instance is None:
                    LedgerPostingService.shadow_post_goal_contribution_create(
                        contribution=self,
                        version_token=version_token,
                    )
                else:
                    LedgerPostingService.shadow_post_goal_contribution_update(
                        contribution=self,
                        previous_contribution=old_instance,
                        version_token=version_token,
                    )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='GOAL_CONTRIBUTION',
                source_id=self.id,
                action='CREATE' if old_instance is None else 'UPDATE',
                payload={
                    'handler': 'goal_contribution_create' if old_instance is None else 'goal_contribution_update',
                    'version_token': _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE'),
                    'goal_contribution': {
                        'source_id': self.id,
                        'goal_id': self.goal_id,
                        'account_id': self.account_id,
                        'amount': str(self.amount),
                        'goal_currency': self.goal.currency,
                        'user_id': self.goal.user_id,
                    },
                    'previous_goal_contribution': {
                        'source_id': old_instance.id,
                        'goal_id': old_instance.goal_id,
                        'account_id': old_instance.account_id,
                        'amount': str(old_instance.amount),
                        'goal_currency': old_instance.goal.currency,
                        'user_id': old_instance.goal.user_id,
                    } if old_instance else None,
                },
            )
            
            FinancialAuditLog.objects.create(
                user=self.goal.user,
                model_name='GoalContribution',
                object_id=self.id,
                object_uuid=self.uuid,
                action='CREATE' if old_instance is None else 'UPDATE',
                diff={
                    'before': {'amount': str(old_instance.amount)} if old_instance else None,
                    'after': {'amount': str(self.amount)}
                }
            )
            
    def delete(self, *args, **kwargs):
        with transaction.atomic():
            locked_goal = SavingsGoal.objects.select_for_update().get(pk=self.goal_id)
            if _already_deleted(self):
                return 0, {}
            self.goal = locked_goal

            # Update account balance and goal's current amount when deleting a contribution
            if self.account:
                locked_account = Account.objects.select_for_update().get(pk=self.account_id)
                # Convert for deletion reversal
                apply_amount = self.amount
                if self.goal.currency != locked_account.currency:
                    rate = get_exchange_rate(self.goal.currency, locked_account.currency)
                    apply_amount = (self.amount * rate).quantize(Decimal('0.01'))
                    
                apply_amount = _undo_amount('GOAL_CONTRIBUTION', self.pk, locked_account, inflow=False, fallback=apply_amount)
                locked_account.balance += apply_amount
                locked_account.save(update_fields=['balance', 'updated_at'])
                
            locked_goal.current_amount -= self.amount
            locked_goal.save(update_fields=['current_amount', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                LedgerPostingService.shadow_post_goal_contribution_delete(
                    contribution=self,
                    version_token=_build_ledger_version(self, 'DELETE'),
                )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='GOAL_CONTRIBUTION',
                source_id=self.id,
                action='DELETE',
                payload={
                    'handler': 'goal_contribution_delete',
                    'version_token': _build_ledger_version(self, 'DELETE'),
                    'goal_contribution': {
                        'source_id': self.id,
                        'goal_id': self.goal_id,
                        'account_id': self.account_id,
                        'amount': str(self.amount),
                        'goal_currency': self.goal.currency,
                        'user_id': self.goal.user_id,
                    },
                },
            )
            if getattr(settings, 'SOFT_DELETE_ENABLED', False):
                self.is_deleted = True
                self.deleted_at = timezone.now()
                self.save(update_fields=['is_deleted', 'deleted_at'])
                
                FinancialAuditLog.objects.create(
                    user=self.goal.user,
                    model_name='GoalContribution',
                    object_id=self.id,
                    object_uuid=self.uuid,
                    action='DELETE',
                    diff={'deleted': True}
                )
            else:
                super().delete(*args, **kwargs)
    def __str__(self):
        return f"+{self.amount} to {self.goal.name} on {self.date}"

class EmailLog(models.Model):
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='email_logs')
    to_email = models.EmailField()
    subject = models.CharField(max_length=255)
    body = models.TextField()
    html_body = models.TextField(blank=True, null=True)
    sent_at = models.DateTimeField(auto_now_add=True)
    SENT, DELIVERED, FAILED, BOUNCED, BLOCKED, CONSOLE = 'SENT', 'DELIVERED', 'FAILED', 'BOUNCED', 'BLOCKED', 'CONSOLE'
    STATUS_CHOICES = [
        (SENT, 'Sent (accepted by the mail service)'),
        (DELIVERED, 'Delivered'),
        (FAILED, 'Failed (not accepted)'),
        (BOUNCED, 'Bounced'),
        (BLOCKED, 'Blocked'),
        (CONSOLE, 'Printed to the console (debug)'),
    ]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=SENT)
    # Brevo's id for the message, without the angle brackets: finds it in Brevo, and matches its webhook events to this row
    message_id = models.CharField(max_length=255, blank=True, default='', db_index=True)
    error_message = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ['-sent_at']

    def __str__(self):
        return f"{self.to_email}: {self.subject}"

class Loan(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    LOAN_TYPES = [
        ('HOME', _('Home Loan')),
        ('CAR', _('Car Loan')),
        ('PERSONAL', _('Personal Loan')),
        ('EDUCATION', _('Education Loan')),
        ('BUSINESS', _('Business Loan')),
        ('OTHER', _('Other')),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='loans')
    name = models.CharField(max_length=100, verbose_name=_('Loan Name'))
    loan_type = models.CharField(max_length=20, choices=LOAN_TYPES, default='HOME', verbose_name=_('Loan Type'))
    REPAYMENT_TYPE_CHOICES = [
        ('EMI', _('EMI Amortizing')),
        ('BULLET', _('Bullet Repayment')),
        ('INTEREST_ONLY', _('Interest Only')),
    ]
    repayment_type = models.CharField(
        max_length=20, choices=REPAYMENT_TYPE_CHOICES, default='EMI',
        verbose_name=_('Repayment Type'),
    )
    initial_principal = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Initial Principal Amount'))
    opening_paid_principal = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text=_('Principal already paid before tracking started (mid-tenure entry).'),
    )
    duration_months = models.IntegerField(verbose_name=_('Duration (Months)'))
    start_date = models.DateField(default=timezone.now, verbose_name=_('Start Date'))
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default='₹', verbose_name=_('Currency'))
    is_active = models.BooleanField(default=True, verbose_name=_('Is Active'))
    # Pre-EMI interest: a loan the lender pays out in stages charges interest only, on what has been paid out so far,
    # until the full EMI starts (expenses/pre_emi.py works out and posts it)
    pre_emi_enabled = models.BooleanField(default=False, verbose_name=_('Pre-EMI interest'))
    emi_start_date = models.DateField(null=True, blank=True, verbose_name=_('Full EMI starts on'))
    # Of a loan paid out in stages: does the tenure count from the first full EMI (how most banks quote it) or from the loan's start?
    TENURE_FROM_CHOICES = [('EMI', _('The first full EMI')), ('START', _('The loan start date'))]
    tenure_from = models.CharField(max_length=5, choices=TENURE_FROM_CHOICES, default='EMI', verbose_name=_('Tenure counts from'))
    pre_emi_day = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name=_('Interest day of the month'))
    pre_emi_account = models.ForeignKey('Account', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                        verbose_name=_('Pay interest from'))
    pre_emi_posted_through = models.DateField(null=True, blank=True)       # the last period end posted by itself
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            for repayment in self.repayments.all():
                repayment.delete()
            for disbursement in self.disbursements.all():
                disbursement.delete()          # (the money received goes back out of the account it arrived in)
            super().delete(*args, **kwargs)

    @property
    def topped_up(self) -> Decimal:
        """Everything added to the principal by top-ups. Read from ``topped_up_principal`` when a queryset
        already carried it (see annotate_loan_principal_totals), else summed here."""
        value = getattr(self, 'topped_up_principal', None)
        if value is None:
            value = self.topups.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        return Decimal(str(value))

    @property
    def total_principal(self) -> Decimal:
        """The amount borrowed in all: the original principal plus every top-up."""
        return Decimal(str(self.initial_principal)) + self.topped_up

    @property
    def total_duration_months(self) -> int:
        """The term in months: the original term plus the months top-ups added to it."""
        value = getattr(self, 'topped_up_months', None)
        if value is None:
            value = self.topups.aggregate(total=Sum('extra_months'))['total'] or 0
        return int(self.duration_months) + int(value)

    @property
    def undisbursed(self) -> Decimal:
        """Of a loan paid out in stages, the part of the sanctioned amount the lender has not paid out yet: it is not owed.
        Zero for any other loan, and while no payout has been recorded (there is nothing to go by). Read from
        ``staged_paid_out`` when a queryset already carried it (see annotate_loan_principal_totals)."""
        if not self.pre_emi_enabled:
            return Decimal('0.00')
        if hasattr(self, 'staged_paid_out'):
            paid_out = self.staged_paid_out
        else:
            paid_out = self.disbursements.filter(is_deleted=False, topup__isnull=True).aggregate(total=Sum('amount'))['total']
        if paid_out is None:
            return Decimal('0.00')
        return max(Decimal('0.00'), Decimal(str(self.initial_principal)) - Decimal(str(paid_out)))

    @property
    def drawn_principal(self) -> Decimal:
        """The money actually received: everything borrowed less what the lender still has to pay out."""
        return self.total_principal - self.undisbursed

    @property
    def remaining_principal(self) -> Decimal:
        """
        Calculates remaining outstanding principal:
        initial_principal + top-ups - sum(repayments.principal_portion) - sum(capital_prepaid) - opening_paid_principal
        - what a lender paying in stages has not paid out yet
        """
        
        principal_paid = getattr(self, 'paid_principal', None)
        if principal_paid is None:
            principal_paid = self.repayments.aggregate(
                total=Sum('principal_portion')
            )['total'] or Decimal('0.00')

        capital_prepaid = getattr(self, 'capital_prepaid', None)
        if capital_prepaid is None:
            capital_prepaid = self.capital_events.filter(
                subtype__in=LOAN_PAYDOWN_SUBTYPES
            ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

        rem = (
            self.total_principal
            - Decimal(str(principal_paid))
            - Decimal(str(capital_prepaid))
            - Decimal(str(self.opening_paid_principal or 0))
            - self.undisbursed
        )
        return max(rem, Decimal('0.00'))

    def __str__(self):
        return f"{self.name} - {self.initial_principal} {self.currency}"

class LoanInterestRate(models.Model):
    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='interest_rates')
    interest_rate = models.DecimalField(max_digits=5, decimal_places=2, verbose_name=_('Annual Interest Rate (%)'))
    effective_date = models.DateField(default=timezone.now, verbose_name=_('Effective Date'))
    created_at = models.DateTimeField(auto_now_add=True)
    # the top-up that brought this rate (deleted with it)
    topup = models.ForeignKey('LoanTopUp', null=True, blank=True, on_delete=models.CASCADE, related_name='interest_rates')
    # what to hold constant when the rate takes effect ('emi' or 'term'), and whether that has been carried out yet
    # (a rate dated in the future is applied once its date arrives)
    keep = models.CharField(max_length=4, blank=True, default='')       # 'emi', 'term' or 'set' (the person's own EMI)
    new_emi = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)   # the EMI chosen with keep 'set'
    applied = models.BooleanField(default=True)

    class Meta:
        ordering = ['-effective_date']

    def __str__(self):
        return f"{self.loan.name} - {self.interest_rate}% from {self.effective_date}"

def annotate_loan_principal_totals(queryset, as_of=None):
    """Annotate a Loan queryset with `paid_principal` and `capital_prepaid`.

    With ``as_of`` only repayments and prepayments dated on or before that day are counted.
    `Loan.remaining_principal` runs two aggregate queries per loan unless those attributes
    are already present. Looping over loans without this costs 2 DB round trips per loan;
    with it the totals arrive in the same query as the loans. The values are the same
    aggregates remaining_principal would compute (Decimal 0.00 when there are no rows).
    Subqueries (not joins) are used so the two sums cannot multiply each other.
    """
    from django.db.models import OuterRef, Subquery, Value
    from django.db.models.functions import Coalesce

    zero = Value(Decimal('0.00'))
    repayments = LoanRepayment.objects.filter(loan=OuterRef('pk'))
    prepayments = CapitalEvent.objects.filter(
        linked_loan=OuterRef('pk'), subtype__in=LOAN_PAYDOWN_SUBTYPES
    )
    if as_of is not None:
        # Only what had been paid by that date (net worth "as of" a past day)
        repayments = repayments.filter(date__lte=as_of)
        prepayments = prepayments.filter(date__lte=as_of)
    topups = LoanTopUp.objects.filter(loan=OuterRef('pk'))
    if as_of is not None:
        topups = topups.filter(date__lte=as_of)     # (a top-up made after that day had not been taken yet)
    topped_amount = topups.order_by().values('loan').annotate(total=Sum('amount')).values('total')
    topped_months = topups.order_by().values('loan').annotate(total=Sum('extra_months')).values('total')
    # Of a loan paid out in stages, what had been paid out by then: NULL when no payout was ever recorded
    staged = LoanDisbursement.objects.filter(loan=OuterRef('pk'), loan__pre_emi_enabled=True, is_deleted=False, topup__isnull=True)
    staged_total = Sum('amount') if as_of is None else Coalesce(Sum('amount', filter=models.Q(date__lte=as_of)), zero)
    staged = staged.order_by().values('loan').annotate(total=staged_total).values('total')
    paid = (
        repayments
        .order_by().values('loan')
        .annotate(total=Sum('principal_portion')).values('total')
    )
    prepaid = (
        prepayments
        .order_by().values('linked_loan')
        .annotate(total=Sum('amount')).values('total')
    )
    return queryset.annotate(
        paid_principal=Coalesce(
            Subquery(paid, output_field=LoanRepayment._meta.get_field('principal_portion')),
            zero, output_field=LoanRepayment._meta.get_field('principal_portion'),
        ),
        capital_prepaid=Coalesce(
            Subquery(prepaid, output_field=CapitalEvent._meta.get_field('amount')),
            zero, output_field=CapitalEvent._meta.get_field('amount'),
        ),
        topped_up_principal=Coalesce(
            Subquery(topped_amount, output_field=LoanRepayment._meta.get_field('amount')),
            zero, output_field=LoanRepayment._meta.get_field('amount'),
        ),
        topped_up_months=Coalesce(
            Subquery(topped_months, output_field=models.IntegerField()), Value(0), output_field=models.IntegerField(),
        ),
        staged_paid_out=Subquery(staged, output_field=LoanRepayment._meta.get_field('amount')),
    )


class LoanTopUp(models.Model):
    """More borrowed on an existing loan, part-way through its term.

    The loan's original principal is never edited: a top-up adds to it from its date, so the history and the "how
    much is repaid" figures stay honest. It may also add months to the term. Where the money went is recorded
    separately, as a LoanDisbursement linked here (deleting the top-up takes that out of the account again)."""
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='topups')
    date = models.DateField(default=timezone.now, verbose_name=_('Date'))
    amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Amount added'))
    extra_months = models.PositiveIntegerField(default=0, verbose_name=_('Months added to the term'))
    note = models.CharField(max_length=120, blank=True, default='', verbose_name=_('Note'))
    disbursement = models.OneToOneField('LoanDisbursement', null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name='topup')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date', 'id']
        indexes = [models.Index(fields=['loan', 'date'], name='loantopup_loan_date_idx')]

    def __str__(self):
        loan_name = getattr(self, 'loan_id', None) and getattr(self.loan, 'name', _('Loan')) or _('Loan')
        return f"{loan_name} top-up - {self.amount} on {self.date}"

    def clean(self):
        if self.amount is None or self.amount <= 0:
            raise ValidationError({'amount': _('The top-up amount must be greater than zero.')})
        if self.loan_id and self.date and self.date < self.loan.start_date:
            raise ValidationError({'date': _('A top-up cannot be dated before the loan started.')})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            received = self.disbursement
            super().delete(*args, **kwargs)
            if received is not None:
                received.delete()               # (the money it put into an account goes back out)


class LoanRepayment(models.Model):
    LEDGER_FIELDS = ('amount', 'principal_portion', 'interest_portion', 'from_account_id', 'loan_id')
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='repayments')
    from_account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, related_name='loan_repayments', verbose_name=_('Paid From Account'))
    amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Total Amount Paid (EMI)'))
    principal_portion = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Principal Portion'))
    interest_portion = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Interest Portion'))
    date = models.DateField(default=timezone.now, verbose_name=_('Payment Date'))
    
    # Multi-currency support
    exchange_rate = models.DecimalField(max_digits=15, decimal_places=6, default=1.0, verbose_name=_('Exchange Rate'))
    base_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0.0, verbose_name=_('Amount in Base Currency'))

    pre_emi_period_end = models.DateField(null=True, blank=True)     # set on pre-EMI interest: the end of the period it covers
    created_at = models.DateTimeField(auto_now_add=True)
    
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = models.Manager()
    active = SoftDeleteManager()

    class Meta:
        ordering = ['date']
        indexes = [
            models.Index(fields=['loan', 'date'], name='loanrepayment_loan_date_idx'),
        ]

    def __str__(self):
        loan_name = getattr(self, 'loan_id', None) and getattr(self.loan, 'name', _('Loan')) or _('Loan')
        return f"{loan_name} Repayment - {self.amount} on {self.date}"

    def clean(self):
        if self.amount is None or self.amount <= 0:
            raise ValidationError({'amount': _('Repayment amount must be greater than zero.')})

        if self.principal_portion is None or self.principal_portion < 0:
            raise ValidationError({'principal_portion': _('Principal portion cannot be negative.')})

        if self.interest_portion is None or self.interest_portion < 0:
            raise ValidationError({'interest_portion': _('Interest portion cannot be negative.')})

        if (self.principal_portion + self.interest_portion).quantize(Decimal('0.01')) != self.amount.quantize(Decimal('0.01')):
            raise ValidationError(_('Repayment must equal principal portion plus interest portion.'))

        if self.from_account and self.from_account.user_id != self.loan.user_id:
            raise ValidationError({'from_account': _('Selected account does not belong to this user.')})

        prior_paid = self.loan.repayments.exclude(pk=self.pk).aggregate(
            total_principal=models.Sum('principal_portion')
        )['total_principal'] or Decimal('0.00')
        capital_prepaid = (
            self.loan.capital_events
            .filter(subtype__in=LOAN_PAYDOWN_SUBTYPES, date__lte=self.date)      # (a later prepayment is not owed off yet)
            .aggregate(total=models.Sum('amount'))['total']
        ) or Decimal('0.00')
        topped_up = self.loan.topups.filter(date__lte=self.date).aggregate(total=models.Sum('amount'))['total'] or Decimal('0.00')
        remaining_principal = max(
            self.loan.initial_principal + topped_up - prior_paid - capital_prepaid
            - (self.loan.opening_paid_principal or Decimal('0.00')),
            Decimal('0.00'),
        )
        if self.principal_portion > remaining_principal:
            raise ValidationError({'principal_portion': _('Principal portion cannot exceed remaining principal.')})

    def save(self, *args, **kwargs):
        self.full_clean()
        with transaction.atomic():
            old_instance = None
            kept_amount = None  # the amount already applied to the account, when this save leaves it unchanged
            # Handle balance reversal for updates
            if self.pk:
                old_instance = LoanRepayment.objects.select_for_update().get(pk=self.pk)
                if old_instance.from_account_id:
                    old_account = Account.objects.select_for_update().get(pk=old_instance.from_account_id)
                    # Convert old amount to account currency for reversal
                    reversal_amount = old_instance.amount
                    if old_instance.loan.currency != old_account.currency:
                        rate = get_exchange_rate(old_instance.loan.currency, old_account.currency)
                        reversal_amount = (old_instance.amount * rate).quantize(Decimal('0.01'))
                    
                    reversal_amount = _undo_amount('LOAN_REPAYMENT', old_instance.pk, old_account, inflow=False, fallback=reversal_amount)
                    kept_amount = reversal_amount
                    old_account.balance += reversal_amount
                    old_account.save(update_fields=['balance', 'updated_at'])

            # Multi-currency normalization (amount is in loan currency)
            base_currency = self.loan.user.profile.currency
            if self.loan.currency == base_currency:
                self.exchange_rate = Decimal('1.0')
                self.base_amount = self.amount
            else:
                self.exchange_rate = get_exchange_rate(self.loan.currency, base_currency)
                self.base_amount = (self.amount * self.exchange_rate).quantize(Decimal('0.01'))

            super().save(*args, **kwargs)

            # Apply new balance
            if self.from_account:
                locked_account = Account.objects.select_for_update().get(pk=self.from_account_id)
                # Convert current amount to account currency
                apply_amount = self.amount
                if self.loan.currency != locked_account.currency:
                    rate = get_exchange_rate(self.loan.currency, locked_account.currency)
                    apply_amount = (self.amount * rate).quantize(Decimal('0.01'))
                
                if kept_amount is not None and _ledger_inputs_unchanged(old_instance, self):
                    apply_amount = kept_amount
                locked_account.balance -= apply_amount
                locked_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                if old_instance is not None and _ledger_inputs_unchanged(old_instance, self):
                    return None  # nothing the ledger records has changed

                version_token = _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE')
                if old_instance is None:
                    LedgerPostingService.shadow_post_loan_repayment_create(
                        repayment=self,
                        version_token=version_token,
                    )
                else:
                    LedgerPostingService.shadow_post_loan_repayment_update(
                        repayment=self,
                        previous_repayment=old_instance,
                        version_token=version_token,
                    )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='LOAN_REPAYMENT',
                source_id=self.id,
                action='CREATE' if old_instance is None else 'UPDATE',
                payload={
                    'handler': 'loan_repayment_create' if old_instance is None else 'loan_repayment_update',
                    'version_token': _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE'),
                    'loan_repayment': {
                        'loan_id': self.loan_id,
                        'amount': str(self.amount),
                        'principal_portion': str(self.principal_portion),
                        'interest_portion': str(self.interest_portion),
                        'from_account_id': self.from_account_id,
                        'source_id': self.id,
                    },
                    'previous_loan_repayment': {
                        'loan_id': old_instance.loan_id,
                        'amount': str(old_instance.amount),
                        'principal_portion': str(old_instance.principal_portion),
                        'interest_portion': str(old_instance.interest_portion),
                        'from_account_id': old_instance.from_account_id,
                        'source_id': old_instance.id,
                    } if old_instance else None,
                },
            )
            
            FinancialAuditLog.objects.create(
                user=self.loan.user,
                model_name='LoanRepayment',
                object_id=self.id,
                object_uuid=self.uuid,
                action='CREATE' if old_instance is None else 'UPDATE',
                diff={
                    'before': {'amount': str(old_instance.amount)} if old_instance else None,
                    'after': {'amount': str(self.amount)}
                }
            )

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            if self.from_account:
                locked_account = Account.objects.select_for_update().get(pk=self.from_account_id)
                if _already_deleted(self):
                    return 0, {}
                # Convert to account currency for deletion reversal
                apply_amount = self.amount
                if self.loan.currency != locked_account.currency:
                    rate = get_exchange_rate(self.loan.currency, locked_account.currency)
                    apply_amount = (self.amount * rate).quantize(Decimal('0.01'))

                apply_amount = _undo_amount('LOAN_REPAYMENT', self.pk, locked_account, inflow=False, fallback=apply_amount)
                locked_account.balance += apply_amount
                locked_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                LedgerPostingService.shadow_post_loan_repayment_delete(
                    repayment=self,
                    version_token=_build_ledger_version(self, 'DELETE'),
                )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='LOAN_REPAYMENT',
                source_id=self.id,
                action='DELETE',
                payload={
                    'handler': 'loan_repayment_delete',
                    'version_token': _build_ledger_version(self, 'DELETE'),
                    'loan_repayment': {
                        'loan_id': self.loan_id,
                        'amount': str(self.amount),
                        'principal_portion': str(self.principal_portion),
                        'interest_portion': str(self.interest_portion),
                        'from_account_id': self.from_account_id,
                        'source_id': self.id,
                    },
                },
            )
            if getattr(settings, 'SOFT_DELETE_ENABLED', False):
                self.is_deleted = True
                self.deleted_at = timezone.now()
                self.save(update_fields=['is_deleted', 'deleted_at'])

                FinancialAuditLog.objects.create(
                    user=self.loan.user,
                    model_name='LoanRepayment',
                    object_id=self.id,
                    object_uuid=self.uuid,
                    action='DELETE',
                    diff={'deleted': True}
                )
            else:
                super().delete(*args, **kwargs)


class LoanDisbursement(models.Model):
    """The money a lender paid out: the loan amount (or a top-up) arriving in one of the person's accounts.

    The mirror of a repayment: the account is credited and the loan's liability grows by the same amount. Nothing about
    it is income, and it is not an expense, so it never shows in either total. Its amount cannot be edited (delete it
    and record it again): the account's balance and the ledger are changed by exactly the amount that was recorded."""
    LEDGER_FIELDS = ('amount', 'account_id', 'loan_id')
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='disbursements')
    account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, related_name='loan_disbursements',
                                verbose_name=_('Received in account'))
    amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Amount received'))
    # in the person's own currency, as on a repayment: what the Transactions list shows
    exchange_rate = models.DecimalField(max_digits=15, decimal_places=6, default=1.0, verbose_name=_('Exchange Rate'))
    base_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0.0, verbose_name=_('Amount in Base Currency'))
    date = models.DateField(default=timezone.now, verbose_name=_('Date received'))
    note = models.CharField(max_length=120, blank=True, default='', verbose_name=_('Note'))
    created_at = models.DateTimeField(auto_now_add=True)

    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = models.Manager()
    active = SoftDeleteManager()

    class Meta:
        ordering = ['date', 'id']
        indexes = [models.Index(fields=['loan', 'date'], name='loandisb_loan_date_idx')]

    def __str__(self):
        loan_name = getattr(self, 'loan_id', None) and getattr(self.loan, 'name', _('Loan')) or _('Loan')
        return f"{loan_name} received - {self.amount} on {self.date}"

    def clean(self):
        if self.amount is None or self.amount <= 0:
            raise ValidationError({'amount': _('The amount received must be greater than zero.')})
        if self.account_id is None:
            raise ValidationError({'account': _('Choose the account the money arrived in.')})
        if self.account.user_id != self.loan.user_id:
            raise ValidationError({'account': _('Selected account does not belong to this user.')})
        if self.pk:
            old = LoanDisbursement.objects.filter(pk=self.pk).first()
            if old and not _ledger_inputs_unchanged(old, self):
                raise ValidationError(_('To change the amount or the account, delete this entry and record it again.'))

    def _amount_in_account_currency(self, account):
        if self.loan.currency == account.currency:
            return self.amount
        return (self.amount * get_exchange_rate(self.loan.currency, account.currency)).quantize(Decimal('0.01'))

    def save(self, *args, **kwargs):
        self.full_clean()
        with transaction.atomic():
            is_new = self.pk is None
            if is_new:
                base_currency = self.loan.user.profile.currency
                if self.loan.currency == base_currency:
                    self.exchange_rate, self.base_amount = Decimal('1.0'), self.amount
                else:
                    self.exchange_rate = get_exchange_rate(self.loan.currency, base_currency)
                    self.base_amount = (self.amount * self.exchange_rate).quantize(Decimal('0.01'))
            super().save(*args, **kwargs)
            if not is_new:
                return                      # (only the date or the note can change: the account and the ledger stay as they are)

            locked_account = Account.objects.select_for_update().get(pk=self.account_id)
            locked_account.balance += self._amount_in_account_currency(locked_account)
            locked_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService
                LedgerPostingService.shadow_post_loan_disbursement_create(
                    disbursement=self, version_token=_build_ledger_version(self, 'CREATE'))

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='LOAN_DISBURSEMENT',
                source_id=self.id,
                action='CREATE',
                payload={
                    'handler': 'loan_disbursement_create',
                    'version_token': _build_ledger_version(self, 'CREATE'),
                    'loan_disbursement': {
                        'loan_id': self.loan_id, 'amount': str(self.amount), 'account_id': self.account_id,
                        'source_id': self.id,
                    },
                },
            )
            FinancialAuditLog.objects.create(
                user=self.loan.user, model_name='LoanDisbursement', object_id=self.id, object_uuid=self.uuid,
                action='CREATE', diff={'before': None, 'after': {'amount': str(self.amount)}},
            )

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            if self.account_id:
                locked_account = Account.objects.select_for_update().get(pk=self.account_id)
                if _already_deleted(self):
                    return 0, {}
                undo = _undo_amount('LOAN_DISBURSEMENT', self.pk, locked_account, inflow=True,
                                    fallback=self._amount_in_account_currency(locked_account))
                locked_account.balance -= undo
                locked_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService
                LedgerPostingService.shadow_post_loan_disbursement_delete(
                    disbursement=self, version_token=_build_ledger_version(self, 'DELETE'))

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='LOAN_DISBURSEMENT',
                source_id=self.id,
                action='DELETE',
                payload={
                    'handler': 'loan_disbursement_delete',
                    'version_token': _build_ledger_version(self, 'DELETE'),
                    'loan_disbursement': {
                        'loan_id': self.loan_id, 'amount': str(self.amount), 'account_id': self.account_id,
                        'source_id': self.id,
                    },
                },
            )
            if getattr(settings, 'SOFT_DELETE_ENABLED', False):
                self.is_deleted = True
                self.deleted_at = timezone.now()
                super().save(update_fields=['is_deleted', 'deleted_at'])
                FinancialAuditLog.objects.create(
                    user=self.loan.user, model_name='LoanDisbursement', object_id=self.id, object_uuid=self.uuid,
                    action='DELETE', diff={'deleted': True},
                )
            else:
                super().delete(*args, **kwargs)


class DeletionRequestAuditLog(models.Model):
    email = models.EmailField()
    username = models.CharField(max_length=150)
    requested_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Deletion request for {self.username} ({self.email}) at {self.requested_at}"

class CapitalEvent(models.Model):
    LEDGER_FIELDS = ('amount', 'currency', 'account_id', 'include_in_net_worth', 'subtype')
    """
    A large, one-off financial event (e.g., home-loan down payment, big medical bill)
    that is intentionally excluded from regular analytics / budget tracking by default
    so it doesn't distort monthly spending trends, while still being reflected in
    cash flow and net-worth calculations.

    Schema decision: separate table (not a flag on Expense) so that:
      - analytics / budget exclusion logic stays clean without per-query branching;
      - distinct fields (subtype, linked_loan, exclude_* flags) never pollute Expense;
      - tier limits on Expense.can_add_expense() are unaffected;
      - type conversion between CapitalEvent <-> Expense is a clear data copy, not a flag flip.
    """
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    SUBTYPE_CHOICES = CAPITAL_SUBTYPE_CHOICES

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='capital_events')
    amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_('Amount'))
    date = models.DateField(verbose_name=_('Date'))
    subtype = models.CharField(
        max_length=30,
        choices=SUBTYPE_CHOICES,
        default='other',
        verbose_name=_('Subtype'),
    )
    note = models.TextField(blank=True, default='', verbose_name=_('Note'))
    # Optional: which of the user's own categories this belongs to in category reports (for example a
    # laptop under "Electronics"). Empty means the event is reported under its subtype name.
    category = models.CharField(max_length=255, blank=True, default='', verbose_name=_('Category'))

    # Optional link to an existing Loan record
    linked_loan = models.ForeignKey(
        Loan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='capital_events',
        verbose_name=_('Linked Loan'),
    )

    # Of a loan prepayment: what the lump sum does to the loan. 'term' keeps the EMI and the loan ends sooner (the usual
    # way), 'emi' keeps the end date and the EMI comes down. The figures are kept so deleting the prepayment puts them back.
    PREPAY_EFFECT_CHOICES = [('term', _('Shorten the loan (keep my EMI)')), ('emi', _('Lower my EMI (keep the end date)'))]
    prepay_effect = models.CharField(max_length=4, choices=PREPAY_EFFECT_CHOICES, blank=True, default='', verbose_name=_('What the prepayment changes'))
    prepay_months_cut = models.PositiveIntegerField(default=0)
    prepay_emi_before = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    prepay_emi_after = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)

    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default='₹', verbose_name=_('Currency'))
    exchange_rate = models.DecimalField(max_digits=15, decimal_places=6, default=Decimal('1.0'), verbose_name=_('Exchange Rate'))
    base_amount = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal('0.00'), verbose_name=_('Amount in Base Currency'))

    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='capital_events',
        verbose_name=_('Account'),
    )

    # Analytical flags (default: excluded from averages / budget, included in cash flow)
    exclude_from_averages = models.BooleanField(default=True, verbose_name=_('Exclude from Averages & Trends'))
    exclude_from_budget = models.BooleanField(default=True, verbose_name=_('Exclude from Budget'))
    include_in_net_worth = models.BooleanField(default=True, verbose_name=_('Include in Cash Flow / Net Worth'))

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = models.Manager()
    active = SoftDeleteManager()

    class Meta:
        indexes = [
            models.Index(fields=['user', 'date']),
            models.Index(fields=['user', 'subtype']),
            models.Index(fields=['linked_loan']),
        ]
        ordering = ['-date']

    def __str__(self):
        return f"{self.date} – {self.get_subtype_display()} – {self.currency}{self.amount}"

    @property
    def account_sign(self) -> int:
        """+1 if this event adds to its account (a gift received), -1 if it takes from it."""
        return capital_account_sign(self.subtype)

    @property
    def report_category(self):
        """The name this event goes under in category reports: its category, else its subtype name."""
        return self.category or str(self.get_subtype_display())

    def save(self, *args, **kwargs):
        with transaction.atomic():
            old_instance = None
            kept_amount = None  # the amount already applied to the account, when this save leaves it unchanged
            if self.pk:
                # Do not join nullable account relation under FOR UPDATE (unsupported on Postgres outer joins).
                old_instance = CapitalEvent.objects.select_related(None).select_for_update().get(pk=self.pk)
                if old_instance.account_id and old_instance.include_in_net_worth:
                    old_account = Account.objects.select_for_update().get(pk=old_instance.account_id)
                    reversal_amount = old_instance.amount
                    if old_instance.currency != old_account.currency:
                        rate = get_exchange_rate(old_instance.currency, old_account.currency)
                        reversal_amount = (old_instance.amount * rate).quantize(Decimal('0.01'))
                    reversal_amount = _undo_amount('CAPITAL_EVENT', old_instance.pk, old_account,
                                                   inflow=old_instance.account_sign > 0, fallback=reversal_amount)
                    kept_amount = reversal_amount
                    old_account.balance -= old_instance.account_sign * reversal_amount      # (takes back what it did)
                    old_account.save(update_fields=['balance', 'updated_at'])

            # Multi-currency normalisation
            base_currency = self.user.profile.currency
            if self.currency == base_currency:
                self.exchange_rate = Decimal('1.0')
                self.base_amount = self.amount
            else:
                self.exchange_rate = get_exchange_rate(self.currency, base_currency)
                self.base_amount = (self.amount * self.exchange_rate).quantize(Decimal('0.01'))

            super().save(*args, **kwargs)

            if self.account and self.include_in_net_worth:
                locked_account = Account.objects.select_for_update().get(pk=self.account_id)
                apply_amount = self.amount
                if self.currency != locked_account.currency:
                    rate = get_exchange_rate(self.currency, locked_account.currency)
                    apply_amount = (self.amount * rate).quantize(Decimal('0.01'))
                if kept_amount is not None and _ledger_inputs_unchanged(old_instance, self):
                    apply_amount = kept_amount
                locked_account.balance += self.account_sign * apply_amount
                locked_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                if old_instance is not None and _ledger_inputs_unchanged(old_instance, self):
                    return None  # nothing the ledger records has changed

                version_token = _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE')
                if old_instance is None:
                    LedgerPostingService.shadow_post_capital_event_create(
                        event=self,
                        version_token=version_token,
                    )
                else:
                    LedgerPostingService.shadow_post_capital_event_update(
                        event=self,
                        previous_event=old_instance,
                        version_token=version_token,
                    )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='CAPITAL_EVENT',
                source_id=self.id,
                action='CREATE' if old_instance is None else 'UPDATE',
                payload={
                    'handler': 'capital_event_create' if old_instance is None else 'capital_event_update',
                    'version_token': _build_ledger_version(self, 'CREATE' if old_instance is None else 'UPDATE'),
                    'capital_event': {
                        'user_id': self.user_id,
                        'amount': str(self.amount),
                        'currency': self.currency,
                        'subtype': self.subtype,
                        'account_id': self.account_id,
                        'include_in_net_worth': self.include_in_net_worth,
                        'source_id': self.id,
                    },
                },
            )
            
            FinancialAuditLog.objects.create(
                user=self.user,
                model_name='CapitalEvent',
                object_id=self.id,
                object_uuid=self.uuid,
                action='CREATE' if old_instance is None else 'UPDATE',
                diff={
                    'before': {'amount': str(old_instance.amount)} if old_instance else None,
                    'after': {'amount': str(self.amount)}
                }
            )

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            if self.account and self.include_in_net_worth:
                locked_account = Account.objects.select_for_update().get(pk=self.account_id)
                if _already_deleted(self):
                    return 0, {}
                apply_amount = self.amount
                if self.currency != locked_account.currency:
                    rate = get_exchange_rate(self.currency, locked_account.currency)
                    apply_amount = (self.amount * rate).quantize(Decimal('0.01'))
                apply_amount = _undo_amount('CAPITAL_EVENT', self.pk, locked_account, inflow=self.account_sign > 0,
                                            fallback=apply_amount)
                locked_account.balance -= self.account_sign * apply_amount      # (takes back what it did)
                locked_account.save(update_fields=['balance', 'updated_at'])

            def _post_shadow_entry():
                from .ledger_service import LedgerPostingService

                LedgerPostingService.shadow_post_capital_event_delete(
                    event=self,
                    version_token=_build_ledger_version(self, 'DELETE'),
                )

            _run_ledger_shadow(
                _post_shadow_entry,
                source_type='CAPITAL_EVENT',
                source_id=self.id,
                action='DELETE',
                payload={
                    'handler': 'capital_event_delete',
                    'version_token': _build_ledger_version(self, 'DELETE'),
                    'capital_event': {
                        'user_id': self.user_id,
                        'amount': str(self.amount),
                        'currency': self.currency,
                        'subtype': self.subtype,
                        'account_id': self.account_id,
                        'include_in_net_worth': self.include_in_net_worth,
                        'source_id': self.id,
                    },
                },
            )
            if getattr(settings, 'SOFT_DELETE_ENABLED', False):
                self.is_deleted = True
                self.deleted_at = timezone.now()
                self.save(update_fields=['is_deleted', 'deleted_at'])
                
                FinancialAuditLog.objects.create(
                    user=self.user,
                    model_name='CapitalEvent',
                    object_id=self.id,
                    object_uuid=self.uuid,
                    action='DELETE',
                    diff={'deleted': True}
                )
            else:
                super().delete(*args, **kwargs)


class FinancialFlow(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='financial_flows')
    flow_key = models.CharField(max_length=64)
    spec = models.JSONField(default=dict)
    idempotency_key = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'idempotency_key'],
                name='unique_flow_idempotency',
            )
        ]
        indexes = [
            models.Index(fields=['user', 'idempotency_key']),
        ]

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            for created in self.created_objects.select_related('content_type').order_by('created_at', 'id'):
                content_object = created.content_object
                if content_object is not None:
                    content_object.delete()
            super().delete(*args, **kwargs)


class FlowCreatedObject(models.Model):
    flow = models.ForeignKey(FinancialFlow, on_delete=models.CASCADE, related_name='created_objects')
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveBigIntegerField()
    content_object = GenericForeignKey('content_type', 'object_id')
    step_key = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Holding(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='holdings')
    instrument_name = models.CharField(max_length=255)
    INSTRUMENT_TYPES = [
        ('MF', 'Mutual Fund'),
        ('STOCK', 'Stock'),
        ('NPS', 'NPS'),
        ('PPF', 'PPF'),
        ('EPF', 'EPF'),
        ('RD', 'Recurring Deposit'),
        ('OTHER', 'Other'),
    ]
    instrument_type = models.CharField(max_length=20, choices=INSTRUMENT_TYPES, default='OTHER')
    units = models.DecimalField(max_digits=15, decimal_places=6, null=True, blank=True)
    avg_cost = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default='₹')
    is_active = models.BooleanField(default=True)
    scheme_code = models.CharField(max_length=50, null=True, blank=True, db_index=True)
    isin = models.CharField(max_length=50, null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            # Backs the filter on active holdings per account in net-worth computation
            models.Index(fields=['account', 'is_active'], name='holding_account_active_idx'),
            models.Index(fields=['scheme_code', 'is_active'], name='holding_scheme_active_idx'),
        ]

    @property
    def cost_basis(self):
        units = self.units or Decimal('0.00')
        avg_cost = self.avg_cost or Decimal('0.00')
        return (units * avg_cost).quantize(Decimal('0.01'))

    def __str__(self):
        return f"{self.instrument_name} in {self.account.name}"


class HoldingTransaction(models.Model):
    """One purchase (or sale) of a holding. The holding's units and average cost are always worked out from
    these rows (see holdings_service.recompute), so how much went into each fund is never a guess.

    A purchase may be tied to the Transfer that funded it; deleting that transfer removes the purchase."""
    BUY = 'BUY'
    SELL = 'SELL'
    # A correction to the totals: signed units and amount, so they match the statement. No money moves and no price.
    ADJUST = 'ADJ'
    KIND_CHOICES = [(BUY, 'Buy'), (SELL, 'Sell'), (ADJUST, 'Correction')]

    holding = models.ForeignKey(Holding, on_delete=models.CASCADE, related_name='transactions')
    kind = models.CharField(max_length=4, choices=KIND_CHOICES, default=BUY)
    date = models.DateField(default=timezone.localdate)
    units = models.DecimalField(max_digits=15, decimal_places=6, null=True, blank=True,
                                help_text='Empty while waiting for the NAV')
    price = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True,
                                help_text='Price (NAV) per unit')
    amount = models.DecimalField(max_digits=15, decimal_places=2, help_text='Money in (buy) or out (sell)')
    CONFIRMED, ESTIMATED, PENDING = 'CONFIRMED', 'ESTIMATED', 'PENDING'
    STATUS_CHOICES = [(CONFIRMED, 'Confirmed'), (ESTIMATED, 'Estimated from the NAV'),
                      (PENDING, 'Waiting for the NAV')]
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=CONFIRMED)
    nav_date = models.DateField(null=True, blank=True, help_text='Date of the NAV the units were priced at')
    stamp_duty = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    before_cutoff = models.BooleanField(default=True, help_text='Money reached the fund before the cut-off time')
    transfer = models.ForeignKey('Transfer', null=True, blank=True, on_delete=models.CASCADE,
                                 related_name='holding_allocations')
    note = models.CharField(max_length=120, blank=True, default='')
    # A sale turns a holding into cash. The ledger of the account only knows money in and out, so the profit (or
    # loss) of the sale is recorded in it too: as Investment Returns income, or as a capital event. They are kept
    # in step with the sale by holdings_service.recompute and removed with it.
    realized_income = models.OneToOneField('Income', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    realized_loss = models.OneToOneField('CapitalEvent', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date', 'id']
        indexes = [models.Index(fields=['holding', 'date'], name='holdtx_holding_date_idx')]

    def __str__(self):
        return f"{self.kind} {self.units} of {self.holding.instrument_name} on {self.date}"


class Valuation(models.Model):
    holding = models.ForeignKey(Holding, on_delete=models.CASCADE, related_name='valuations')
    value = models.DecimalField(max_digits=15, decimal_places=2)
    as_of_date = models.DateField(default=timezone.now)
    unit_nav = models.DecimalField(max_digits=15, decimal_places=6, null=True, blank=True)
    source = models.CharField(max_length=100, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def value_for(self, units):
        """The holding's value from this valuation. One made from a unit price follows the units held now, so
        changing the units does not leave the old total in place until the next price update; one entered by
        hand as a total is used as it is."""
        if self.unit_nav is not None and units:
            return (Decimal(units) * self.unit_nav).quantize(Decimal('0.01'))
        return self.value

    class Meta:
        ordering = ['-as_of_date', '-created_at']
        indexes = [
            # Backs the DISTINCT ON (holding_id) query in LedgerReadService.get_net_worth
            models.Index(fields=['holding', 'as_of_date'], name='val_holding_date_idx'),
        ]

    def __str__(self):
        return f"{self.holding.instrument_name} - {self.value} on {self.as_of_date}"


class RecurringFundSplit(models.Model):
    """How much of a recurring transfer into an investment account buys each fund (a SIP split). Every time the
    transfer is posted, each row becomes a purchase of its fund; what the rows leave out stays as cash."""
    recurring = models.ForeignKey('RecurringTransaction', on_delete=models.CASCADE, related_name='fund_splits')
    holding = models.ForeignKey(Holding, on_delete=models.CASCADE, related_name='recurring_splits')
    amount = models.DecimalField(max_digits=15, decimal_places=2)

    class Meta:
        ordering = ['id']
        constraints = [models.UniqueConstraint(fields=['recurring', 'holding'], name='recurring_fund_split_unique')]

    def __str__(self):
        return f"{self.holding.instrument_name}: {self.amount}"


class MarketHoliday(models.Model):
    """A day with no NAV and no allotment (a market or AMC holiday that is not a weekend or a fixed-date
    holiday already known to nav_rules). Maintained in the admin."""
    date = models.DateField(unique=True)
    name = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ['date']

    def __str__(self):
        return f"{self.date} {self.name}".strip()


class FundNAVHistory(models.Model):
    """Published NAV of a scheme on a date, kept so a purchase can be priced at the right day's NAV."""
    scheme_code = models.CharField(max_length=50, db_index=True)
    nav_date = models.DateField()
    nav = models.DecimalField(max_digits=18, decimal_places=6)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['scheme_code', 'nav_date'], name='fund_nav_history_unique')]
        indexes = [models.Index(fields=['scheme_code', 'nav_date'], name='fund_nav_hist_lookup_idx')]

    def __str__(self):
        return f"{self.scheme_code} {self.nav_date} {self.nav}"


class FundNAVCache(models.Model):
    """
    SPEC §3a: Explicitly justified model to deduplicate NAV fetches across users.
    If 500 users hold the same scheme, the daily fetch job queries the provider ONCE.
    """
    scheme_code = models.CharField(max_length=50, unique=True, db_index=True)
    scheme_name = models.CharField(max_length=255, null=True, blank=True)
    isin = models.CharField(max_length=50, null=True, blank=True, db_index=True)
    latest_nav = models.DecimalField(max_digits=15, decimal_places=4, null=True, blank=True)
    nav_as_of_date = models.DateField(null=True, blank=True)
    last_fetch_attempt_at = models.DateTimeField(null=True, blank=True)
    last_fetch_error = models.TextField(null=True, blank=True)
    consecutive_failure_count = models.IntegerField(default=0)
    history_from = models.DateField(null=True, blank=True, help_text='FundNAVHistory is complete from this date')
    history_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Fund NAV Cache'
        verbose_name_plural = 'Fund NAV Caches'

    def __str__(self):
        return f"{self.scheme_code} - {self.scheme_name or 'Unknown'} ({self.latest_nav})"


class AMFIScheme(models.Model):
    """
    Local search mirror for AMFI scheme list (code + name + ISIN).
    Used purely for fund-search autocomplete UX when populating Holding.scheme_code.
    Distinct from FundNAVCache (which stores cached NAV values).
    """
    scheme_code = models.CharField(max_length=50, unique=True, db_index=True)
    scheme_name = models.CharField(max_length=255, db_index=True)
    isin = models.CharField(max_length=50, null=True, blank=True, db_index=True)

    class Meta:
        verbose_name = 'AMFI Scheme'
        verbose_name_plural = 'AMFI Schemes'
        indexes = [
            models.Index(fields=['scheme_name'], name='amfi_scheme_name_idx'),
        ]

    def __str__(self):
        return f"{self.scheme_code} - {self.scheme_name}"


class PhysicalAsset(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='physical_assets')
    name = models.CharField(max_length=255)
    ASSET_CLASSES = [
        ('REAL_ESTATE', 'Real Estate'),
        ('VEHICLE', 'Vehicle'),
        ('GOLD', 'Gold/Jewelry'),
        ('INSURANCE', 'Insurance Policy'),
        ('OTHER', 'Other'),
    ]
    asset_class = models.CharField(max_length=20, choices=ASSET_CLASSES, default='OTHER')
    acquisition_cost = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    acquisition_date = models.DateField(null=True, blank=True)
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default='₹')
    policy_number = models.CharField(max_length=100, null=True, blank=True, verbose_name=_('Policy Number'))
    premium_amount = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True, verbose_name=_('Premium Amount'))
    PREMIUM_FREQUENCY_CHOICES = [
        ('ANNUAL', _('Annual')),
        ('SEMI_ANNUAL', _('Semi-Annual')),
        ('QUARTERLY', _('Quarterly')),
        ('MONTHLY', _('Monthly')),
    ]
    premium_frequency = models.CharField(
        max_length=20, choices=PREMIUM_FREQUENCY_CHOICES, null=True, blank=True,
        verbose_name=_('Premium Frequency'),
    )
    policy_start_date = models.DateField(null=True, blank=True, verbose_name=_('Policy Start Date'))
    POLICY_TYPE_CHOICES = [
        ('SAVINGS', _('Savings / endowment (pays back on maturity)')),
        ('PROTECTION', _('Pure protection (term / health, no payout)')),
    ]
    # the same two choices in words short enough for a phone-width select
    POLICY_TYPE_SHORT_CHOICES = [
        ('SAVINGS', _('Savings / endowment')),
        ('PROTECTION', _('Pure protection')),
    ]
    policy_type = models.CharField(
        max_length=12, choices=POLICY_TYPE_CHOICES, default='SAVINGS',
        verbose_name=_('Policy Type'),
        help_text=_('Savings policies count the premiums paid as their value; pure protection policies are worth nothing.'),
    )
    sum_assured = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True, verbose_name=_('Sum Assured'))
    # Who the policy covers, as names ("Arjun, Priya"). Shown to family only when the owner shares the policy.
    covers = models.CharField(max_length=255, blank=True, verbose_name=_('Covers'))
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        linked_acc = (
            self.linked_accounts.all()[0]
            if hasattr(self, '_prefetched_objects_cache') and 'linked_accounts' in self._prefetched_objects_cache and self.linked_accounts.all()
            else self.linked_accounts.filter(is_active=True).first()
        )
        display_name = linked_acc.name if linked_acc else self.name
        if self.policy_number:
            return f"{display_name} ({self.policy_number})"
        return display_name


class AssetValuation(models.Model):
    asset = models.ForeignKey(PhysicalAsset, on_delete=models.CASCADE, related_name='valuations')
    value = models.DecimalField(max_digits=15, decimal_places=2)
    as_of_date = models.DateField(default=timezone.now)
    source = models.CharField(max_length=100, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-as_of_date', '-created_at']
        indexes = [
            # Backs the DISTINCT ON (asset_id) query in LedgerReadService.get_net_worth
            models.Index(fields=['asset', 'as_of_date'], name='assetval_asset_date_idx'),
        ]

    def __str__(self):
        return f"{self.asset.name} - {self.value} on {self.as_of_date}"


class NetWorthSnapshot(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='net_worth_snapshots')
    as_of_date = models.DateField(default=timezone.now)
    total_net_worth = models.DecimalField(max_digits=15, decimal_places=2)
    total_assets = models.DecimalField(max_digits=15, decimal_places=2)
    total_liabilities = models.DecimalField(max_digits=15, decimal_places=2)
    breakdown = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'as_of_date'], name='unique_net_worth_snapshot')
        ]
        indexes = [
            models.Index(fields=['user', 'as_of_date']),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.total_net_worth} on {self.as_of_date}"


class FXRate(models.Model):
    from_currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES)
    to_currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES)
    rate = models.DecimalField(max_digits=15, decimal_places=6)
    as_of_date = models.DateField(default=timezone.now)
    source = models.CharField(max_length=100, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['from_currency', 'to_currency', 'as_of_date'], name='unique_fx_rate')
        ]

    def __str__(self):
        return f"{self.from_currency} to {self.to_currency} - {self.rate} on {self.as_of_date}"


class ConsentEvent(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='consent_events')
    action = models.CharField(max_length=20) # GRANTED, WITHDRAWN, UPDATED
    purpose = models.CharField(max_length=100, null=True, blank=True)
    consent_version = models.CharField(max_length=50)
    timestamp = models.DateTimeField(default=timezone.now)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(null=True, blank=True)

    def __str__(self):
        return f"{self.user.username} {self.action} on {self.timestamp}"


class LoanScheduleInstallment(models.Model):
    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='schedule_installments')
    installment_no = models.PositiveIntegerField()
    due_date = models.DateField()
    scheduled_principal = models.DecimalField(max_digits=15, decimal_places=2)
    scheduled_interest = models.DecimalField(max_digits=15, decimal_places=2)
    scheduled_balance = models.DecimalField(max_digits=15, decimal_places=2)
    is_paid = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['loan', 'installment_no'], name='unique_loan_installment')
        ]
        ordering = ['due_date']

    def __str__(self):
        return f"Installment {self.installment_no} for {self.loan.name}"

class ImportBatch(models.Model):
    """One file imported into one account. Every expense it created points back here, so an import can be listed,
    its skipped rows downloaded, and the whole import undone."""
    IMPORTING, ACTIVE, UNDOING, UNDONE = 'IMPORTING', 'ACTIVE', 'UNDOING', 'UNDONE'
    STATUS_CHOICES = [(IMPORTING, _('Not finished')), (ACTIVE, _('Imported')), (UNDOING, _('Being undone')),
                      (UNDONE, _('Undone'))]

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='import_batches')
    account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, related_name='import_batches')
    file_name = models.CharField(max_length=255)
    file_hash = models.CharField(max_length=64, blank=True)
    currency = models.CharField(max_length=5)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=ACTIVE)
    created_at = models.DateTimeField(default=timezone.now)
    undone_at = models.DateTimeField(null=True, blank=True)
    total_rows = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    duplicate_count = models.PositiveIntegerField(default=0)
    credit_count = models.PositiveIntegerField(default=0)
    error_count = models.PositiveIntegerField(default=0)
    limit_count = models.PositiveIntegerField(default=0)
    excluded_count = models.PositiveIntegerField(default=0)
    possible_count = models.PositiveIntegerField(default=0)     # rows that looked like an expense already there
    transfer_count = models.PositiveIntegerField(default=0)     # transfers between own accounts recorded
    income_count = models.PositiveIntegerField(default=0)       # money-in rows recorded as income
    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    report = models.JSONField(default=list, blank=True)     # the rows that were not imported, and why

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['user', '-created_at'], name='importbatch_user_created_idx')]

    def __str__(self):
        return f"{self.file_name} ({self.created_at:%Y-%m-%d})"


class ImportLock(models.Model):
    """One row per person while an import runs, so a double click, a second tab or a second worker cannot import
    the same file twice at once. It lives in the database (not in a worker's memory), so it holds across workers
    and restarts, and a stale one expires by itself."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='import_lock')
    acquired_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"import lock for user {self.user_id} since {self.acquired_at:%H:%M:%S}"


class FinancialAuditLog(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='audit_logs')
    model_name = models.CharField(max_length=50)
    object_id = models.IntegerField()
    object_uuid = models.UUIDField(null=True, blank=True)
    action = models.CharField(max_length=20) # CREATE, UPDATE, DELETE
    timestamp = models.DateTimeField(default=timezone.now)
    diff = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['user', 'model_name', 'timestamp'], name='auditlog_user_model_idx'),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.action} on {self.model_name} {self.object_id}"


class Activity(models.Model):
    """One line of Settings, Activity: something the person did, or an assistant did for them. Kept for a year. Written and
    explained in expenses/activity.py; the words are made in expenses/activity_page.py."""
    ACTION_CHOICES = [('ADD', _('Added')), ('CHANGE', _('Changed')), ('DELETE', _('Deleted')), ('SIGNIN', _('Signed in')),
                      ('CLOSE', _('Closed')), ('REOPEN', _('Reopened'))]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='activity')
    created_at = models.DateTimeField(default=timezone.now)
    date = models.DateField()                                   # the person's own day
    action = models.CharField(max_length=6, choices=ACTION_CHOICES)
    kind = models.CharField(max_length=20)
    title = models.CharField(max_length=200, blank=True)
    target = models.CharField(max_length=40, blank=True)        # what it can be opened by
    facts = models.JSONField(default=dict, blank=True)          # {'set': {...}, 'was': {...}, 'currency': '₹'}
    device = models.CharField(max_length=60, blank=True)
    by = models.CharField(max_length=100, blank=True)           # the assistant

    class Meta:
        ordering = ['-created_at', '-id']
        verbose_name_plural = 'activity'
        indexes = [models.Index(fields=['user', '-created_at'], name='activity_user_at_idx'),
                   models.Index(fields=['created_at'], name='activity_at_idx')]

    def __str__(self):
        return f'{self.action} {self.kind} {self.created_at:%Y-%m-%d %H:%M}'


def invalidate_announcement_cache():
    try:
        from django.core.cache import cache
        cache.delete_many([
            'active_announcement_ANONYMOUS',
            'active_announcement_FREE',
            'active_announcement_PLUS',
            'active_announcement_PRO',
            'active_announcement_ALL',
        ])
    except Exception:
        pass


class Announcement(models.Model):
    AUDIENCE_CHOICES = [('ALL', 'All users'), ('PAID', 'Paid tiers'), ('FREE', 'Free tier')]
    STATUS_CHOICES = [('DRAFT', 'Draft'), ('QUEUED', 'Queued'), ('SENDING', 'Sending'), ('SENT', 'Sent')]

    title = models.CharField(max_length=255)
    body = models.TextField(help_text="Markdown")
    image = models.FileField(upload_to='announcements/%Y/%m/', blank=True, null=True)
    audience = models.CharField(max_length=10, choices=AUDIENCE_CHOICES, default='ALL')
    send_push = models.BooleanField(default=False)
    send_email = models.BooleanField(default=False)
    show_modal = models.BooleanField(default=False)
    show_in_notifications = models.BooleanField(
        default=True, help_text="When it is sent, also add it to each person's Notifications, where it stays for 30 days (or until it expires).")
    cta_link = models.CharField(max_length=500, blank=True)
    cta_text = models.CharField(max_length=100, blank=True, default='Try it now')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='DRAFT')
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    def clean(self):
        super().clean()
        if self.image:
            ext = os.path.splitext(self.image.name)[1].lower()
            allowed = ['.png', '.jpg', '.jpeg', '.gif', '.webp']
            if ext not in allowed:
                raise ValidationError({'image': f"Unsupported image extension '{ext}'. Allowed extensions are: {', '.join(allowed)}"})

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        invalidate_announcement_cache()

    def delete(self, *args, **kwargs):
        super().delete(*args, **kwargs)
        invalidate_announcement_cache()

    def __str__(self):
        return self.title


class AnnouncementDelivery(models.Model):
    """What one person has been sent of an announcement, so that sending can stop half-way and be taken up again. A time is written
    just before the message goes, and taken back if it could not be sent: nobody is sent the same one twice."""
    announcement = models.ForeignKey(Announcement, on_delete=models.CASCADE, related_name='deliveries')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='+')
    push_at = models.DateTimeField(null=True, blank=True)
    push_tries = models.PositiveSmallIntegerField(default=0)        # (that failed)
    email_at = models.DateTimeField(null=True, blank=True)
    email_tries = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['announcement', 'user'], name='one_delivery_each')]


class OnboardingState(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='onboarding_state')
    current_step = models.IntegerField(default=1)  # 1, 2, 3, or 4 (final)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    # Step 1
    persona = models.CharField(max_length=20, blank=True, null=True)
    step1_skipped = models.BooleanField(default=False)

    # Step 2
    salary_day = models.IntegerField(null=True, blank=True)  # 1-31, 32=last day
    salary_amount = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    balance_now = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    bank_chip = models.CharField(max_length=100, blank=True, null=True)
    auto_log_salary = models.BooleanField(default=True)
    account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, blank=True, related_name='onboarding_states')
    income = models.ForeignKey('Income', on_delete=models.SET_NULL, null=True, blank=True, related_name='onboarding_states')
    recurring_transaction = models.ForeignKey(RecurringTransaction, on_delete=models.SET_NULL, null=True, blank=True, related_name='onboarding_states')
    step2_skipped = models.BooleanField(default=False)

    # Step 3
    expense = models.ForeignKey('Expense', on_delete=models.SET_NULL, null=True, blank=True, related_name='onboarding_states')
    step3_skipped = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"OnboardingState({self.user.username}, step={self.current_step})"


class OnboardingEvent(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='onboarding_events')
    event = models.CharField(max_length=80)
    properties = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['user', 'event', 'created_at'], name='onboarding_evt_user_idx'),
            models.Index(fields=['event', 'created_at'], name='onboarding_evt_name_idx'),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.event} ({self.created_at.strftime('%Y-%m-%d %H:%M')})"


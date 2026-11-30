"""Ledger postings that outlive the thing they were posted for.

A deleted transaction normally leaves two entries (the posting and its reversal) that cancel out, so a missing source
alone proves nothing. An orphan is a deleted source whose entries do NOT cancel: money the ledger still holds for
something that no longer exists. `reverse_orphan` posts one entry that cancels what is left.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.apps import apps
from django.db import transaction

from .models import JournalEntry, JournalLine, LedgerAccount

ZERO = Decimal('0.00')

SOURCE_MODELS = {
    'EXPENSE': 'Expense',
    'INCOME': 'Income',
    'TRANSFER': 'Transfer',
    'LOAN_REPAYMENT': 'LoanRepayment',
    'LOAN_DISBURSEMENT': 'LoanDisbursement',
    'GOAL_CONTRIBUTION': 'GoalContribution',
    'CAPITAL_EVENT': 'CapitalEvent',
    'ADJUSTMENT': 'Account',        # an adjustment is tied to an Account id
}


@dataclass
class LedgerLeftover:
    """What one ledger account still holds for a source that is gone (debit positive, credit negative)."""
    ledger_account_id: int
    amount: Decimal
    base_amount: Decimal
    currency: str
    account_ref_id: object = None


@dataclass
class Orphan:
    source_type: str
    source_id: int
    user_id: int
    leftovers: list = field(default_factory=list)

    @property
    def size(self):
        return sum((abs(item.amount) for item in self.leftovers), ZERO) / 2

    @property
    def account_ids(self):
        return sorted({item.account_ref_id for item in self.leftovers if item.account_ref_id})


def find_orphans(*, user_id=None):
    """Every orphan, optionally for one user."""
    found = []
    for source_type, model_name in SOURCE_MODELS.items():
        Model = apps.get_model('expenses', model_name)
        entries = JournalEntry.objects.filter(source_type=source_type, status='POSTED')
        if user_id is not None:
            entries = entries.filter(user_id=user_id)
        source_ids = set(entries.values_list('source_id', flat=True).distinct())
        if not source_ids:
            continue
        missing = source_ids - set(Model.objects.filter(pk__in=source_ids).values_list('pk', flat=True))
        if not missing:
            continue

        net = defaultdict(dict)
        owner = {}
        lines = JournalLine.objects.filter(
            journal_entry__source_type=source_type, journal_entry__source_id__in=missing, journal_entry__status='POSTED',
        ).values('journal_entry__source_id', 'journal_entry__user_id', 'ledger_account_id', 'direction', 'amount',
                 'base_amount', 'currency', 'account_ref_id')
        for line in lines:
            sign = 1 if line['direction'] == 'DEBIT' else -1
            source_id = line['journal_entry__source_id']
            owner[source_id] = line['journal_entry__user_id']
            slot = net[source_id].setdefault(line['ledger_account_id'], LedgerLeftover(
                line['ledger_account_id'], ZERO, ZERO, line['currency'], line['account_ref_id']))
            slot.amount += sign * line['amount']
            slot.base_amount += sign * line['base_amount']
            slot.account_ref_id = slot.account_ref_id or line['account_ref_id']

        for source_id in sorted(missing):
            leftovers = [item for item in net[source_id].values() if item.amount != 0]
            if leftovers:
                found.append(Orphan(source_type, source_id, owner[source_id], leftovers))
    return found


def reverse_orphan(orphan):
    """Post one entry that cancels what the orphan still holds. Safe to repeat: once it has landed the orphan nets to
    nothing, and the entry is keyed on what it cancels. Returns True when an entry was posted."""
    from .ledger_service import LedgerPostingService

    with transaction.atomic():
        # Look again under the transaction: the source must still be gone and the leftovers unchanged.
        current = [o for o in find_orphans(user_id=orphan.user_id)
                   if (o.source_type, o.source_id) == (orphan.source_type, orphan.source_id)]
        if not current:
            return False
        leftovers = current[0].leftovers
        lines = []
        for item in leftovers:
            lines.append(JournalLine(
                ledger_account=LedgerAccount.objects.get(pk=item.ledger_account_id),
                direction='CREDIT' if item.amount > 0 else 'DEBIT',
                amount=abs(item.amount),
                currency=item.currency,
                fx_rate_to_base=(abs(item.base_amount) / abs(item.amount)).quantize(Decimal('0.000001')),
                base_amount=abs(item.base_amount),
                account_ref_id=item.account_ref_id,
            ))
        signature = '-'.join(f'{i.ledger_account_id}:{i.amount}' for i in sorted(leftovers, key=lambda i: i.ledger_account_id))
        user = JournalEntry.objects.filter(user_id=orphan.user_id).first().user
        _entry, created = LedgerPostingService._create_entry(
            user=user,
            source_type=orphan.source_type,
            source_id=orphan.source_id,
            idempotency_key=f'ORPHAN-REVERSAL-{orphan.source_type}-{orphan.source_id}-{signature}'[:255],
            description=f'Reversal of postings left behind by a deleted {orphan.source_type.lower()}',
            metadata={'kind': 'ORPHAN_REVERSAL'},
            lines=lines,
            status='POSTED',
        )
        return created

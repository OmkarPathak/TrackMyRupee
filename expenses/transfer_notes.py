"""What moving money does that a person would not expect: refused when the books would be wrong, said when they only may be.

- Into a loan's account: what is owed comes from the loan's own repayments, so the money would leave the bank and lower nothing.
- Out of a loan's account: the same the other way, the bank would have more and no more would be owed.
- Into an FD that has its whole principal: an FD takes no more, so its value does not change.
- Out of a deposit or investment, more than it is worth here: allowed (a sale at a profit, interest that was not recorded).
"""
from decimal import Decimal

from django.utils import timezone
from django.utils.translation import gettext as _

from .account_types import STRATEGY, strategy_for

ONE = Decimal('1')          # (a bank rounds otherwise than the app does)


def is_a_loans_account(account) -> bool:
    return bool(account and account.linked_loan_id and strategy_for(account.account_type) == STRATEGY.LOAN_OUTSTANDING)


def loan_refusal(account) -> str:
    return _('%(account)s is a loan: moving money into it would not lower what you owe. Record a repayment on the loan instead.') % {'account': account.name}


def loan_out_refusal(account) -> str:
    return _('%(account)s is a loan: moving money out of it would not raise what you owe. If you borrowed more, add a top-up on the loan instead.') % {'account': account.name}


# the two ends of a transfer, and what is said when that one is a loan
LOAN_ENDS = (('to_account', loan_refusal), ('from_account', loan_out_refusal))


def notes(transfer) -> list[str]:
    """What to tell the person about a transfer that was just saved."""
    from .account_valuation import DepositMovements, get_current_deposit, get_current_holdings
    from .holdings_service import money
    from .ledger_read_service import LedgerReadService
    from .models import Account

    said = []
    into, out_of = (Account.objects.get(pk=pk) for pk in (transfer.to_account_id, transfer.from_account_id))
    today = timezone.localdate()
    if into.account_type in ('FD', 'FIXED_DEPOSIT') and into.deposit_principal and into.deposit_principal > 0:
        paid_in = LedgerReadService.get_account_balance(into) + DepositMovements().withdrawn(into, today)
        if paid_in - into.deposit_principal >= ONE:
            said.append(_('%(account)s already has its full %(principal)s, so this does not add to its value.')
                        % {'account': into.name, 'principal': money(into.deposit_principal, into.currency)})
    way = strategy_for(out_of.account_type)
    held = None
    if way == STRATEGY.DEPOSIT and transfer.date <= today:
        movements = DepositMovements()
        worth = get_current_deposit(out_of, movements=movements.with_nothing_out(out_of),
                                    ledger_balance=LedgerReadService.get_account_balance(out_of) + movements.withdrawn(out_of, today))
        held = worth - movements.withdrawn(out_of, today) + transfer.amount
    elif way == STRATEGY.HOLDINGS:
        held = get_current_holdings(out_of, ledger_balance=LedgerReadService.get_account_balance(out_of) + transfer.amount)
    if held is not None and transfer.amount - held >= ONE:
        said.append(_('%(account)s held %(held)s here. If the rest is interest or profit, add it as income.')
                    % {'account': out_of.name, 'held': money(max(held, Decimal('0')), out_of.currency)})
    return said

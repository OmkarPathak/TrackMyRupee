"""Expenses, income and transfers as the rows the phone's shared row and sheet read (_tx_row_phone.html, _tx_sheet.html),
in the shape All Transactions builds them. `obj` is the record itself, for what only its own page shows."""
from django.utils.translation import gettext as _


def _row(obj, kind, **values):
    return {
        'obj': obj, 'type': kind, 'pk': obj.uuid, 'date': obj.date, 'tx_description': obj.description or '',
        'source_account': None, 'target_account': None, 'acc': '', **values,
    }


def expense_rows(expenses):
    return [_row(expense, 'EXPENSE', cat=expense.category, source_account=expense.account,
                 unified_amount=expense.base_amount, day_amount=(expense.base_amount or 0) - (expense.refunded_base or 0),
                 payment_method=expense.get_payment_method_display() if expense.payment_method else '',
                 select_id=expense.pk, can_refund=True)
            for expense in expenses]


def income_rows(incomes):
    rows = []
    for income in incomes:
        pays_back = bool(income.refund_for_expense_id or income.refund_for_capital_event_id)
        rows.append(_row(income, 'INCOME', cat=income.source or income.source_type, source_account=income.account,
                         unified_amount=income.base_amount, day_amount=0 if pays_back else income.base_amount,
                         edit_modal=True))
    return rows


def transfer_rows(transfers):
    return [_row(transfer, 'TRANSFER', cat=_('Transfer'), source_account=transfer.from_account,
                 target_account=transfer.to_account, unified_amount=transfer.converted_amount,
                 day_amount=transfer.converted_amount or transfer.amount,
                 # (this page shows what was sent, in the sending account's currency and unrounded)
                 sent_amount=transfer.amount, sent_currency=transfer.from_account.currency,
                 funds=list(transfer.holding_allocations.all()))
            for transfer in transfers]

"""What a person can choose to share. Each is one scope; the tools check for it."""
from django.utils.translation import gettext_lazy as _

SCOPES = {
    'accounts': _('Account names and balances'),
    'transactions': _('Transactions: date, amount, category and description'),
    'budgets': _('Budgets and spending by category'),
}


def labels(scopes):
    return [label for name, label in SCOPES.items() if name in scopes]

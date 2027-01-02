"""Accounts removed before closing had a date: they were closed on the day of their last entry. One that never had an entry keeps no
date: it was most likely added by mistake, and is not counted in past net worth."""
from django.db import migrations
from django.db.models import Max
from django.utils import timezone

ENTRIES = (
    ('Expense', 'account', True), ('Income', 'account', True), ('Transfer', 'from_account', True), ('Transfer', 'to_account', True),
    ('GoalContribution', 'account', True), ('LoanRepayment', 'from_account', True), ('LoanDisbursement', 'account', True),
    ('CapitalEvent', 'account', True), ('HoldingTransaction', 'holding__account', False),
)


def date_them(apps, schema_editor):
    Account = apps.get_model('expenses', 'Account')
    last = {}
    for name, link, deletable in ENTRIES:
        rows = apps.get_model('expenses', name)._base_manager.filter(**{f'{link}__is_active': False})
        if deletable:
            rows = rows.filter(is_deleted=False)
        for pk, day in rows.order_by().values_list(link).annotate(day=Max('date')):
            last[pk] = max(day, last.get(pk, day))
    today = timezone.localdate()
    found = list(Account.objects.filter(pk__in=last, is_active=False, closed_on__isnull=True))
    for account in found:
        account.closed_on = min(last[account.pk], today)
    Account.objects.bulk_update(found, ['closed_on'], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [('expenses', '0174_close_accounts')]
    operations = [migrations.RunPython(date_them, migrations.RunPython.noop)]

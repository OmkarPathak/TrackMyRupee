from django.db import migrations


def repair(apps, schema_editor):
    from decimal import Decimal

    from expenses.capital_event_repair import repair as run
    from expenses.utils import get_exchange_rate

    def convert(amount, source, target):
        try:
            return (amount * get_exchange_rate(source, target)).quantize(Decimal('0.01'))
        except Exception:
            return amount

    run(apps.get_model('expenses', 'CapitalEvent'), apps.get_model('expenses', 'Account'),
        apps.get_model('expenses', 'JournalEntry'), apps.get_model('expenses', 'JournalLine'),
        apps.get_model('expenses', 'LedgerAccount'), convert=convert)


class Migration(migrations.Migration):
    """A gift received was taken out of its account instead of added to it: put the saved ones right."""

    dependencies = [
        ('expenses', '0154_remove_savingsgoal_icon'),
    ]

    operations = [
        migrations.RunPython(repair, migrations.RunPython.noop),
    ]

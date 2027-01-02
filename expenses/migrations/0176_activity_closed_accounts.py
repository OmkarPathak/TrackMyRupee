"""Lines of Settings, Activity that said an account was "made inactive" say that it was closed, and a removed investment was deleted."""
from django.db import migrations, models

NAMED = {('account', False): 'CLOSE', ('account', True): 'REOPEN', ('holding', False): 'DELETE'}


def name_them(apps, schema_editor):
    Activity = apps.get_model('expenses', 'Activity')
    found = []
    for line in Activity.objects.filter(action='CHANGE', kind__in=('account', 'holding')).only('id', 'kind', 'facts').iterator():
        now = line.facts.get('set') or {}
        action = NAMED.get((line.kind, (now.get('all') or now).get('is_active')))
        if action:
            line.action = action
            found.append(line)
    Activity.objects.bulk_update(found, ['action'], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [('expenses', '0175_date_closed_accounts')]
    operations = [
        migrations.AlterField('activity', 'action', models.CharField(max_length=6, choices=[
            ('ADD', 'Added'), ('CHANGE', 'Changed'), ('DELETE', 'Deleted'), ('SIGNIN', 'Signed in'), ('CLOSE', 'Closed'), ('REOPEN', 'Reopened')])),
        migrations.RunPython(name_them, migrations.RunPython.noop),
    ]

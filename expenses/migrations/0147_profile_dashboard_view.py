from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('expenses', '0146_profile_count_loan_payments_as_spending'),
    ]

    operations = [
        migrations.AddField(
            model_name='userprofile',
            name='dashboard_view',
            field=models.CharField(
                choices=[('SIMPLE', 'Simple'), ('DETAILED', 'Detailed')], default='DETAILED',
                help_text='Simple shows what you need each day. Detailed shows every chart and breakdown.',
                max_length=10, verbose_name='Dashboard'),
        ),
    ]

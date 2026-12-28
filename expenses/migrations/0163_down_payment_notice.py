"""A down payment used to lower the loan it was linked to; now only prepayments do. Everyone whose loan had one is told:
a notification, which the loan's own page also reads to show its notice (LoanDetailView)."""
from django.db import migrations
from django.db.models import Sum
from django.utils import translation
from django.utils.translation import gettext

SLUG = 'down-payment-loan-%s'


def tell(apps, schema_editor):
    CapitalEvent = apps.get_model('expenses', 'CapitalEvent')
    Loan = apps.get_model('expenses', 'Loan')
    Notification = apps.get_model('expenses', 'Notification')
    UserProfile = apps.get_model('expenses', 'UserProfile')
    totals = dict(CapitalEvent.objects.filter(subtype='loan_down_payment', linked_loan__isnull=False, is_deleted=False)
                  .order_by().values_list('linked_loan').annotate(total=Sum('amount')))
    loans = list(Loan.objects.filter(pk__in=totals))
    languages = dict(UserProfile.objects.filter(user_id__in={loan.user_id for loan in loans}).values_list('user_id', 'language'))
    notices = []
    for loan in loans:
        with translation.override(languages.get(loan.user_id) or 'en'):
            notices.append(Notification(
                user_id=loan.user_id, notification_type='SYSTEM', slug=SLUG % loan.pk, link=f'/loans/{loan.uuid}/',
                title=gettext('Your down payment no longer lowers this loan') + f': {loan.name}'[:150],
                message=gettext('It went to the seller, not the bank, so what you owe on this loan may now show higher '
                                'and your net worth lower. '
                                'If you entered the full price as the loan amount, change it to what the bank lent you.'),
                metadata={'amount': str(totals[loan.pk])}))
    Notification.objects.bulk_create(notices, batch_size=500)


def forget(apps, schema_editor):
    apps.get_model('expenses', 'Notification').objects.filter(slug__startswith=SLUG % '').delete()


class Migration(migrations.Migration):
    dependencies = [('expenses', '0162_transfer_scheduled_for')]
    operations = [migrations.RunPython(tell, forget)]

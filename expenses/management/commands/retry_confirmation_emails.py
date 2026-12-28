"""Send a new confirmation link to people who signed up but whose last one could not be sent.

The stored copy cannot be resent: its link is removed before it is logged. A send that timed out may in fact have gone out,
so someone can occasionally get two; either link confirms the address.
"""
import logging
from datetime import timedelta

from allauth.account.models import EmailAddress
from django.core.management.base import BaseCommand
from django.db.models.functions import Lower
from django.utils import timezone, translation

from expenses.adapters import CustomAccountAdapter
from expenses.models import EmailLog

logger = logging.getLogger(__name__)

RECENT = timedelta(days=3)          # older failures are left alone
COUNTED = timedelta(days=30)        # failures counted against the limit
WAITS = (timedelta(hours=1), timedelta(hours=6), timedelta(hours=24))      # after the 1st, 2nd and 3rd failure; then no more


class Command(BaseCommand):
    help = 'Send a new confirmation link to unverified people whose last confirmation email failed.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Say who would get one, send nothing.')

    def handle(self, *args, dry_run=False, **options):
        now = timezone.now()
        subject = CustomAccountAdapter.VERIFICATION_SUBJECT
        failed = (EmailLog.objects.filter(subject__icontains=subject, status=EmailLog.FAILED, sent_at__gte=now - RECENT)
                  .values_list(Lower('to_email'), flat=True))
        addresses = (EmailAddress.objects.annotate(lowered=Lower('email'))
                     .filter(lowered__in=set(failed), verified=False, user__is_active=True).select_related('user'))
        sent = 0
        for address in addresses:
            rows = EmailLog.objects.filter(to_email__iexact=address.email, subject__icontains=subject, sent_at__gte=now - COUNTED)
            latest = rows.order_by('-sent_at', '-pk').first()
            if latest is None or latest.status != EmailLog.FAILED:
                continue                                        # one has gone out since
            failures = rows.filter(status=EmailLog.FAILED).count()
            if failures > len(WAITS) or now - latest.sent_at < WAITS[failures - 1]:
                continue
            if CustomAccountAdapter().is_email_bomb_risk(address.email, user=address.user)[0]:
                continue
            if dry_run:
                self.stdout.write(f'would send to user id={address.user_id} (failed {failures} times)')
                continue
            try:
                with translation.override(getattr(getattr(address.user, 'profile', None), 'language', None) or 'en'):
                    address.send_confirmation(None, signup=True)        # a failure is logged and swallowed by the adapter
                sent += 1
            except Exception:       # noqa: BLE001 - one person's problem must not stop the rest
                logger.exception('Could not retry the confirmation for user id=%s', address.user_id)
        self.stdout.write(f'Tried {sent} confirmation email(s).')

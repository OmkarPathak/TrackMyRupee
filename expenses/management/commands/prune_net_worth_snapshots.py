from django.core.management.base import BaseCommand
from django.utils import timezone

from expenses import net_worth_retention as retention


class Command(BaseCommand):
    help = (
        'Remove old daily net worth snapshots: keep every day of the last N days (default 90) and, for older months, '
        'the last snapshot of each month. Lists what it would remove and changes nothing unless --apply is given.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--keep-days', type=int, default=None,
                            help=f'Days of daily snapshots to keep (default {retention.DEFAULT_KEEP_DAYS}, or the '
                                 'NET_WORTH_SNAPSHOT_KEEP_DAILY_DAYS setting).')
        parser.add_argument('--apply', action='store_true', help='Remove them (default: only report).')

    def handle(self, *args, **options):
        today = timezone.localdate()
        days = options['keep_days'] if options['keep_days'] is not None else retention.keep_days()
        if days < 31:
            self.stderr.write('--keep-days must be at least 31: the family summary and the insights look back about a month.')
            return
        total, removable = retention.summary(today, days)
        self.stdout.write(f'{total} snapshot(s); {removable} older than {days} days and not the last of their month.')
        if not options['apply']:
            self.stdout.write('Dry run. Nothing removed. Add --apply to remove them.')
            return
        removed = retention.prune(today, days)
        self.stdout.write(self.style.SUCCESS(f'Removed {removed} snapshot(s); {total - removed} remain.'))

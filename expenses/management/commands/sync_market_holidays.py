"""Load the movable market holidays (Holi, Good Friday, Diwali...) into the MarketHoliday table.

    python manage.py sync_market_holidays                    # this year and the next, from the list that ships with the app
    python manage.py sync_market_holidays --year 2027        # one year (repeat --year for more)
    python manage.py sync_market_holidays --dry-run          # show what would change, write nothing
    python manage.py sync_market_holidays --file holidays.json
    python manage.py sync_market_holidays --url https://example.com/market_holidays.json
    python manage.py sync_market_holidays --prune            # also remove dates of those years that are no longer listed

Years are relative to the day it runs: with no --year it loads this year and the next, so running it once a year (a cron
job in December or January, or the HTTP cron endpoint /api/cron/sync-market-holidays/) is enough. The list itself is
data (expenses/data/market_holidays.json, or the file or URL given): add the new year from the exchange's circular when
it is published. See expenses/market_holidays.py for its shape.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from expenses import market_holidays


class Command(BaseCommand):
    help = 'Load the movable market holidays into the MarketHoliday table (see the module docstring).'

    def add_arguments(self, parser):
        parser.add_argument('--year', type=int, action='append', dest='years',
                            help='A year to load (repeat for more). Default: this year and the next.')
        parser.add_argument('--file', dest='path', help='Read the list from this JSON file instead of the one that ships with the app.')
        parser.add_argument('--url', dest='url',
                            help='Fetch the list from this URL (default: the MARKET_HOLIDAYS_URL setting, if it is set).')
        parser.add_argument('--include-unconfirmed', action='store_true',
                            help='Also load entries marked "confirmed": false.')
        parser.add_argument('--prune', action='store_true',
                            help='Remove dates of the loaded years that are no longer in the list.')
        parser.add_argument('--dry-run', action='store_true', help='Show what would change and write nothing.')

    def handle(self, *args, **options):
        if options['path'] and options['url']:
            raise CommandError('Give --file or --url, not both.')
        url = None if options['path'] else (options['url'] or getattr(settings, 'MARKET_HOLIDAYS_URL', '') or None)
        try:
            summary = market_holidays.sync(
                options['years'], path=options['path'], url=url, include_unconfirmed=options['include_unconfirmed'],
                prune=options['prune'], dry_run=options['dry_run'])
        except market_holidays.HolidayListError as exc:
            raise CommandError(str(exc)) from exc

        prefix = 'Would ' if options['dry_run'] else ''
        self.stdout.write(f"Market holidays for {', '.join(str(y) for y in summary.years)}"
                          f"{' (dry run)' if options['dry_run'] else ''}:")
        for label, days in (('add', summary.created), ('rename', summary.updated), ('remove', summary.removed)):
            for day in days:
                self.stdout.write(f'  {prefix}{label}: {day}')
        self.stdout.write(self.style.SUCCESS(
            f"{prefix}added {len(summary.created)}, renamed {len(summary.updated)}, removed {len(summary.removed)}, "
            f"already in place {len(summary.unchanged)}."))
        if summary.skipped_unconfirmed:
            self.stdout.write(self.style.WARNING(
                f"Left out {len(summary.skipped_unconfirmed)} unconfirmed: "
                f"{', '.join(str(d) for d in summary.skipped_unconfirmed)} (check them against the circular, or use --include-unconfirmed)."))
        if summary.skipped_weekend_or_fixed:
            self.stdout.write(f"Left out {len(summary.skipped_weekend_or_fixed)} on a weekend or a fixed-date holiday (already known).")
        for year in summary.years_without_entries:
            self.stdout.write(self.style.WARNING(f'No entries for {year} in the list yet.'))

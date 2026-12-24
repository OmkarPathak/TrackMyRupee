from django.core.management.base import BaseCommand, CommandError

from finance_tracker import icon_subset


class Command(BaseCommand):
    help = 'Rebuild the small icon font with the icons the app uses (static/vendor/bootstrap-icons).'

    def handle(self, *args, **options):
        try:
            count = icon_subset.build()
        except ImportError as exc:
            raise CommandError('This needs two tools the app itself does not: pip install fonttools brotli') from exc
        size = icon_subset.SMALL_FONT.stat().st_size // 1024
        self.stdout.write(f'{icon_subset.SMALL_FONT.name}: {count} icons, {size} KB (from {icon_subset.FULL_FONT.stat().st_size // 1024} KB)')

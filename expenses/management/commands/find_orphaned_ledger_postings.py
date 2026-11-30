from django.core.management.base import BaseCommand

from expenses.ledger_orphans import find_orphans


class Command(BaseCommand):
    help = (
        'Find POSTED ledger entries whose source no longer exists and whose entries do not cancel out. '
        'Use reverse_orphaned_ledger_postings to cancel them.'
    )

    def handle(self, *args, **options):
        orphans = find_orphans()
        for orphan in orphans:
            self.stdout.write(self.style.WARNING(
                f"Orphan found: {orphan.source_type}:{orphan.source_id} no longer exists but its entries leave "
                f"{orphan.size} in the ledger"))

        if not orphans:
            self.stdout.write(self.style.SUCCESS("No orphaned ledger postings found."))
        else:
            self.stdout.write(self.style.ERROR(f"Found {len(orphans)} orphaned ledger postings."))

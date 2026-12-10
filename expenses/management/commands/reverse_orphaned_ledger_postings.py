from django.core.management.base import BaseCommand, CommandError

from expenses.ledger_alignment import DEMO_USERNAME, drift
from expenses.ledger_orphans import find_orphans, reverse_orphan
from expenses.models import Account


class Command(BaseCommand):
    help = (
        'Cancel what the ledger still holds for transactions that no longer exist. Lists them and does nothing '
        'unless --apply is given. For each one it shows the account and how far that account is from its ledger '
        'today, so you can see whether cancelling closes a gap.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--user-id', type=int, help='Only this user.')
        parser.add_argument('--source-type', action='append', default=[], help='Only this kind (repeatable), e.g. LOAN_REPAYMENT.')
        parser.add_argument('--source-id', type=int, action='append', default=[], help='Only this source id (repeatable).')
        parser.add_argument('--all', action='store_true', help='Apply to everything listed, not a selection.')
        parser.add_argument('--apply', action='store_true', help='Post the cancelling entries (default: list only).')

    def handle(self, *args, **options):
        orphans = find_orphans(user_id=options['user_id'])
        if options['source_type']:
            orphans = [o for o in orphans if o.source_type in options['source_type']]
        if options['source_id']:
            orphans = [o for o in orphans if o.source_id in options['source_id']]

        if options['apply'] and not (options['all'] or options['user_id'] or options['source_id'] or options['source_type']):
            raise CommandError('Say which: --user-id, --source-type, --source-id, or --all.')

        accounts = {a.pk: a for a in Account.objects.filter(
            pk__in={pk for o in orphans for pk in o.account_ids}).select_related('user')}
        self.stdout.write(f'{len(orphans)} orphaned posting(s).')
        for o in orphans:
            for pk in o.account_ids or [None]:
                account = accounts.get(pk)
                where = (f'account {pk:>6}  {account.user.username:<24.24} {account.account_type:<18} '
                         f'stored {account.balance}  drift {drift(account)}') if account else 'no account'
                demo = ' (demo)' if account and account.user.username == DEMO_USERNAME else ''
                self.stdout.write(f'  {o.source_type}:{o.source_id:<7} user {o.user_id:>5}  leaves {o.size:>10}  {where}{demo}')

        if not options['apply']:
            self.stdout.write('Dry run. Nothing changed. Add --apply with a selector to post the cancelling entries.')
            return
        posted = sum(1 for o in orphans if reverse_orphan(o))
        self.stdout.write(self.style.SUCCESS(f'Posted {posted} cancelling entr{"y" if posted == 1 else "ies"}.'))

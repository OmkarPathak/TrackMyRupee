"""Close the gap between an account's stored balance and what the ledger says it holds.

    python manage.py repair_ledger_drift                          # list the accounts that drift, change nothing
    python manage.py repair_ledger_drift --user-id 12             # only one person's accounts
    python manage.py repair_ledger_drift --account-id 1233 --apply   # repair this account
    python manage.py repair_ledger_drift --all --apply            # repair every account listed
    python manage.py repair_ledger_drift --ledger-wins --account-id 1212 --apply   # the other way round, see below

Repairing posts ONE adjustment per account (the kind a manual balance edit posts) for the difference, so the ledger, and
with it every page, says what the account's stored balance says. Use it where the stored balance is the right one (an
account whose starting balance was set directly, as the first-time setup used to do). Look at the list first: an account
whose stored balance is the wrong one would be made wrong in the ledger too. Accounts valued from their terms rather than
their ledger (loans, properties, insurance) are left out. Running it twice posts nothing the second time.

With --ledger-wins the ledger is taken as the right one instead: nothing is posted, and each account's stored balance is
brought to the ledger's (for an account whose pages already show the ledger's figure, which therefore does not change).
"""
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError

from expenses.account_types import STRATEGY, strategy_for
from expenses.ledger_alignment import align_ledger_to_balance, ledger_balance, set_stored_balance_to_ledger
from expenses.models import Account

NOT_LEDGER_VALUED = (STRATEGY.LOAN_OUTSTANDING, STRATEGY.PHYSICAL_VALUATION, STRATEGY.INSURANCE_SURRENDER)


class Command(BaseCommand):
    help = "List (and with --apply, repair) accounts whose stored balance differs from the ledger's."

    def add_arguments(self, parser):
        parser.add_argument('--user-id', type=int, help='Only this person\'s accounts.')
        parser.add_argument('--account-id', type=int, action='append', dest='account_ids', help='Only this account (repeat for more).')
        parser.add_argument('--min-drift', default='0.01', help='Ignore a gap smaller than this (default 0.01).')
        parser.add_argument('--all', action='store_true', dest='everything', help='With --apply: repair every account listed.')
        parser.add_argument('--ledger-wins', action='store_true', dest='ledger_wins',
                            help='The ledger is right: set each stored balance to the ledger\'s instead of posting an adjustment.')
        parser.add_argument('--apply', action='store_true', help='Post the adjustments (without it, nothing is written).')

    def handle(self, *args, **options):
        if options['apply'] and not (options['everything'] or options['account_ids'] or options['user_id']):
            raise CommandError('--apply needs --account-id, --user-id or --all, so a repair is never a surprise.')
        threshold = Decimal(options['min_drift'])
        accounts = Account.objects.filter(is_active=True).select_related('user').order_by('id')
        if options['user_id']:
            accounts = accounts.filter(user_id=options['user_id'])
        if options['account_ids']:
            accounts = accounts.filter(pk__in=options['account_ids'])

        rows, skipped = [], 0
        for account in accounts:
            if strategy_for(account.account_type) in NOT_LEDGER_VALUED:
                skipped += 1
                continue
            ledger = ledger_balance(account)
            gap = (Decimal(account.balance) - ledger).quantize(Decimal('0.01'))
            if abs(gap) >= threshold:
                rows.append((account, ledger, gap))

        self.stdout.write(f'{len(rows)} account(s) drift ({skipped} valued from their terms, not their ledger, left out).')
        for account, ledger, gap in rows:
            self.stdout.write(f'  account {account.pk:>6}  user {account.user_id:>5} {account.user.username:<24.24} {account.account_type:<18} '
                              f'stored {account.balance:>14}  ledger {ledger:>14}  drift {gap:>14}')
        if not rows:
            self.stdout.write(self.style.SUCCESS('Nothing to repair.'))
            return
        total = sum((abs(gap) for _a, _l, gap in rows), Decimal('0.00'))
        what = 'set each stored balance to the ledger\'s' if options['ledger_wins'] else 'post one adjustment per account'
        if not options['apply']:
            self.stdout.write(self.style.WARNING(
                f'Dry run: nothing written. Total gap {total}. Applying would {what}. Add --apply with --account-id, --user-id or --all.'))
            return

        done = 0
        for account, _ledger, _gap in rows:
            if options['ledger_wins']:
                moved = set_stored_balance_to_ledger(account)
            else:
                moved = align_ledger_to_balance(account, kind='LEDGER_DRIFT_REPAIR', note='repair_ledger_drift')
            if moved:
                done += 1
        self.stdout.write(self.style.SUCCESS(f'Repaired {done} account(s).'))

"""List insurance premium expenses worth checking. Reads only; nothing is changed.

Saving an account's edit form used to copy the policy's dates over its premium schedule, which could post a premium
that had already been paid. This lists, per policy, a second premium inside one period and premiums recorded well
after their own date (also normal for catch-up and for "create past premium records"), with each schedule's next date.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from expenses.models import Expense, RecurringTransaction

LATE_DAYS = 3


class Command(BaseCommand):
    help = 'List insurance premium expenses that may have been posted by mistake (read-only).'

    def add_arguments(self, parser):
        parser.add_argument('--user', help='Only this username.')

    def handle(self, *args, user=None, **options):
        schedules = (RecurringTransaction.objects
                     .filter(transaction_type='INSURANCE_PREMIUM', physical_asset__isnull=False)
                     .select_related('user', 'physical_asset').order_by('user_id', 'pk'))
        if user:
            schedules = schedules.filter(user__username=user)
        listed = 0
        for rt in schedules.iterator():
            found, previous = [], None
            for expense in Expense.objects.filter(user=rt.user, linked_physical_asset=rt.physical_asset).order_by('date', 'pk'):
                reasons = []
                if previous:
                    period = RecurringTransaction.get_next_date(previous, rt.frequency, rt.start_date) - previous
                    if expense.date - previous < period * 0.75:
                        reasons.append('second premium in the same period')
                late = (timezone.localdate(expense.created_at) - expense.date).days
                if late >= LATE_DAYS:
                    reasons.append(f'recorded {late} days after its date')
                if reasons:
                    found.append(f'  expense {expense.pk}: {expense.date} {expense.currency}{expense.amount} '
                                 f'(recorded {timezone.localdate(expense.created_at)}): {", ".join(reasons)}')
                previous = expense.date
            if found:
                listed += len(found)
                self.stdout.write(f'{rt.user.username} | {rt.physical_asset.name} | schedule {rt.pk}: '
                                  f'next {rt.next_due_date}{"" if rt.is_active else " (off)"}')
                self.stdout.write('\n'.join(found))
        self.stdout.write(f'{listed} premium expense(s) to check.')

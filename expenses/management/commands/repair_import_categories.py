from collections import Counter

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from expenses.importing.categories import CategoryMatcher, create_categories, split_by_plan
from expenses.models import Category, Expense


class Command(BaseCommand):
    help = (
        'Fix the categories of imported expenses that are not in the person\'s category list: match them to an existing '
        'category ignoring case and emoji ("🍜 Food" becomes "Food"), and add the ones that match nothing to the list, '
        'most used first (the plan decides which of them can be picked). Only expenses that came from an import are '
        'touched. Lists what it would do and changes nothing unless --apply is given.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--user-id', type=int, help='Only this user.')
        parser.add_argument('--all', action='store_true', help='Every user with imported expenses.')
        parser.add_argument('--apply', action='store_true', help='Make the changes (default: only report).')

    def handle(self, *args, **options):
        if options['apply'] and not (options['all'] or options['user_id']):
            raise CommandError('Say which: --user-id or --all.')
        imported = Expense.objects.filter(import_batch__isnull=False)
        if options['user_id']:
            imported = imported.filter(user_id=options['user_id'])
        user_ids = sorted(imported.values_list('user_id', flat=True).distinct())
        User = get_user_model()
        changed_users = 0
        for user in User.objects.filter(pk__in=user_ids).select_related('profile').order_by('pk'):
            if self.repair(user, imported.filter(user=user), apply=options['apply']):
                changed_users += 1
        verb = 'Fixed' if options['apply'] else 'Would fix'
        self.stdout.write(f'{verb} {changed_users} user(s).' + ('' if options['apply'] else ' Dry run. Nothing changed.'))

    def repair(self, user, imported, apply):
        have = list(Category.objects.filter(user=user).values_list('name', flat=True))
        matcher = CategoryMatcher(have)
        counts = Counter()
        for row in imported.values('category').order_by():
            counts[row['category']] += 1
        mapping = {}
        for raw, n in counts.items():
            if raw in have or not (raw or '').strip():
                continue
            resolved = matcher.resolve(raw)
            if resolved and resolved != raw:
                mapping[raw] = resolved
            elif resolved and resolved not in have:
                mapping[raw] = resolved                  # already clean, but not in the list yet
        if not mapping:
            return False

        used = Counter()
        for raw, resolved in mapping.items():
            used[resolved] += counts[raw]
        new_names = [name for name, _n in matcher.new_names_by_use(
            name for name, n in used.items() for _ in range(n))]
        usable, locked = split_by_plan(user, len(have), new_names)

        self.stdout.write(f'user {user.pk} {user.username}: {sum(counts[r] for r in mapping)} expense(s) in '
                          f'{len(mapping)} categor(ies) not in the list; {len(new_names)} new category(ies)'
                          + (f', {len(locked)} locked by the plan' if locked else ''))
        for raw, resolved in sorted(mapping.items(), key=lambda item: -counts[item[0]]):
            kind = 'new' if resolved in new_names else 'existing'
            lock = ' (locked)' if resolved in locked else ''
            self.stdout.write(f'    {counts[raw]:>5}  {raw!r} -> {resolved!r} [{kind}{lock}]')
        if apply:
            with transaction.atomic():
                create_categories(user, new_names)
                for raw, resolved in mapping.items():
                    imported.filter(category=raw).update(category=resolved)
            from expenses.signals import invalidate_dashboard_cache
            invalidate_dashboard_cache(user_id=user.pk)
        return True

"""An import adds the categories a file names to the person's own list, matches the ones they have ignoring case and emoji,
and says which of the new ones their plan locks."""
import csv as csvlib
import io
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from expenses.forms import form_category_names
from expenses.importing.categories import CategoryMatcher, clean_name, match_key, split_by_plan
from expenses.models import Account, Category, Expense, ImportBatch

D = Decimal
HEADER = ['Date', 'Description', 'Amount', 'Category']


def csv_file(rows):
    out = io.StringIO()
    csvlib.writer(out).writerows(rows)
    return SimpleUploadedFile('statement.csv', out.getvalue().encode('utf-8'), content_type='text/csv')


class NameTests(SimpleTestCase):
    def test_emoji_and_spaces_round_a_name_are_removed(self):
        for raw, clean in {'🍜 Food': 'Food', '  Petrol ': 'Petrol', '🧘🏼 Health': 'Health', 'Hair 💇': 'Hair',
                           '❤️ Love': 'Love', 'Sip  quant': 'Sip quant', '🍜': '', '': '', None: ''}.items():
            self.assertEqual(clean_name(raw), clean, raw)

    def test_letters_and_punctuation_inside_are_kept(self):
        self.assertEqual(clean_name('🍕 Food & Drinks'), 'Food & Drinks')
        self.assertEqual(clean_name('खाना'), 'खाना')                     # a word that ends in a vowel sign
        self.assertEqual(clean_name('किराना 🛒'), 'किराना')

    def test_matching_ignores_case(self):
        self.assertEqual(match_key('🍜 FOOD'), match_key('food'))


class MatcherTests(SimpleTestCase):
    def test_an_existing_category_is_matched_and_a_new_one_is_noted(self):
        matcher = CategoryMatcher(['Food', 'Bills'])
        self.assertEqual(matcher.resolve('🍜 Food'), 'Food')
        self.assertEqual(matcher.resolve('FOOD'), 'Food')
        self.assertEqual(matcher.resolve('🧘🏼 Health'), 'Health')
        self.assertEqual(matcher.new, {'health': 'Health'})

    def test_two_spellings_of_a_new_name_are_one_category(self):
        matcher = CategoryMatcher([])
        self.assertEqual((matcher.resolve('Hair'), matcher.resolve('hair'), matcher.resolve('💇 Hair')), ('Hair', 'Hair', 'Hair'))

    def test_nothing_to_match_gives_none(self):
        matcher = CategoryMatcher(['Food'])
        self.assertIsNone(matcher.resolve('🍜'))
        self.assertIsNone(matcher.resolve(''))
        self.assertIsNone(matcher.resolve(None))

    def test_new_names_come_most_used_first(self):
        matcher = CategoryMatcher([])
        for raw in ('Rare', 'Common', 'Common', 'Common', 'Mid', 'Mid'):
            matcher.resolve(raw)
        used = ['Common', 'Common', 'Common', 'Mid', 'Mid', 'Rare']
        self.assertEqual(matcher.new_names_by_use(used), [('Common', 3), ('Mid', 2), ('Rare', 1)])


class Base(TestCase):
    tier = 'PRO'

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('cats', password='pw')
        profile = self.user.profile
        profile.tier, profile.has_seen_tutorial, profile.currency = self.tier, True, '₹'
        profile.save()
        self.client.force_login(self.user)
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')

    _calls = 0

    def rows(self, *cats):
        """One expense per category, different from those of every earlier call (so none is taken for a duplicate)."""
        type(self)._calls += 1
        n = type(self)._calls
        return [HEADER] + [[f'2026-09-{i + 1:02d}', f'row{n}x{i}', 1000 * n + 100 + i, cat] for i, cat in enumerate(cats)]

    def upload(self, rows):
        cache.clear()
        return self.client.post(reverse('upload'), {'account': self.bank.id, 'currency': '₹', 'file': csv_file(rows)})

    def preview(self, rows):
        cache.clear()
        return self.client.post(reverse('upload-preview'), {'account': self.bank.id, 'currency': '₹', 'file': csv_file(rows)})

    def names(self):
        return list(Category.objects.filter(user=self.user).order_by('id').values_list('name', flat=True))


class ImportTests(Base):
    def test_a_category_the_person_does_not_have_is_added_and_offered_on_the_form(self):
        self.upload(self.rows('Hair', 'Hair', 'Papa'))
        self.assertIn('Hair', self.names())
        self.assertIn('Papa', self.names())
        self.assertIn('Hair', form_category_names(User.objects.get(pk=self.user.pk)))
        self.assertEqual(set(Expense.objects.values_list('category', flat=True)), {'Hair', 'Papa'})

    def test_an_emoji_name_is_matched_to_the_category_they_already_have(self):
        before = self.names()
        self.upload(self.rows('🍜 Food', '🍜 Food'))
        self.assertEqual(self.names(), before)                                   # no "🍜 Food" category was added
        self.assertEqual(set(Expense.objects.values_list('category', flat=True)), {'Food'})

    def test_an_emoji_is_dropped_from_a_new_category_name(self):
        self.upload(self.rows('🧘🏼 Health'))
        self.assertIn('Health', self.names())
        self.assertNotIn('🧘🏼 Health', self.names())

    def test_the_summary_names_the_categories_it_added(self):
        results = self.upload(self.rows('Hair', 'Papa')).context['results']
        self.assertEqual(sorted(results['categories_created']), ['Hair', 'Papa'])
        self.assertEqual(results['categories_locked'], [])
        html = self.upload(self.rows('Gym')).content.decode()
        self.assertIn('id="import-categories-created"', html)

    def test_a_row_that_is_not_imported_does_not_create_its_category(self):
        rows = self.rows('Hair')
        self.upload(rows)
        again = self.upload(rows)                                                # the same row: a duplicate
        self.assertEqual(again.context['results']['categories_created'], [])
        self.assertEqual(self.names().count('Hair'), 1)

    def test_a_file_with_no_category_column_adds_nothing(self):
        before = self.names()
        self.upload([['Date', 'Description', 'Amount'], ['2026-09-01', 'Lunch', 100]])
        self.assertEqual(self.names(), before)

    def test_the_preview_lists_new_categories_and_writes_nothing(self):
        before = self.names()
        html = self.preview(self.rows('Hair', 'Papa', '🍜 Food')).content.decode()
        self.assertIn('id="import-new-categories"', html)
        self.assertIn('Hair', html)
        self.assertNotIn('id="import-locked-categories"', html)                  # Pro: nothing is locked
        self.assertEqual(self.names(), before)
        self.assertEqual(ImportBatch.objects.count(), 0)

    def test_no_notice_when_there_is_nothing_new(self):
        html = self.preview(self.rows('Food', '🍜 Bills')).content.decode()
        self.assertNotIn('id="import-new-categories"', html)


class PlanLockTests(Base):
    tier = 'FREE'                                  # 5 categories, and a new account starts with 3

    def test_every_category_is_added_and_the_ones_over_the_plan_are_named_as_locked(self):
        rows = self.rows('A1', 'A1', 'A1', 'B2', 'B2', 'C3', 'D4', 'E5')
        results = self.upload(rows).context['results']
        self.assertEqual(len(results['categories_created']), 5)
        self.assertEqual(set(self.names()) >= {'A1', 'B2', 'C3', 'D4', 'E5'}, True)
        # three defaults + two unlocked: the most used (A1, B2) are the ones that stay usable
        self.assertEqual(results['categories_locked'], ['C3', 'D4', 'E5'])
        self.assertEqual(set(form_category_names(User.objects.get(pk=self.user.pk))), set(self.names()[:5]))
        self.assertIn('A1', self.names()[:5])

    def test_the_preview_says_which_will_be_locked_before_anything_is_imported(self):
        html = self.preview(self.rows('A1', 'A1', 'B2', 'C3', 'D4')).content.decode()
        self.assertIn('id="import-new-categories"', html)
        locked_part = html.split('id="import-locked-categories"')[1].split('</div>')[0]
        for name in ('C3', 'D4'):
            self.assertIn(name, locked_part)
        for name in ('A1', 'B2'):
            self.assertNotIn(name, locked_part)
        self.assertEqual(Category.objects.filter(user=self.user).count(), 3)       # nothing created yet

    def test_the_result_page_names_the_locked_ones_too(self):
        html = self.upload(self.rows('A1', 'A1', 'B2', 'C3', 'D4')).content.decode()
        self.assertIn('id="import-categories-locked"', html)
        locked_part = html.split('id="import-categories-locked"')[1].split('</div>')[0]
        self.assertIn('C3', locked_part)
        self.assertIn('D4', locked_part)

    def test_a_locked_category_keeps_its_expenses(self):
        self.upload(self.rows('A1', 'B2', 'C3', 'D4'))
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 4)
        self.assertEqual(set(Expense.objects.values_list('category', flat=True)), {'A1', 'B2', 'C3', 'D4'})

    def test_split_by_plan(self):
        user = User.objects.get(pk=self.user.pk)
        self.assertEqual(split_by_plan(user, 3, ['x', 'y', 'z']), (['x', 'y'], ['z']))
        self.assertEqual(split_by_plan(user, 5, ['x']), ([], ['x']))
        self.assertEqual(split_by_plan(user, 0, ['x']), (['x'], []))


class RepairTests(Base):
    def imported(self, category, n=1):
        """Expenses as an earlier import left them: the file's text kept as it was."""
        batch = ImportBatch.objects.create(user=self.user, account=self.bank, file_name='f.csv', file_hash='h' * 8,
                                           currency='₹', status=ImportBatch.ACTIVE)
        for i in range(n):
            Expense.objects.create(user=self.user, account=self.bank, date='2026-09-01', amount=D('10'), base_amount=D('10'),
                                   currency='₹', description=f'{category}-{i}', category=category, import_batch=batch)

    def run_repair(self, *args):
        out = StringIO()
        call_command('repair_import_categories', *args, stdout=out)
        return out.getvalue()

    def cats(self):
        return sorted(Expense.objects.filter(user=self.user).values_list('category', flat=True).distinct())

    def test_a_dry_run_reports_and_changes_nothing(self):
        self.imported('🍜 Food', 3)
        self.imported('Hair', 2)
        before = self.names()
        out = self.run_repair()
        self.assertIn("'🍜 Food' -> 'Food' [existing]", out)
        self.assertIn("'Hair' -> 'Hair' [new]", out)
        self.assertIn('Dry run', out)
        self.assertEqual(self.cats(), ['Hair', '🍜 Food'])
        self.assertEqual(self.names(), before)

    def test_applying_matches_the_existing_and_adds_the_rest(self):
        self.imported('🍜 Food', 3)
        self.imported('🧘🏼 Health', 2)
        self.imported('Hair', 1)
        self.run_repair('--apply', '--user-id', str(self.user.pk))
        self.assertEqual(self.cats(), ['Food', 'Hair', 'Health'])
        self.assertIn('Health', self.names())
        self.assertIn('Hair', self.names())
        self.assertNotIn('🍜 Food', self.names())

    def test_applying_needs_a_selector(self):
        with self.assertRaises(CommandError):
            self.run_repair('--apply')

    def test_an_expense_typed_in_by_hand_is_never_touched(self):
        Expense.objects.create(user=self.user, account=self.bank, date='2026-09-01', amount=D('10'), base_amount=D('10'),
                               currency='₹', description='typed', category='Odd name')
        self.imported('Hair')
        self.run_repair('--apply', '--all')
        self.assertIn('Odd name', self.cats())
        self.assertNotIn('Odd name', self.names())

    def test_running_it_twice_changes_nothing_the_second_time(self):
        self.imported('🍜 Food', 2)
        self.imported('Hair')
        self.run_repair('--apply', '--all')
        names = self.names()
        out = self.run_repair('--apply', '--all')
        self.assertIn('Fixed 0 user(s)', out)
        self.assertEqual(self.names(), names)

    def test_the_most_used_new_categories_are_added_first_so_the_plan_unlocks_those(self):
        Profile = self.user.profile
        Profile.tier = 'FREE'
        Profile.save()
        self.imported('Rare', 1)
        self.imported('Common', 5)
        self.imported('Mid', 3)
        out = self.run_repair()
        self.assertIn("'Rare' -> 'Rare' [new (locked)]", out)
        self.run_repair('--apply', '--all')
        self.assertEqual(self.names()[3:], ['Common', 'Mid', 'Rare'])

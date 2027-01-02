"""Settings, Activity: what is written down when something is saved, what is not, and how the page shows it."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from expenses import activity
from expenses.models import Account, Activity, BudgetLimitVersion, Category, Expense, Income, RecurringTransaction, Transfer, UserProfile

IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1'
WINDOWS = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36'


class Base(TransactionTestCase):       # (a line is written once its save is committed)
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('asha', password='pw')
        self.user.profile.tier = 'PRO'
        self.user.profile.subscription_end_date = timezone.now() + timedelta(days=30)
        self.user.profile.save()
        self.account = Account.objects.create(user=self.user, name='HDFC', account_type='SAVINGS', balance=Decimal('50000'), currency='₹')
        self.category = Category.objects.create(user=self.user, name='Dining Out')
        self.client.force_login(self.user)
        Activity.objects.all().delete()

    def lines(self):
        return list(Activity.objects.order_by('id').values_list('action', 'kind', 'title'))

    def request(self, do, method='post', user=None, agent=IPHONE):
        """`do` as if a view had done it in a request of this person."""
        from django.test import RequestFactory
        request = getattr(RequestFactory(), method)('/', HTTP_USER_AGENT=agent)
        request.user = user or self.user
        activity.ActivityMiddleware(lambda r: do())(request)

    def expense(self, **more):
        return Expense.objects.create(**{'user': self.user, 'date': timezone.localdate(), 'amount': Decimal('1800'), 'description': 'Dinner',
                                         'category': 'Dining Out', 'account': self.account, 'currency': '₹', **more})

    def page(self, **query):
        return self.client.get(reverse('activity'), query)

    def row(self, n=0, **query):
        return self.page(**query).context['rows'][n]


class WrittenTests(Base):
    def test_added_changed_and_deleted(self):
        self.request(self.expense)
        expense = Expense.objects.get()

        def edit():
            expense.amount, expense.category = Decimal('1650'), 'Food'
            expense.save()
        self.request(edit)
        self.request(expense.delete)
        self.assertEqual(self.lines(), [('ADD', 'expense', 'Dinner'), ('CHANGE', 'expense', 'Dinner'), ('DELETE', 'expense', 'Dinner')])
        change = Activity.objects.get(action='CHANGE')
        self.assertEqual(change.facts, {'set': {'amount': '1650', 'category': 'Food'}, 'was': {'amount': '1800', 'category': 'Dining Out'}, 'currency': '₹'})
        self.assertEqual((change.device, change.by, change.date), ('iPhone', '', timezone.localdate()))

    def test_the_balance_an_entry_moves_is_not_a_line(self):
        self.request(self.expense)
        self.assertEqual(self.lines(), [('ADD', 'expense', 'Dinner')])

    def test_a_save_that_changes_nothing_is_not_a_line(self):
        expense = self.expense()
        self.request(Expense.objects.get(pk=expense.pk).save)
        self.assertEqual(self.lines(), [])

    def test_opening_a_page_writes_and_reads_nothing(self):
        self.request(self.expense, method='get')
        self.assertEqual(self.lines(), [])
        for name in ('home', 'all-transactions', 'account-list'):
            with CaptureQueriesContext(connection, ) as queries:
                self.client.get(reverse(name))
            self.assertFalse([q for q in queries.captured_queries if 'expenses_activity' in q['sql']], name)

    def test_outside_a_request_nothing_is_written(self):
        self.expense().delete()
        self.assertEqual(self.lines(), [])

    def test_a_save_that_is_rolled_back_leaves_no_line(self):
        from django.db import transaction

        def fail():
            try:
                with transaction.atomic():
                    self.expense()
                    raise ValueError
            except ValueError:
                pass
        self.request(fail)
        self.assertEqual(self.lines(), [])

    def test_a_line_that_cannot_be_written_does_not_spoil_the_save(self):
        with mock.patch.object(Activity.objects, 'bulk_create', side_effect=RuntimeError), self.assertLogs('expenses.activity', 'WARNING'):
            self.request(self.expense)
        self.assertEqual((Expense.objects.count(), Activity.objects.count()), (1, 0))

    def test_someone_elses_things_are_not_noted(self):
        other = User.objects.create_user('admin2', password='pw')
        self.request(self.expense, user=other)
        self.assertEqual(self.lines(), [])

    def test_what_goes_with_an_account_is_not_a_line_each(self):
        other = Account.objects.create(user=self.user, name='Paytm', account_type='WALLET', balance=0, currency='₹')
        Transfer.objects.create(user=self.user, from_account=self.account, to_account=other, amount=10, date=timezone.localdate(), description='Top up')
        self.request(other.delete)
        self.assertEqual(self.lines(), [('DELETE', 'account', 'Paytm')])

    def test_many_at_once_are_one_line(self):
        def add():
            for n in range(activity.MANY + 1):
                self.expense(description=f'Tea {n}')
        self.request(add)
        self.assertEqual(self.row()['name'], '11 entries')
        self.assertEqual(self.row()['details'], ['Tea 0, Tea 1, Tea 2 and 8 more'])

    def test_many_changed_at_once_say_what_to(self):
        expenses = [self.expense(description=f'Tea {n}', category='Food' if n % 2 else 'Snacks') for n in range(activity.MANY + 2)]
        self.client.post(reverse('expense-bulk-edit'), {'expense_ids': [e.pk for e in expenses], 'bulk_category': 'Dining Out',
                                                          'bulk_payment_method': 'UPI'})
        self.assertEqual(self.lines(), [('CHANGE', 'expense', '')])
        details = ' | '.join(self.row()['details'])
        for said in ('Dining Out', 'UPI', 'and 9 more'):
            self.assertIn(said, details)

    def test_added_and_taken_back_in_one_go_is_nothing(self):
        self.request(lambda: self.expense().delete())
        self.assertEqual(self.lines(), [])

    def test_two_edits_in_one_request_are_one_line(self):
        expense = self.expense()

        def edit():
            for amount in ('100', '200'):
                expense.amount = Decimal(amount)
                expense.save()
        self.request(edit)
        line = Activity.objects.get()
        self.assertEqual((line.facts['was'], line.facts['set']), ({'amount': '1800'}, {'amount': '200'}))

    def test_what_a_schedule_posts_is_not_a_line(self):
        from expenses.views.mixins import process_user_recurring_transactions
        RecurringTransaction.objects.create(user=self.user, transaction_type='EXPENSE', amount=299, description='Airtel', category='Bills',
                                            account=self.account, frequency='MONTHLY', start_date=timezone.localdate())
        self.request(lambda: process_user_recurring_transactions(User.objects.get(pk=self.user.pk), force=True))
        self.assertEqual((Expense.objects.count(), self.lines()), (1, []))

    def test_add_it_now_is_something_the_person_did(self):
        today = timezone.localdate()
        for kind, mode, start, more in (('EXPENSE', 'early', today - timedelta(days=5), {'category': 'Food'}), ('INCOME', 'early', today - timedelta(days=5), {'source': 'Salary'}),
                                        ('EXPENSE', '', today, {'category': 'Bills'})):
            with self.subTest(kind, mode=mode):
                schedule = RecurringTransaction.objects.create(user=self.user, transaction_type=kind, description=f'Gym {kind} {mode}', amount=Decimal('900'), currency='₹',
                                                               frequency='MONTHLY', start_date=start, account=self.account, **more)
                if mode:
                    RecurringTransaction.objects.filter(pk=schedule.pk).update(last_processed_date=start)
                    schedule.refresh_from_db(); schedule.save()
                Activity.objects.all().delete()
                self.client.post(reverse('recurring-run-now', args=[schedule.uuid]), {'mode': mode})
                self.assertEqual(self.lines(), [('ADD', kind.lower(), f'Gym {kind} {mode} (Recurring)')])

    def test_deleting_the_account_for_good(self):
        from expenses.views.settings import delete_user_account

        def leave():
            self.expense()
            delete_user_account(self.user.pk)
        self.request(leave)
        self.assertEqual(Activity.objects.count(), 0)

    def test_older_than_a_year_goes(self):
        for days in (400, 300):
            Activity.objects.create(user=self.user, action='ADD', kind='expense', title=str(days), date=timezone.localdate(),
                                    created_at=timezone.now() - timedelta(days=days))
        cache.clear()
        self.request(self.expense)
        self.assertEqual([title for _a, _k, title in self.lines()], ['300', 'Dinner'])


class ThroughTheAppTests(Base):
    """The same, through the pages people use."""

    def post(self, name, data, *args, agent=IPHONE, **more):
        return self.client.post(reverse(name, args=args), data, HTTP_USER_AGENT=agent, **more)

    def test_income_through_its_form(self):
        self.post('income-create', {'date': timezone.localdate().isoformat(), 'amount': '5000', 'source_type': 'Salary',
                                    'description': 'Site', 'account': self.account.pk, 'currency': '₹'}, agent=WINDOWS)
        self.assertEqual(Income.objects.count(), 1)
        self.assertEqual(self.lines(), [('ADD', 'income', 'Site')])
        self.assertEqual(Activity.objects.get().device, 'Chrome, Windows')

    def test_a_budget_limit(self):
        import json
        month = timezone.localdate().strftime('%Y-%m')
        for amount in ('6000', '7500'):
            answer = self.client.put(reverse('budgets-api-limit'), json.dumps(
                {'category_id': str(self.category.uuid), 'month': month, 'amount': amount, 'scope': 'every_month'}),
                content_type='application/json')
            self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(BudgetLimitVersion.objects.count(), 1)
        self.assertEqual(self.lines(), [('ADD', 'budget', 'Dining Out'), ('CHANGE', 'budget', 'Dining Out')])
        self.assertEqual((self.row()['name'], self.row()['details']), ('Dining Out limit', ['₹6,000 → ₹7,500']))

    def test_the_language(self):
        self.post('language-settings', {'language': 'hi'})
        line = Activity.objects.get()
        self.assertEqual((line.kind, line.target, line.facts), ('settings', 'language', {'set': {'language': 'hi'}, 'was': {'language': 'en'}}))

    def test_signing_in_and_a_new_device(self):
        self.client.logout()
        for agent in (IPHONE, IPHONE, WINDOWS):
            self.client.post(reverse('account_login'), {'login': 'asha', 'password': 'pw'}, HTTP_USER_AGENT=agent)
            self.client.logout()
        said = list(Activity.objects.order_by('id').values_list('action', 'device', 'facts'))
        self.assertEqual(said, [('SIGNIN', 'Safari, iPhone', {'set': {}}), ('SIGNIN', 'Safari, iPhone', {'set': {}}),
                                ('SIGNIN', 'Chrome, Windows', {'set': {'new_device': True}})])

    def test_an_import_is_one_line_and_so_is_its_undo(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        day = timezone.localdate().strftime('%d/%m/%Y')
        file = SimpleUploadedFile('dec.csv', f'Date,Amount,Description,Category\n{day},100,Tea,Food\n{day},200,Lunch,Food\n'.encode())
        self.client.post(reverse('upload'), {'file': file, 'account': self.account.pk, 'currency': '₹'})
        self.assertEqual(Expense.objects.count(), 2)
        self.assertEqual(self.lines(), [('ADD', 'import', 'dec.csv')])
        self.assertEqual((self.row()['name'], self.row()['details']), ('2 entries', ['From dec.csv']))
        self.client.post(reverse('import-undo', args=[self.user.import_batches.get().uuid]))
        self.assertEqual(self.lines(), [('ADD', 'import', 'dec.csv'), ('DELETE', 'import', 'dec.csv')])

    def test_what_was_said_of_money_moved_into_an_nps(self):
        nps = Account.objects.create(user=self.user, name='My NPS', account_type='NPS', balance=0, deposit_principal=Decimal('100000'))
        paid = [Transfer.objects.create(user=self.user, from_account=self.account, to_account=nps, amount=Decimal(n), date=timezone.localdate()) for n in (600, 50)]
        self.client.post(reverse('account-principal', args=[nps.uuid]), {'asked': [t.pk for t in paid], 'part': [paid[0].pk]})
        self.assertEqual((self.row()['name'], self.row()['details']), ('My NPS', ['Part of the principal: ₹600', 'New money: ₹50']))

    def test_an_import_cut_short_is_a_line_for_what_it_wrote(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from expenses.importing import service
        from expenses.views import misc
        day = timezone.localdate().strftime('%d/%m/%Y')
        text = 'Date,Amount,Description,Category\n' + ''.join(f'{day},{n}00,Shop {n},Food\n' for n in range(1, 6))
        send = lambda: self.client.post(reverse('upload'), {'file': SimpleUploadedFile('dec.csv', text.encode()), 'account': self.account.pk, 'currency': '₹'})
        with mock.patch.object(service, 'BATCH_SIZE', 2), mock.patch.object(misc, 'IMPORT_BUDGET_SECONDS', 0):
            send()
        self.assertEqual(self.lines(), [('ADD', 'import', 'dec.csv')])          # (they may never come back to it)
        self.assertEqual(self.row()['name'], '2 entries')
        send()                                                                  # and when they do, what the rest was
        self.assertEqual(self.lines(), [('ADD', 'import', 'dec.csv')] * 2)
        self.assertEqual(sorted(line.facts['set']['count'] for line in Activity.objects.all()), [2, 3])

    def test_amounts_in_the_reminder_switched_from_the_question_about_it(self):
        self.client.post(reverse('prompt-state'), json.dumps({'key': 'reminder_amounts', 'action': 'choice', 'value': 'off'}), content_type='application/json')
        self.assertFalse(UserProfile.objects.get(user=self.user).reminder_amounts)
        self.assertEqual((self.row()['name'], self.row()['details']), ('Show amounts in the reminder', ['On → Off']))

    @override_settings(FAMILY_ENABLED=True)
    def test_what_an_owner_does_to_the_family(self):
        from expenses.models import Household, HouseholdMember
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)
        riya = User.objects.create_user('riya', password='pw', first_name='Riya')
        home = Household.objects.create(name='Home', owner=self.user)
        HouseholdMember.objects.create(household=home, user=self.user)
        hers = HouseholdMember.objects.create(household=home, user=riya)
        self.client.post(reverse('family-member-remove', args=[hers.pk]))
        self.assertFalse(HouseholdMember.objects.filter(user=riya).exists())
        self.assertEqual((self.row()['name'], self.row()['details']), ('Home', ['Riya removed']))
        self.assertEqual(Activity.objects.filter(user=riya).count(), 0)         # (it is not something they did: a notice tells them)
        self.client.post(reverse('family-delete'), {'confirm_name': 'Home'})
        self.assertFalse(Household.objects.exists())
        self.assertEqual(self.lines(), [('CHANGE', 'family', 'Home'), ('DELETE', 'family', 'Home')])


class PageTests(Base):
    def test_an_import_that_finds_only_duplicates_says_nothing(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from expenses.importing import service
        day = timezone.localdate().strftime('%d/%m/%Y')
        text = f'Date,Amount,Description,Category\n{day},100,Tea,Food\n{day},200,Lunch,Food\n'.encode()
        send = lambda: self.client.post(reverse('upload'), {'file': SimpleUploadedFile('dec.csv', text), 'account': self.account.pk, 'currency': '₹'})
        send()
        send()
        self.assertEqual(self.lines(), [('ADD', 'import', 'dec.csv')])
        # the same file confirmed in two tabs: the second finds its rows taken only as it writes them
        Expense.objects.all().delete()
        Activity.objects.all().delete()
        with mock.patch.object(service, 'save_batch'):
            send()
        self.assertEqual(self.lines(), [])

    def test_closing_and_reopening_an_account_is_called_that(self):
        sbi = Account.objects.create(user=self.user, name='SBI', account_type='SAVINGS_ACCOUNT', balance=Decimal('0'), currency='₹')
        today, before = timezone.localdate(), timezone.localdate() - timedelta(days=3)
        page = reverse('account-detail', args=[sbi.uuid])
        close = lambda day: self.client.post(reverse('account-close', args=[sbi.uuid]), {'closed_on': day.isoformat()})
        close(today)
        self.assertEqual(self.lines(), [('CLOSE', 'account', 'SBI')])
        row = self.row()
        self.assertEqual((row['action'], row['said'], row['details'], row['url']), ('Closed', 'SBI closed', [], page))
        self.client.post(reverse('account-restore', args=[sbi.uuid]))
        row = self.row()
        self.assertEqual((row['action'], row['said'], row['details'], row['url']), ('Reopened', 'SBI reopened', [], page))
        close(before)
        self.assertEqual(self.lines(), [(action, 'account', 'SBI') for action in ('CLOSE', 'REOPEN', 'CLOSE')])
        self.assertEqual(self.row()['details'], ['Closed on ' + before.strftime('%-d %b %Y')])
        count = lambda action: len(self.page(action=action).context['rows'])
        self.assertEqual((count('CLOSE'), count('REOPEN'), count('CHANGE'), count('DELETE')), (2, 1, 0, 0))
        self.assertNotContains(self.page(), 'active<')

    def test_a_policy_goes_with_its_account_without_a_line(self):
        from expenses.models import PhysicalAsset
        policy = PhysicalAsset.objects.create(user=self.user, name='LIC', asset_class='INSURANCE', acquisition_cost=Decimal('1000'), currency='₹')
        lic = Account.objects.create(user=self.user, name='LIC', account_type='LIFE_INSURANCE', currency='₹', linked_physical_asset=policy)
        self.client.post(reverse('account-close', args=[lic.uuid]), {'closed_on': timezone.localdate().isoformat()})
        policy.refresh_from_db()
        self.assertFalse(policy.is_active)
        self.client.post(reverse('account-restore', args=[lic.uuid]))
        policy.refresh_from_db()
        self.assertTrue(policy.is_active)
        self.assertEqual(self.lines(), [('CLOSE', 'account', 'LIC'), ('REOPEN', 'account', 'LIC')])

    def test_switching_other_things_off_says_what_it_did(self):
        from expenses.models import Holding
        plan = RecurringTransaction.objects.create(user=self.user, transaction_type='EXPENSE', amount=Decimal('649'), description='Netflix', currency='₹',
                                                   category='Dining Out', frequency='MONTHLY', start_date=timezone.localdate() + timedelta(days=5), account=self.account)
        for on, said in ((False, 'Cancelled'), (True, 'Reactivated')):
            def switch():
                plan.is_active = on
                plan.save()
            self.request(switch)
            self.assertEqual((self.row()['said'], self.row()['details']), ('Netflix changed', [said]))
        funds = Account.objects.create(user=self.user, name='Zerodha', account_type='DEMAT', currency='₹')
        fund = Holding.objects.create(account=funds, instrument_name='Nifty 50', units=Decimal('1'), avg_cost=Decimal('100'))
        self.client.post(reverse('holding-delete', args=[fund.pk]))
        self.assertEqual((self.row()['said'], self.row()['details'], self.row()['url']), ('Nifty 50 deleted', [], ''))

    def test_lines_from_before_closing_had_a_name(self):
        from importlib import import_module

        from django.apps import apps
        for kind, now in (('account', {'is_active': False}), ('account', {'is_active': True}), ('account', {'name': 'SBI'}), ('holding', {'is_active': False}),
                          ('schedule', {'is_active': False}), ('account', {'count': 12, 'all': {'is_active': False}})):
            Activity.objects.create(user=self.user, action='CHANGE', kind=kind, title='X', date=timezone.localdate(), facts={'set': now})
        import_module('expenses.migrations.0176_activity_closed_accounts').name_them(apps, None)
        self.assertEqual([action for action, _kind, _title in self.lines()], ['CLOSE', 'REOPEN', 'CHANGE', 'DELETE', 'CHANGE', 'CLOSE'])
        self.assertEqual(self.page().status_code, 200)

    def test_only_ones_own(self):
        other = User.objects.create_user('rohan', password='pw')
        Activity.objects.create(user=other, action='ADD', kind='expense', title='Secret', date=timezone.localdate())
        page = self.page()
        self.assertNotContains(page, 'Secret')
        self.assertContains(page, 'Nothing here yet')
        self.client.logout()
        self.assertEqual(self.page().status_code, 302)

    def test_a_setting_opens_the_part_of_the_profile_page_it_is_on(self):
        page = reverse('profile-settings')
        for name, where in (('wallet_animations', '#appearance'), ('alert_prefs', '#alerts'), ('simple_layout', '#home'), ('first_name', '')):
            Activity.objects.all().delete()
            Activity.objects.create(user=self.user, action='CHANGE', kind='settings', target=name, date=timezone.localdate())
            self.assertEqual(self.row()['url'], page + where, name)

    def test_a_line_opens_what_it_tells_of_while_that_is_there(self):
        self.request(self.expense)
        expense = Expense.objects.get()
        self.assertEqual(self.row()['url'], reverse('expense-edit', args=[expense.uuid]))
        expense.delete()
        self.assertEqual(self.row()['url'], '')

    def test_search_and_filters(self):
        self.request(self.expense)
        self.request(lambda: Category.objects.create(user=self.user, name='Travel'))
        count = lambda **query: len(self.page(**query).context['rows'])
        self.assertEqual((count(), count(search='dinn'), count(about='budgets'), count(about='entries'), count(action='DELETE')), (2, 1, 1, 1, 0))
        self.assertContains(self.page(search='zzz'), 'Nothing found')

    def test_names_are_escaped(self):
        self.request(lambda: self.expense(description='<b>x</b>'))
        self.assertNotContains(self.page(), '<b>x</b>')

    def test_the_same_few_queries_however_many_lines(self):
        def queries():
            with CaptureQueriesContext(connection) as found:
                self.page()
            return len(found)
        self.request(self.expense)
        self.page()
        few = queries()
        for n in range(8):
            self.request(lambda n=n: self.expense(description=f'Tea {n}'))
        self.page()
        self.assertEqual(queries(), few)

    def test_every_kind_can_be_shown(self):
        from expenses.activity_page import KINDS, SETTINGS
        for name in KINDS:
            for action in ('ADD', 'CHANGE', 'DELETE', 'CLOSE', 'REOPEN'):
                Activity.objects.create(user=self.user, action=action, kind=name, title='X', target='', date=timezone.localdate())
        for name in SETTINGS:
            Activity.objects.create(user=self.user, action='CHANGE', kind='settings', target=name, date=timezone.localdate(),
                                    facts={'set': {name: True}, 'was': {name: False}})
        for language in ('en', 'hi', 'mr'):
            type(self.user.profile).objects.filter(user=self.user).update(language=language)
            for page in (1, 2, 3, 4, 5):
                self.assertEqual(self.page(page=page).status_code, 200)

    def test_every_watched_kind_has_words(self):
        from expenses.activity_page import KINDS
        self.assertFalse({spec.kind for spec in activity.WATCHED.values()} - set(KINDS))
        for model, spec in activity.WATCHED.items():            # (a renamed column must not go unnoticed)
            for path in (*spec.fields, *spec.facts, *filter(None, (spec.title, spec.currency))):
                model._base_manager.values(path).first()

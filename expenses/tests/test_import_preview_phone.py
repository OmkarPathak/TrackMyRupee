"""The import preview as a phone lists it, a category picked in it, and the other pages that got a phone layout with it:
Notifications, the reconciliation history and the cookie question."""
import json
import re
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, AccountReconciliation, Category, Expense, Notification
from expenses.templatetags.digit_filters import short_ago
from expenses.tests import test_import_preview_undo as previews

D = Decimal
HEADER = ['Date', 'Description', 'Amount', 'Category']


def phone_part(html):
    return html[html.index('class="import-phone'):html.index('class="import-row"')]


class ChosenCategoryTests(previews.Base):
    ROWS = [HEADER, ['2026-09-01', 'Tea', 50, 'Food'], ['2026-09-02', 'Bus', 30, 'Food'], ['2026-09-03', 'Barber', 200, 'Hair']]

    def setUp(self):
        super().setUp()
        for name in ('Food', 'Transport'):
            Category.objects.get_or_create(user=self.user, name=name)
        self.ids = [d.row_id for d in self.preview(self.ROWS).context['rows']]

    def test_a_category_picked_in_the_preview_is_the_one_saved(self):
        self.do_import(self.ROWS, **{f'cat_{self.ids[1]}': 'Transport'})
        self.assertEqual(dict(Expense.objects.values_list('description', 'category')),
                         {'Tea': 'Food', 'Bus': 'Transport', 'Barber': 'Hair'})

    def test_a_category_that_is_not_theirs_is_ignored(self):
        Category.objects.create(user=User.objects.create_user('someone'), name='Secret')
        self.do_import(self.ROWS, **{f'cat_{self.ids[0]}': 'Secret', f'cat_{self.ids[1]}': 'Nonsense', 'cat_x': 'Transport'})
        self.assertEqual(Expense.objects.get(description='Tea').category, 'Food')
        self.assertEqual(Expense.objects.get(description='Bus').category, 'Food')
        self.assertFalse(Category.objects.filter(user=self.user, name__in=['Secret', 'Nonsense']).exists())

    def test_a_new_name_from_the_file_is_not_created_once_every_row_of_it_is_changed(self):
        self.do_import(self.ROWS, **{f'cat_{self.ids[2]}': 'Transport'})
        self.assertFalse(Category.objects.filter(user=self.user, name='Hair').exists())

    def test_the_choice_is_kept_when_the_file_is_checked_again(self):
        html = self.preview(self.ROWS, **{f'cat_{self.ids[1]}': 'Transport'}).content.decode()
        self.assertIn(f'<input type="hidden" name="cat_{self.ids[1]}" value="Transport">', html)
        self.assertNotIn(f'name="cat_{self.ids[0]}"', html)

    def test_the_choices_sent_as_one_field_are_read_the_same(self):
        self.do_import(self.ROWS, shown=','.join(self.ids), include=','.join(self.ids[:2]),
                       picked=json.dumps({f'cat_{self.ids[1]}': 'Transport', 'cat_x': 5}))
        self.assertEqual(dict(Expense.objects.values_list('description', 'category')), {'Tea': 'Food', 'Bus': 'Transport'})

    def test_choices_that_cannot_be_read_are_ignored(self):
        for picked in ('{', '[1]', '5', 'null'):
            self.assertEqual(self.preview(self.ROWS, picked=picked).status_code, 200)


class PhoneListTests(previews.Base):
    def rows(self, *more):
        Expense.objects.create(user=self.user, date=date(2026, 9, 5), amount=D('700'), description='Dinner with Asha',
                               category='Food', currency='₹', base_amount=D('700'), exchange_rate=1, account=self.bank)
        return [HEADER, ['2026-09-01', 'Tea', 50, 'Food'], ['2026-09-02', 'Bus', '30.50', 'Food'],
                ['2026-09-02', 'Lunch', 200, 'Food'], ['2026-09-06', 'ASHA PAYMENT', 700, 'Food'], ['someday', 'Bad', 10, 'Food'],
                ['2026-09-07', 'Salary', -5000, ''], *more]

    def test_every_row_is_in_exactly_one_group_and_the_counts_add_up(self):
        context = self.preview(self.rows()).context
        self.assertEqual(context['phone_counts'], {'all': 6, 'new': 3, 'review': 2, 'skipped': 1})
        self.assertEqual([d.row.description for d in context['phone_review']], ['ASHA PAYMENT', 'Bad'])
        self.assertEqual([(day, [d.row.description for d in found]) for day, found in context['phone_days']],
                         [(date(2026, 9, 2), ['Bus', 'Lunch']), (date(2026, 9, 1), ['Tea'])])
        self.assertEqual([d.row.description for d in context['phone_skipped']], ['Salary'])

    def test_an_exact_duplicate_is_among_the_skipped(self):
        context = self.preview(self.rows(['2026-09-05', 'Dinner with Asha', 700, 'Food'])).context
        self.assertIn('Dinner with Asha', [d.row.description for d in context['phone_skipped']])

    def test_the_list_sends_nothing_of_its_own(self):
        """The table's boxes are the ones the form sends: a second set of names would send every row twice."""
        html = self.preview(self.rows()).content.decode()
        phone = phone_part(html)
        self.assertNotIn(' name="', phone)
        self.assertEqual(phone.count('data-import-tick'), html.count('name="include"'))
        self.assertEqual(phone.count('data-tx-open'), 6)

    def test_the_bar_says_how_many_rows_and_how_much_spending(self):
        phone = phone_part(self.preview(self.rows()).content.decode())
        self.assertIn('<span data-import-count>3</span> selected', phone)
        self.assertIn('data-import-total="280.50">₹280.50<', phone)

    def test_money_in_is_not_spending(self):
        rows = [HEADER, ['2026-09-01', 'Tea', 50, 'Food'], ['2026-09-07', 'Salary', -5000, '']]
        html = self.preview(rows, import_income='1').content.decode()
        self.assertIn('data-import-total="50">₹50<', html)
        self.assertEqual(html.count('data-spend='), 1)

    def test_an_error_shows_its_reason(self):
        self.assertIn('Invalid date format', phone_part(self.preview(self.rows()).content.decode()))

    def test_descriptions_are_escaped(self):
        html = self.preview([HEADER, ['2026-09-01', '<img src=x>', 50, 'Food']]).content.decode()
        self.assertNotIn('<img src=x>', html)

    def test_the_help_is_folded_away_on_the_import_page(self):
        html = self.client.get(reverse('upload')).content.decode()
        self.assertIn('data-bs-target="#import-how"', html)
        self.assertNotIn('data-tmr-hint="import-matching"', html)


class ShortAgoTests(SimpleTestCase):
    def test_the_unit_follows_the_age(self):
        now = timezone.now()
        for age, text in ((timedelta(seconds=20), 'Now'), (timedelta(minutes=5, seconds=5), '5 min'),
                          (timedelta(hours=6, minutes=1), '6 h'), (timedelta(days=3, hours=2), '3 d'), (timedelta(seconds=-30), 'Now')):
            self.assertEqual(short_ago(now - age), text)


class OtherPhonePagesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('reader', password='pw')
        self.user.profile.has_seen_tutorial = True
        self.user.profile.save()
        self.client.force_login(self.user)

    def test_notifications_are_under_their_day_with_a_dot_on_the_unread(self):
        Notification.objects.filter(user=self.user).delete()
        for title, days, read in (('Bill due', 0, False), ('Goal reached', 1, True)):
            n = Notification.objects.create(user=self.user, title=title, message='m', slug=title, is_read=read, link='/dashboard/')
            Notification.objects.filter(pk=n.pk).update(created_at=timezone.now() - timedelta(days=days))
        html = self.client.get(reverse('notification-list')).content.decode()
        phone = html[html.index('id="mobileGridView"'):]
        places = [phone.index(text) for text in ('Good to know', 'Bill due', '<span>Yesterday</span>', 'Goal reached')]
        self.assertEqual(places, sorted(places))
        self.assertEqual(phone.count('data-alert>'), 1)          # the unread one is open; the read one is history

    def test_the_reconciliation_history_lists_each_check(self):
        account = Account.objects.create(user=self.user, name='Bank', account_type='BANK', balance=D('100'), currency='₹')
        for day, status, diff, note in ((date(2026, 12, 1), 'MATCHED', D('0'), ''), (date(2026, 11, 1), 'OPEN', D('-500'), 'Ask <b>them</b>')):
            AccountReconciliation.objects.create(
                user=self.user, account=account, statement_date=day, statement_balance=D('246800'), app_balance=D('246800') - diff,
                difference=diff, status=status, note=note)
        html = self.client.get(reverse('account-reconciliation-history', args=[account.uuid])).content.decode()
        phone = html[html.index('id="reconciliation-phone"'):html.index('<table')]
        text = ' '.join(re.sub(r'<[^>]+>', ' ', phone).split())
        self.assertIn('1 Dec 2026 Statement ₹2,46,800 Matched', text)
        self.assertIn('1 Nov 2026 Statement ₹2,46,800 -₹500 &middot; Ask &lt;b&gt;them&lt;/b&gt; Left open', text)

    def test_the_cookie_question_is_short_on_a_phone_and_the_policy_names_the_services(self):
        html = self.client.get(reverse('privacy-policy')).content.decode()
        self.assertIn('May we use cookies to see which features are used?', html)
        section = html[html.index('id="section-3"'):]
        for needle in ('Google Analytics', 'PostHog', 'change your choice at any time'):
            self.assertIn(needle, section)

"""An assistant's entry is saved as it was said, or not at all: never dropped quietly, never in a name that only looks alike."""
from datetime import datetime, timedelta, timezone as utc
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from connector.audit import purge
from connector.models import AddedEntry
from connector.tools import ArgumentError
from connector.writes import _amount, _one
from expenses import account_closing
from expenses.models import Account, Category, Expense, Income, Transfer, UserProfile

from .test_writes import WriteBase


class NameTests(SimpleTestCase):
    def test_only_whole_words_count(self):
        names = ['Healthcare', 'Food & Dining', 'Car loan', 'किराना सामान', 'Axis Savings']
        for said, meant in (('car', 'Car loan'), ('dining', 'Food & Dining'), ('food and', None), ('axis', 'Axis Savings'), ('care', None),
                            ('किराना', 'किराना सामान'), ('किर', None), ('&', None), ('HEALTHCARE', 'Healthcare')):
            with self.subTest(said):
                if meant:
                    self.assertEqual(_one('category', said, names, 'category'), meant)
                else:
                    self.assertRaises(ArgumentError, _one, 'category', said, names, 'category')
        self.assertRaises(ArgumentError, _one, 'category', 'car', ['Healthcare', 'Food'], 'category')


class AmountTests(SimpleTestCase):
    def test_a_comma_that_does_not_group_thousands_is_asked_about(self):
        for said, meant in (('80,000', '80000'), ('1,20,000.50', '120000.50'), ('1,234,567', '1234567'), (450, '450'), ('12.5', '12.50')):
            self.assertEqual(_amount({'amount': said}), Decimal(meant), said)
        for said in ('12,50', '1,5', ',500', '1,2345', '1.234,50', '12,', '1,,000'):
            with self.subTest(said), self.assertRaises(ArgumentError):
                _amount({'amount': said})


class RequestIdTests(WriteBase):
    CALLS = (('add_expense', dict(amount=5, category='Food', account='HDFC Bank', description='Tea'), Expense),
             ('add_income', dict(amount=5, income_type='Other', account='HDFC Bank', description='Tea'), Income),
             ('add_transfer', dict(amount=5, from_account='HDFC Bank', to_account='Axis Savings', description='Tea'), Transfer))

    def test_a_reused_id_with_another_entry_says_so(self):
        yesterday = (self.today - timedelta(days=1)).isoformat()
        for name, first, model in self.CALLS:
            self.assertTrue(self.call(name, request_id='a1', **first)['saved'])
            for changes in (dict(amount=6), dict(date=yesterday), dict(description='Coffee')):
                with self.subTest(name, **changes):
                    self.assertIn('new request_id', self.call(name, request_id='a1', **{**first, **changes})['error'])
            self.assertEqual(model.objects.count(), 1)
            again = self.call(name, request_id='a1', **first)
            self.assertIn('nothing was added', again['note'])
            self.assertTrue(self.call(name, request_id='a2', **{**first, 'amount': 6})['saved'])

    def test_the_same_call_after_it_was_edited_in_the_app_is_still_the_same(self):
        self.spend(request_id='a1')
        Expense.objects.update(description='Lunch with Asha')
        self.assertIn('nothing was added', self.spend(request_id='a1')['note'])

    def test_after_an_undo_it_can_be_added_again(self):
        for name, first, _model in self.CALLS:
            entry = self.call(name, request_id='a1', **first)['entry_id']
            self.call('undo_entry', entry_id=entry)
            with self.subTest(name):
                again = self.call(name, request_id='a1', **first)
                self.assertNotEqual(again['entry_id'], entry)
                self.assertNotIn('nothing was added', again['note'])

    def test_an_entry_of_an_account_closed_since_is_not_taken_back(self):
        for name, first, model in self.CALLS:
            entry = self.call(name, request_id='a1', **first)['entry_id']
            held = Account.objects.get(user=self.user, name='HDFC Bank')
            account_closing.close(held, self.today, correct=True)
            with self.subTest(name):
                self.assertIn('HDFC Bank is closed', self.call('undo_entry', entry_id=entry)['error'])
                self.assertEqual(model.objects.count(), 1)
                self.assertIsNone(AddedEntry.objects.latest('pk').undone_at)
                account_closing.reopen(Account.objects.get(pk=held.pk))
                self.assertNotIn('error', self.call('undo_entry', entry_id=entry))
                self.assertEqual(model.objects.count(), 0)


class TheirDayTests(WriteBase):
    def test_today_is_the_day_where_the_person_is(self):
        self.client.force_login(self.user)
        self.client.cookies['django_timezone'] = 'America/New_York'
        self.client.get(reverse('settings-home'))
        self.assertEqual(UserProfile.objects.get(user=self.user).timezone, 'America/New_York')
        self.client.cookies.clear()                 # (an assistant brings none)
        real = timezone.now()
        early = datetime(real.year, real.month, real.day, 1, 0, tzinfo=utc.utc)       # 6.30 in the morning in India, the evening before in New York
        with patch('django.utils.timezone.now', return_value=early):
            self.assertEqual(self.call('get_context')['today'], (early - timedelta(days=1)).date().isoformat())
            self.assertEqual(self.spend()['date'], (early - timedelta(days=1)).date().isoformat())
            self.assertIn('a day ahead', self.spend(date=early.date().isoformat())['error'])
            UserProfile.objects.filter(user=self.user).update(timezone='Not/AZone')
            self.assertEqual(self.spend(amount=7)['date'], early.date().isoformat())

    def test_a_made_up_zone_is_not_kept(self):
        self.client.force_login(self.user)
        self.client.cookies['django_timezone'] = '../../etc/passwd'
        self.client.get(reverse('settings-home'))
        self.assertEqual(UserProfile.objects.get(user=self.user).timezone, '')


class ForgettingTests(WriteBase):
    def test_what_was_deleted_in_the_app_is_erased_after_90_days(self):
        kept, gone = self.spend()['entry_id'], self.spend(amount=9)['entry_id']
        Expense.objects.get(uuid=gone).delete()
        cache.delete('connector:audit-purged')
        purge()
        self.assertEqual(AddedEntry.objects.count(), 2)
        AddedEntry.objects.update(created_at=timezone.now() - timedelta(days=91))
        cache.delete('connector:audit-purged')
        purge()
        self.assertEqual([str(r.entry) for r in AddedEntry.objects.all()], [kept])

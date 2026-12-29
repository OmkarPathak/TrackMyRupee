"""What "Your usual" offers (expenses/usual.py): each person's own entries, ranked by what they are likely to add now."""
from datetime import datetime, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from expenses.models import Account, Expense, Income, RecurringTransaction, Transfer
from expenses.usual import rank, usual_amount, usual_expenses, usual_incomes, usual_moves


class RankTests(SimpleTestCase):
    """The order, at a moment that is fixed: Friday 18 December 2026, 9 in the morning."""
    now = timezone.make_aware(datetime(2026, 12, 18, 9))

    def rows(self, name, days, hour=None):
        """Entries this many days ago; without an hour, brought in later and all at once."""
        out = []
        for ago in days:
            day = (self.now - timedelta(days=ago)).date()
            made = self.now if hour is None else timezone.make_aware(datetime(day.year, day.month, day.day, hour))
            out.append({'name': name, 'date': day, 'created_at': made, 'amount': 1})
        return out

    def order(self, *groups):
        rows = sorted((r for g in groups for r in g), key=lambda r: r['date'], reverse=True)
        return [g[0]['name'] for g in rank(rows, lambda r: r['name'], 9, now=self.now)]

    def test_what_is_done_lately_comes_before_what_used_to_be_done(self):
        self.assertEqual(self.order(self.rows('old', [70, 71, 72, 73, 74]), self.rows('new', [1, 2, 3])), ['new', 'old'])

    def test_the_morning_shows_what_is_added_in_the_morning(self):
        days = [1, 2, 3, 4, 5]
        self.assertEqual(self.order(self.rows('dinner', days, 21), self.rows('chai', days, 8)), ['chai', 'dinner'])

    def test_the_weekday_counts(self):
        self.assertEqual(self.order(self.rows('on Mondays', [4, 11, 18, 25]), self.rows('on Fridays', [7, 14, 21, 28])), ['on Fridays', 'on Mondays'])

    def test_what_is_due_this_month_moves_up_and_steps_back_when_it_is_done(self):
        others = [self.rows(n, [1, 4, 7, 10, 13, 16]) for n in 'ab']
        self.assertEqual(self.order(self.rows('rent', [30, 61]), *others)[0], 'rent')
        self.assertEqual(self.order(self.rows('rent', [2, 32, 63]), *others)[-1], 'rent')

    def test_what_was_added_today_steps_back(self):
        self.assertEqual(self.order(self.rows('chai', [0, 1, 2, 3]), self.rows('bus', [1, 2, 3, 4])), ['bus', 'chai'])
        # two a day is normal here: one today, so one is still to come
        self.assertEqual(self.order(self.rows('chai', [0, 1, 1, 2, 2, 3, 3]), self.rows('bus', [1, 2, 3, 4])), ['chai', 'bus'])

    def test_the_amount(self):
        for amounts, wanted in (([20], 20), ([25, 25, 20, 20, 20], 25), ([30, 20, 20, 20], 20), ([412, 890, 77], None), ([320, 330], None)):
            self.assertEqual(usual_amount(amounts), wanted, amounts)


class OwnEntriesTests(TestCase):
    def setUp(self):
        self.user, self.other = (User.objects.create_user(n, password='x') for n in ('one', 'two'))
        self.bank, self.cash, self.closed = (Account.objects.create(user=self.user, name=n, account_type=t, balance=9000)
                                             for n, t in (('Bank', 'SAVINGS_ACCOUNT'), ('Cash box', 'CASH_WALLET'), ('Old bank', 'SAVINGS_ACCOUNT')))
        self.ids = {self.bank.pk, self.cash.pk}
        self.today = timezone.localdate()

    def spend(self, description, amounts, user=None, account=None, first=1, **more):
        for n, amount in enumerate(amounts):
            Expense.objects.create(user=user or self.user, date=self.today - timedelta(days=first + n), amount=amount, description=description, category='Food',
                                   account=account, payment_method='UPI', **more)

    def test_each_person_sees_their_own(self):
        self.spend('Chai', [20, 20], account=self.bank)
        self.spend('Vada pav', [15, 15], user=self.other)
        self.assertEqual([u['description'] for u in usual_expenses(self.user, self.ids, 4)], ['Chai'])
        self.assertEqual([u['description'] for u in usual_expenses(self.other, set(), 4)], ['Vada pav'])

    def test_the_same_words_are_one_thing(self):
        self.spend('Groceries', [812, 455], account=self.bank)
        self.spend('groceries ', [90], account=self.bank, first=4)
        found = usual_expenses(self.user, self.ids, 4)
        self.assertEqual([(u['description'], u['amount']) for u in found], [('Groceries', None)])

    def test_a_closed_account_is_not_filled_in(self):
        self.spend('Milk', [60], account=self.closed)
        self.spend('Milk', [60], account=self.bank, first=5)
        self.assertEqual(usual_expenses(self.user, self.ids, 4)[0]['account_id'], self.bank.pk)
        self.spend('Eggs', [70, 70], account=self.closed)
        self.assertIsNone(next(u for u in usual_expenses(self.user, self.ids, 4) if u['description'] == 'Eggs')['account_id'])

    def schedule(self, kind, **fields):
        return RecurringTransaction.objects.create(user=self.user, transaction_type=kind, frequency='MONTHLY', start_date=self.today, **fields)

    def test_what_a_schedule_adds_is_not_offered_until_it_is_stopped(self):
        self.spend('Netflix (Recurring)', [199, 199], account=self.bank)
        schedule = self.schedule('EXPENSE', amount=199, description='Netflix', account=self.bank)
        self.assertEqual(usual_expenses(self.user, self.ids, 4), [])
        RecurringTransaction.objects.filter(pk=schedule.pk).update(is_active=False)
        self.assertEqual([u['description'] for u in usual_expenses(self.user, self.ids, 4)], ['Netflix'])

    def test_incomes(self):
        for description, source, amount in (('Tuition', 'Freelance / Consulting', 3000), ('', 'Cashback & Rewards', 12), ('Salary', 'Salary', 50000)):
            Income.objects.create(user=self.user, date=self.today - timedelta(days=3), amount=amount, description=description, source_type=source, account=self.bank)
        self.schedule('INCOME', amount=50000, description='Salary', account=self.bank)
        found = usual_incomes(self.user, self.ids, 4)
        self.assertEqual({(u['description'], u['source_type'], u['amount']) for u in found}, {('Tuition', 'Freelance / Consulting', Decimal(3000)), ('', 'Cashback & Rewards', Decimal(12))})

    def test_moves(self):
        def move(source, target, amount, ago):
            Transfer.objects.create(user=self.user, date=self.today - timedelta(days=ago), amount=amount, from_account=source, to_account=target)
        move(self.bank, self.cash, 500, 2)
        move(self.bank, self.cash, 500, 9)
        move(self.cash, self.bank, 40, 1)
        move(self.bank, self.closed, 10, 1)
        found = {(u['from_account_id'], u['to_account_id']): u['amount'] for u in usual_moves(self.user, self.ids, 4)}
        self.assertEqual(found, {(self.bank.pk, self.cash.pk): 500, (self.cash.pk, self.bank.pk): None})
        self.schedule('TRANSFER', amount=500, description='Pocket money', from_account=self.bank, to_account=self.cash)
        self.assertNotIn(self.cash.pk, [u['to_account_id'] for u in usual_moves(self.user, self.ids, 4)])

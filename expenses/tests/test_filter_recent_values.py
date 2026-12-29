"""The filter options API says which values were used last, for the lists too long to show whole."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone

from expenses.models import Account, Expense, Income, Transfer
from expenses.tests.test_filters_audit import Base


class RecentValuesTests(Base):
    def setUp(self):
        super().setUp()
        self.day = timezone.localdate()

    def recent(self, key, page='expenses', **params):
        return self.client.get('/api/filters/options/', {'page': page, 'filter': key, **params}).json()['recent']

    def test_categories_used_last_come_first_and_a_future_one_does_not_count(self):
        for days, name in enumerate(['Tea', 'Books', 'Cab', 'Rent', 'Gym', 'Pets', 'Toys', 'Milk', 'Gifts']):
            self.expense(10, category=name, when=self.day - timedelta(days=days))
        self.expense(10, category='Trip', when=self.day + timedelta(days=9))
        self.assertEqual(self.recent('category'), ['Tea', 'Books', 'Cab', 'Rent', 'Gym', 'Pets', 'Toys'])
        self.assertEqual(self.recent('category', q='t'), [])            # (a search is not cut short)

    def test_a_short_list_needs_none(self):
        self.expense(10, category='Tea')
        self.assertEqual(self.recent('category'), [])

    def test_accounts_count_income_and_both_sides_of_a_transfer(self):
        more = [Account.objects.create(user=self.user, name=f'A{i}', balance=Decimal('1000'), currency='₹') for i in range(8)]
        self.expense(10, when=self.day - timedelta(days=3))                                                            # Cash
        Income.objects.create(user=self.user, account=more[5], amount=10, source='Pay', date=self.day - timedelta(days=1), currency='₹')
        Transfer.objects.create(user=self.user, from_account=more[1], to_account=more[2], amount=10, converted_amount=10, date=self.day)
        found = self.recent('account')
        self.assertEqual(set(found[:2]), {str(more[1].pk), str(more[2].pk)})
        self.assertEqual(found[2:], [str(more[5].pk), str(self.cash.pk)])

    def test_another_persons_entries_are_not_looked_at(self):
        other = User.objects.create_user(username='someone', password='pw')
        purse = Account.objects.create(user=other, name='Purse', balance=Decimal('100'), currency='₹')
        for i in range(9):
            self.expense(10, category=f'C{i}', when=self.day - timedelta(days=i))
        Expense.objects.create(user=other, account=purse, amount=5, date=self.day, category='C8', description='x', currency='₹')
        self.assertNotIn('C8', self.recent('category'))

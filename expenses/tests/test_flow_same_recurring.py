"""Setting up the same rent or bill twice says so in plain words, not with the name of a database rule."""
import uuid
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, RecurringTransaction, UserProfile


class SameRecurringTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('tenant', password='x')
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True, tier='PRO', subscription_end_date=timezone.now() + timedelta(days=99))
        self.client.force_login(self.user)
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=90000, currency='₹')

    def confirm(self, **changes):
        data = {'description': 'Flat rent', 'amount': '12000', 'category': 'Rent', 'currency': '₹', 'frequency': 'MONTHLY',
                'account': self.bank.pk, 'start_date': (timezone.localdate() + timedelta(days=3)).isoformat(), 'idempotency_key': str(uuid.uuid4()), **changes}
        return self.client.post(reverse('flow-commit', args=['rentbill']), data, HTTP_HX_REQUEST='true')

    def test_the_same_one_twice_is_explained(self):
        self.assertEqual(self.confirm().status_code, 204)
        again = self.confirm()
        self.assertContains(again, 'You already have')
        self.assertContains(again, 'Flat rent')
        self.assertNotContains(again, 'unique_recurring_transaction')
        self.assertEqual(RecurringTransaction.objects.filter(user=self.user).count(), 1)

    def test_a_different_amount_is_another_one(self):
        self.confirm()
        self.assertEqual(self.confirm(amount='13000').status_code, 204)

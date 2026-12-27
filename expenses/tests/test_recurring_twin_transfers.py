"""Two schedules that look alike (two SIPs into one fund account) each post their own transfer."""
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, RecurringTransaction, Transfer, UserProfile
from expenses.views.mixins import process_user_recurring_transactions


class TwinTransferTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('twins', password='pw')
        UserProfile.objects.get_or_create(user=self.user)
        UserProfile.objects.filter(user=self.user).update(
            has_seen_tutorial=True, consent_granted=True, tier='PRO', currency='₹',
            subscription_end_date=timezone.now() + timedelta(days=30))
        self.user = User.objects.get(pk=self.user.pk)
        self.bank = Account.objects.create(user=self.user, name='HDFC Bank', account_type='SAVINGS_ACCOUNT', balance=100000, currency='₹')
        self.funds = Account.objects.create(user=self.user, name='Mutual funds', account_type='MUTUAL_FUND', balance=0, currency='₹')
        self.today = date(2027, 1, 15)                       # pinned, so "a month ago" is always the same day
        pinned = patch('django.utils.timezone.localdate', lambda *args, **kwargs: self.today)
        pinned.start()
        self.addCleanup(pinned.stop)

    def schedule(self, months_ago=0):
        """Due today; one that began a month earlier has already posted last month's."""
        start = date(2026, 12, 15) if months_ago else self.today
        last = start if months_ago else None
        return RecurringTransaction.objects.create(
            user=self.user, transaction_type='TRANSFER', amount=Decimal(5000), currency='₹', description='SIP',
            frequency='MONTHLY', start_date=start, last_processed_date=last, from_account=self.bank, to_account=self.funds,
            is_active=True)

    def run_due(self):
        process_user_recurring_transactions(User.objects.get(pk=self.user.pk), force=True)

    def test_both_post_their_own_transfer(self):
        older, newer = self.schedule(months_ago=1), self.schedule()
        self.run_due()
        today = Transfer.objects.filter(user=self.user, date=self.today)
        self.assertEqual(sorted(t.recurring_schedule_id for t in today), sorted([older.pk, newer.pk]))
        self.funds.refresh_from_db()
        self.assertEqual(self.funds.balance, Decimal(10000))

    def test_running_again_adds_nothing(self):
        schedule = self.schedule()
        self.run_due()
        RecurringTransaction.objects.filter(pk=schedule.pk).update(last_processed_date=None)
        self.run_due()
        self.assertEqual(Transfer.objects.filter(user=self.user).count(), 1)

    def test_a_posting_that_lost_its_schedule_is_not_repeated(self):
        schedule = self.schedule()
        self.run_due()
        Transfer.objects.filter(user=self.user).update(recurring_schedule=None)
        RecurringTransaction.objects.filter(pk=schedule.pk).update(last_processed_date=None)
        self.run_due()
        self.assertEqual(Transfer.objects.filter(user=self.user).count(), 1)

    def test_the_list_shows_where_a_transfer_leaves_from_and_goes_to(self):
        RecurringTransaction.objects.create(
            user=self.user, transaction_type='TRANSFER', amount=Decimal(3000), currency='₹', description='PPF',
            frequency='MONTHLY', start_date=self.today + timedelta(days=40), from_account=self.bank, to_account=self.funds,
            is_active=True)
        self.client.force_login(self.user)
        response = self.client.get(reverse('recurring-list'))
        self.assertContains(response, 'title="HDFC Bank"')
        self.assertContains(response, 'title="Mutual funds"')

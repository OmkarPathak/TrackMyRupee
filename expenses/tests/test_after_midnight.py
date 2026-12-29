"""From midnight to 5:30 in the morning in India it is still yesterday in UTC. "Today" must be the person's day, or what they
add in those hours is missing from their figures until the morning."""
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from expenses.models import Account, Expense, Transfer

JUST_AFTER_MIDNIGHT = datetime(2026, 7, 31, 19, 30, tzinfo=UTC)          # 1 August, 1:00 am in India
TODAY = date(2026, 8, 1)


class AfterMidnightTests(TestCase):
    def setUp(self):
        clock = mock.patch('django.utils.timezone.now', return_value=JUST_AFTER_MIDNIGHT)
        clock.start()
        self.addCleanup(clock.stop)
        self.user = User.objects.create_user('nightowl', password='x')
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=Decimal('300000'))
        self.client.force_login(self.user)

    def test_the_accounts_page_counts_what_was_added_since_midnight(self):
        before = self.client.get(reverse('account-list')).context['overall_total']
        Expense.objects.create(user=self.user, account=self.bank, amount=Decimal('1000'), base_amount=Decimal('1000'), currency='₹',
                               date=TODAY, category='Food', description='Late dinner')
        self.assertEqual(self.client.get(reverse('account-list')).context['overall_total'], before - 1000)

    def test_money_moved_since_midnight_is_in_the_account_it_went_to(self):
        cash = Account.objects.create(user=self.user, name='Pocket', account_type='CASH_WALLET', balance=Decimal('0'))
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=cash, amount=Decimal('500'),
                                converted_amount=Decimal('500'), date=TODAY)
        shown = {a.pk: a.display_balance for a in self.client.get(reverse('account-list')).context['accounts']}
        self.assertEqual((shown[self.bank.pk], shown[cash.pk]), (Decimal('299500'), Decimal('500')))

    def test_a_card_bill_due_yesterday_moves_to_next_month(self):
        card = Account.objects.create(user=self.user, name='Card', account_type='CREDIT_CARD', credit_card_billing_day=31)
        self.assertEqual(card.next_billing_date, date(2026, 8, 31))

    def test_no_code_takes_the_date_from_the_utc_clock(self):
        root = Path(__file__).resolve().parents[2]
        wrong = [f'{path.relative_to(root)}:{n}' for app in ('expenses', 'connector', 'finance_tracker') for path in (root / app).rglob('*.py') if not {'tests', 'migrations'} & set(path.relative_to(root).parts)
                 for n, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1)
                 if re.search(r'timezone\.now\(\)\.(date\(\)|replace\(day|year|month|day\b)|_(at|date)\.date\(\)', line)]
        self.assertEqual(wrong, [], 'use timezone.localdate() or timezone.localtime()')

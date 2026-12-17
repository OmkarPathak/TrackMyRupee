"""Money cannot be moved out of a cash or bank account that does not have it (cards and loans are exempt)."""
import json
from datetime import timedelta
from decimal import Decimal as D
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses import holdings_service as hs
from expenses.models import Account, Income, Notification, RecurringTransaction, Transfer, UserProfile
from expenses.views.mixins import process_user_recurring_transactions


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='rule', password='password')
        profile, _ = UserProfile.objects.get_or_create(user=self.user, defaults={'currency': '₹'})
        profile.tier = 'PRO'
        profile.save()
        self.user.refresh_from_db()
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        mk = lambda name, kind, bal='0': Account.objects.create(user=self.user, name=name, account_type=kind, balance=D(bal), currency='₹')
        self.bank = mk('Bank', 'SAVINGS_ACCOUNT', '10000')
        self.other = mk('Other', 'SAVINGS_ACCOUNT')
        self.card = mk('Card', 'CREDIT_CARD')

    def move(self, amount, day=None, frm=None, to=None, **kw):
        return Transfer.objects.create(user=self.user, from_account=frm or self.bank, to_account=to or self.other,
                                       amount=D(str(amount)), date=day or self.today, **kw)


class RuleTests(Base):
    def test_more_than_the_balance_is_refused_and_the_exact_balance_is_fine(self):
        with self.assertRaises(ValidationError) as ctx:
            self.move('10000.01')
        self.assertIn('Bank has only ₹10,000 available', str(ctx.exception))
        self.assertEqual(Transfer.objects.count(), 0)
        self.move('10000')
        with self.assertRaises(ValidationError):
            self.move('1')                                                       # nothing left now

    def test_a_card_and_other_non_cash_accounts_may_go_below_zero(self):
        self.move(5000, frm=self.card, to=self.bank)                            # a card paying out
        fd = Account.objects.create(user=self.user, name='FD', account_type='FD', balance=D('0'), currency='₹')
        self.move(100, frm=fd, to=self.bank)

    def test_a_back_dated_transfer_needs_the_money_on_that_day(self):
        Income.objects.create(user=self.user, account=self.other, amount=D('9000'), source='Pay', currency='₹',
                              date=self.today - timedelta(days=5))
        with self.assertRaises(ValidationError) as ctx:
            self.move(5000, day=self.today - timedelta(days=10), frm=self.other, to=self.bank)
        self.assertIn('only had ₹0 available on', str(ctx.exception))
        self.move(5000, day=self.today - timedelta(days=4), frm=self.other, to=self.bank)

    def test_editing_a_transfer_counts_its_old_amount_as_still_available(self):
        t = self.move(9000)
        t.amount = D('10000'); t.save()                                          # 1,000 more than before, and the account has it
        t.amount = D('10500')
        with self.assertRaises(ValidationError):
            t.save()
        t.refresh_from_db(); self.assertEqual(t.amount, D('10000'))

    def test_an_account_already_below_zero_stays_editable_when_no_more_money_leaves(self):
        t = self.move(10000)
        Account.objects.filter(pk=self.bank.pk)  # (balance can fall through other entries, e.g. an expense)
        from expenses.models import Expense
        Expense.objects.create(user=self.user, account=self.bank, amount=D('500'), category='Food', date=self.today, currency='₹')
        t.description = 'renamed'; t.save()                                      # same amount: fine
        t.amount = D('9000'); t.save()                                           # less: fine
        t.amount = D('9600')
        with self.assertRaises(ValidationError):
            t.save()                                                             # more than before: refused

    def test_the_transfer_form_shows_the_message_and_saves_nothing(self):
        r = self.client.post(reverse('transfer-create'), {
            'date': self.today.isoformat(), 'amount': '20000', 'from_account': self.bank.pk, 'to_account': self.other.pk,
            'description': 'too much', 'client_dedup_key': 'k1'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('Bank has only ₹10,000 available', r.content.decode())
        self.assertEqual(Transfer.objects.count(), 0)

    def test_investing_more_than_the_paying_account_has_is_refused(self):
        mf = Account.objects.create(user=self.user, name='MF', account_type='MUTUAL_FUND', balance=D('0'), currency='₹')
        h = hs.create_empty_holding(mf, name='Alpha', scheme_code='101')
        nav = (self.today, D('100'))
        with patch('expenses.nav_provider.nav_on_or_after', return_value=nav), patch('expenses.nav_provider.nav_before', return_value=nav), \
                patch('expenses.nav_provider.NAVFetchService.fetch_scheme', return_value=(None, True)):
            r = self.client.post(reverse('holding-invest'), {'holding': h.pk, 'amount': '50000', 'date': self.today.isoformat(),
                                                             'source': f'account:{self.bank.pk}'}, follow=True)
            self.assertIn('Bank has only ₹10,000 available', ' | '.join(str(m) for m in r.context['messages']))
            self.assertEqual(Transfer.objects.count(), 0)
            self.assertEqual(h.transactions.count(), 0)
            r = self.client.post(reverse('holding-invest'), {'holding': h.pk, 'amount': '4000', 'date': self.today.isoformat(),
                                                             'source': f'account:{self.bank.pk}'}, follow=True)
            self.assertEqual(Transfer.objects.count(), 1)


class RecurringTests(Base):
    def schedule(self):
        return RecurringTransaction.objects.create(
            user=self.user, transaction_type='TRANSFER', amount=D('15000'), currency='₹', description='Monthly move',
            frequency='MONTHLY', start_date=self.today, from_account=self.bank, to_account=self.other, is_active=True)

    def test_a_scheduled_transfer_that_cannot_be_afforded_waits_and_says_so_once(self):
        rt = self.schedule()
        process_user_recurring_transactions(self.user, force=True)
        process_user_recurring_transactions(self.user, force=True)
        self.assertEqual(Transfer.objects.count(), 0)
        notes = Notification.objects.filter(user=self.user, related_transaction=rt)
        self.assertEqual(notes.count(), 1)
        self.assertIn('Bank has only ₹10,000 available', notes.get().message)

    def test_it_posts_once_the_money_is_there(self):
        self.schedule()
        process_user_recurring_transactions(self.user, force=True)
        Income.objects.create(user=self.user, account=self.bank, amount=D('20000'), source='Pay', currency='₹', date=self.today)
        process_user_recurring_transactions(self.user, force=True)
        self.assertEqual(Transfer.objects.count(), 1)

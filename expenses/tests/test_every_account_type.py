"""Every account type: in another currency, filled by a monthly schedule, locked by the plan, and its pages in each language.
(Its whole life on the screen is in e2e/test_every_account_type.py.)"""
import re
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.account_types import ACCOUNT_TYPE_META, STRATEGY, strategy_for
from expenses.ledger_read_service import LedgerReadService
from expenses.models import Account, FXRate, Loan, LoanInterestRate, PhysicalAsset, RecurringTransaction, Transfer, UserProfile

HOLDS_MONEY = [kind for kind in ACCOUNT_TYPE_META if strategy_for(kind) not in (STRATEGY.LOAN_OUTSTANDING, STRATEGY.PHYSICAL_VALUATION)]


class EveryTypeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('everytype', password='x')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True, has_seen_tutorial=True, consent_granted=True)
        self.user = User.objects.get(pk=self.user.pk)               # (with the profile as it is now)
        self.today = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('500000'))
        self.client.force_login(self.user)

    def account(self, kind, **more):
        way = strategy_for(kind)
        if way == STRATEGY.DEPOSIT:
            more = {'deposit_principal': D('1000'), 'deposit_rate': D('0'), 'deposit_start_date': self.today - timedelta(days=90), **more}
            if kind == 'RD':
                more = {'rd_installment_amount': D('250'), 'rd_installment_day': self.today.day, **more}
        elif way == STRATEGY.LOAN_OUTSTANDING:
            loan = Loan.objects.create(user=self.user, name=f'Loan {kind}', initial_principal=D('1000'), duration_months=12, start_date=self.today,
                                       currency=more.get('currency', '₹'))
            LoanInterestRate.objects.create(loan=loan, interest_rate=D('9'), effective_date=self.today)
            more = {'linked_loan': loan, **more}
        elif way in (STRATEGY.PHYSICAL_VALUATION, STRATEGY.INSURANCE_SURRENDER):
            more = {'linked_physical_asset': PhysicalAsset.objects.create(
                user=self.user, name=f'Thing {kind}', asset_class='OTHER', acquisition_cost=D('1000'), acquisition_date=self.today,
                policy_type='SAVINGS', currency=more.get('currency', '₹')), **more}
        else:
            more = {'balance': D('1000'), **more}
        return Account.objects.create(**{'user': self.user, 'name': f'Mine {kind}', 'account_type': kind, 'balance': D('0'), **more})

    def worth(self, account):
        """In the user's currency, as net worth counts it."""
        cache.clear()
        return LedgerReadService.get_net_worth(self.user)[1][account.pk]

    def test_in_dollars(self):
        for a, b, rate in (('USD', 'INR', '80'), ('INR', 'USD', '0.0125')):
            FXRate.objects.create(from_currency=a, to_currency=b, as_of_date=self.today, rate=D(rate), source='test')
        for kind in HOLDS_MONEY:
            with self.subTest(kind):
                account = self.account(kind, currency='$')
                before = self.worth(account)
                if kind == 'RD':
                    self.assertGreater(before, D('0'))
                else:
                    self.assertEqual(before, D('0') if strategy_for(kind) == STRATEGY.INSURANCE_SURRENDER else D('80000'))
                paid = Transfer.objects.create(user=self.user, from_account=Account.objects.get(pk=self.bank.pk), to_account=account, amount=D('800'), date=self.today)
                added = D('0') if kind in ('FD', 'FIXED_DEPOSIT') else D('800')
                if kind != 'RD':                # (an RD's first transfer says which installments were paid before it: test_rd_*)
                    self.assertEqual(self.worth(account), before + added)
                Transfer.objects.get(pk=paid.pk).delete()
                self.assertEqual(self.worth(account), before)

    def test_a_monthly_schedule_fills_it(self):
        from expenses.views.mixins import process_user_recurring_transactions
        for kind in HOLDS_MONEY:
            if kind == 'RD' or kind in ('FD', 'FIXED_DEPOSIT'):
                continue
            with self.subTest(kind):
                account = self.account(kind)
                before = self.worth(account)
                RecurringTransaction.objects.create(user=self.user, transaction_type='TRANSFER', amount=D('50'), frequency='MONTHLY', description=f'SIP {kind}',
                                                    account=self.bank, from_account=self.bank, to_account=account, start_date=self.today, currency='₹')
                process_user_recurring_transactions(self.user)
                self.assertEqual(Transfer.objects.filter(to_account=account).count(), 1)
                self.assertEqual(self.worth(account), before + 50)
                process_user_recurring_transactions(self.user)
                self.assertEqual(Transfer.objects.filter(to_account=account).count(), 1)

    def test_its_pages_in_each_language(self):
        accounts = [self.account(kind) for kind in ACCOUNT_TYPE_META]
        for language in ('en', 'hi', 'mr'):
            UserProfile.objects.filter(user=self.user).update(language=language)
            self.client.cookies['django_language'] = language
            for account in accounts:
                for name in ('account-detail', 'account-edit'):
                    with self.subTest(language=language, kind=account.account_type, page=name):
                        page = self.client.get(reverse(name, args=[account.uuid]))
                        self.assertEqual(page.status_code, 200)
                        text = re.sub(r'<(script|style).*?</\1>|<[^>]*>', ' ', page.content.decode(), flags=re.S)
                        self.assertNotRegex(text, r'\b(None|NaN|undefined)\b')

    def test_locked_by_the_plan(self):
        accounts = [self.account(kind) for kind in ACCOUNT_TYPE_META]
        worth = self.worth(accounts[0])
        UserProfile.objects.filter(user=self.user).update(tier='FREE', is_lifetime=False)
        cache.clear()
        for account in accounts[1:]:                # (Free leaves the two oldest open: the bank and the first of these)
            for name in ('account-detail', 'account-edit'):
                with self.subTest(kind=account.account_type, page=name):
                    self.assertRedirects(self.client.get(reverse(name, args=[account.uuid])), reverse('pricing'), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse('account-detail', args=[accounts[0].uuid])).status_code, 200)
        self.assertEqual(self.worth(accounts[0]), worth)

    def test_an_investment_accounts_page_says_what_it_is_worth_today(self):
        """Not what was put in, and never less than nothing when more was taken out than put in (a sale at a profit)."""
        from expenses.models import Holding, Valuation
        for kind in (k for k in HOLDS_MONEY if strategy_for(k) == STRATEGY.HOLDINGS):
            with self.subTest(kind):
                account = self.account(kind)

                def page():
                    shown = self.client.get(reverse('account-detail', args=[account.uuid])).context['account'].display_balance
                    self.assertEqual(shown, self.worth(account))
                    return shown
                self.assertEqual(page(), D('1000'))
                holding = Holding.objects.create(account=account, instrument_name='Fund', instrument_type='MUTUAL_FUND', units=D('8'), avg_cost=D('100'), currency='₹')
                self.assertEqual(page(), D('1000'))
                Valuation.objects.create(holding=holding, value=D('1100'), as_of_date=self.today)
                self.assertEqual(page(), D('1300'))
                holding.delete()
                Transfer.objects.create(user=self.user, from_account=Account.objects.get(pk=account.pk), to_account=self.bank, amount=D('3000'), date=self.today)
                self.assertEqual(page(), D('0'))

    def test_money_stays_in_sight_when_a_deposit_without_its_interest_becomes_something_else(self):
        from expenses.forms import AccountForm
        account = self.account('PPF', show_accrued_balance=False, balance=D('1000'))
        for kind in ('DEMAT', 'SAVINGS_ACCOUNT'):
            with self.subTest(kind):
                form = AccountForm({'name': account.name, 'account_type': kind, 'currency': '₹', 'balance': '1000'}, instance=Account.objects.get(pk=account.pk), user=self.user)
                self.assertTrue(form.is_valid(), form.errors)
                form.save()
                self.assertEqual(self.worth(account), D('1000'))

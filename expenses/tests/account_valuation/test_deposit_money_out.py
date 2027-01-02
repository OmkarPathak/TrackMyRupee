"""What was paid out of a deposit is no longer in it, whatever kind it is and whether or not its interest is shown."""
from datetime import timedelta
from decimal import Decimal as D

from dateutil.relativedelta import relativedelta
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.account_valuation import get_deposit_interest, get_rd_plan, process_matured_deposit_incomes
from expenses.ledger_read_service import LedgerReadService
from expenses.models import Account, Income, Transfer, UserProfile


class MoneyOutTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('saver', password='x')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True, has_seen_tutorial=True, consent_granted=True)
        self.today = timezone.localdate()
        self.start = self.today - relativedelta(months=14)          # matured two months ago
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('500000'))
        self.client.force_login(self.user)

    def deposit(self, kind, **more):
        terms = {'rd_installment_amount': D('5000'), 'rd_installment_day': 5} if kind == 'RD' else {'deposit_principal': D('100000')}
        return Account.objects.create(**{
            'user': self.user, 'name': 'Mine', 'account_type': kind, 'balance': D('0'), 'deposit_rate': D('7'), 'deposit_compounding': 'QUARTERLY',
            'deposit_start_date': self.start, 'deposit_maturity_date': self.start + relativedelta(months=12), **terms, **more})

    def twelve_installments(self):
        """5,000 on the 5th of twelve months, each grown at 7% a quarter from its day to the maturity day. Worked out here for the day
        the test runs on: how long the first one grew depends on it."""
        first = self.start.replace(day=5)
        if first < self.start:
            first += relativedelta(months=1)
        matures = self.start + relativedelta(months=12)
        days = [min(365, (matures - (first + relativedelta(months=n))).days) for n in range(12)]       # (a whole year is one, 29 February or not)
        return sum(D('5000') * (1 + D('0.07') / 4) ** (D(4 * d) / 365) for d in days).quantize(D('0.01'))

    def move(self, source, to, amount, day=None):
        return Transfer.objects.create(user=self.user, from_account=Account.objects.get(pk=source.pk), to_account=Account.objects.get(pk=to.pk),
                                       amount=D(amount), date=day or self.today)

    def worth(self, account):
        """What net worth, the list and its own page say: the same."""
        cache.clear()
        net_worth, values = LedgerReadService.get_net_worth(self.user)
        value = values[account.pk]
        self.assertEqual(net_worth - Account.objects.get(pk=self.bank.pk).balance, value)
        listed = next(a for a in self.client.get(reverse('account-list')).context['accounts'] if a.pk == account.pk)
        page = self.client.get(reverse('account-detail', args=[account.uuid])).context['account']
        for shown in (listed, page):
            self.assertEqual(D(str(shown.accrued_value if shown.has_accrued_value else shown.display_balance)), value)
        return value

    def test_every_kind_empties_as_its_money_is_taken_out(self):
        for kind in ('FD', 'RD', 'PPF', 'EPF', 'VPF', 'NPS', 'SSY', 'POST_OFFICE', 'APY'):
            for interest in (True, False):
                with self.subTest(kind=kind, interest=interest):
                    account = self.deposit(kind, show_accrued_balance=interest)
                    full = self.worth(account)
                    if (kind, interest) == ('RD', True):
                        self.assertAlmostEqual(full, self.twelve_installments(), delta=D('0.01'))
                    else:
                        self.assertEqual(full, D('60000') if kind == 'RD' else D('107185.90') if interest else D('100000'))
                    out = self.move(account, self.bank, '20000')
                    self.assertEqual(self.worth(account), full - 20000)
                    rest = self.move(account, self.bank, '39000')
                    self.assertEqual(self.worth(account), full - 59000)
                    Account.objects.filter(pk=account.pk).update(deposit_closed_date=self.today)
                    self.assertEqual(self.worth(account), D('0'))           # closed: the rest was held back by the bank
                    rest.delete()
                    out.delete()
                    self.assertEqual(self.worth(account), full)             # closed, and nothing was paid out of it yet
                    account.delete()

    def test_an_rd_with_money_from_before_loses_only_what_was_taken(self):
        account = self.deposit('RD', balance=D('65000'))
        full = self.worth(account)
        self.move(account, self.bank, '3000')
        self.assertEqual(self.worth(account), full - 3000)
        account.refresh_from_db()
        self.assertEqual(get_rd_plan(account)['paid_total'], get_rd_plan(Account.objects.get(pk=account.pk), ledger_balance=D('65000') - 3000)['paid_total'])

    def test_a_scheme_without_its_interest_still_has_what_was_paid_in_later(self):
        account = self.deposit('PPF', show_accrued_balance=False, deposit_maturity_date=None)
        self.move(self.bank, account, '10000', self.today - timedelta(days=90))
        self.assertEqual(self.worth(account), D('110000'))

    def test_an_nps_without_a_rate_has_what_was_paid_in_whether_or_not_interest_is_shown(self):
        account = self.deposit('NPS', show_accrued_balance=False, deposit_rate=None, deposit_start_date=None, deposit_maturity_date=None,
                               deposit_principal=D('5000'), balance=D('5000'))
        self.move(self.bank, account, '9000')
        self.assertEqual(self.worth(account), D('14000'))

    def test_a_past_day_still_has_what_was_taken_out_later(self):
        account = self.deposit('RD')
        full = self.worth(account)
        self.move(account, self.bank, '20000', self.today - timedelta(days=3))
        then = LedgerReadService.get_net_worth(self.user, as_of=self.today - timedelta(days=5))[1][account.pk]
        self.assertEqual(then, full)

    def test_only_interest_is_recorded_as_interest(self):
        """What was paid into the scheme over the years is not income, and taking money out does not hide the interest."""
        matured = self.start + relativedelta(months=12)
        account = self.deposit('PPF', record_maturity_income=True)
        interest = get_deposit_interest(account, matured)
        self.assertEqual(interest, D('7185.90'))
        self.move(self.bank, account, '50000', matured - timedelta(days=1))
        self.move(account, self.bank, '30000', matured)
        self.assertLess(get_deposit_interest(account, matured) - interest, D('20'))
        process_matured_deposit_incomes(self.user)
        self.assertLess(Income.objects.get(account=account).amount - interest, D('20'))

    def test_the_gain_on_the_investments_page_is_of_what_is_still_in_it(self):
        from expenses.investments_overview import build_investments_overview
        self.move(self.deposit('FD'), self.bank, '30000')
        cache.clear()
        row = next(r for r in build_investments_overview(self.user)['deposits'] if r['name'] == 'Mine')
        self.assertEqual((row['value'], row['invested'], row['gain']), (D('77185.90'), D('70000'), D('7185.90')))

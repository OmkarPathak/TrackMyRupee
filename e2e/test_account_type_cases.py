"""What several account types have in common and a plain life (test_every_account_type.py) does not reach: a deposit paid out and
closed on the screen, interest left out, a type changed for another, and long names and large amounts in Hindi and the dark theme."""
from datetime import timedelta
from decimal import Decimal as D

from dateutil.relativedelta import relativedelta
from django.test import tag
from django.urls import reverse

from e2e.base import make_account
from e2e.loan_helpers import make_loan
from e2e.test_every_account_type import AccountSteps
from e2e.type_helpers import balance_on, monthly_dates, net_worth, open_account, rd_value, save_account_form
from expenses.account_types import ACCOUNT_TYPE_META, STRATEGY, strategy_for


@tag('types')
class AccountCaseTests(AccountSteps):
    def deposit(self, kind, **more):
        start = self.today - relativedelta(months=14)
        terms = {'rd_installment_amount': D('5000'), 'rd_installment_day': 5} if kind == 'RD' else {'deposit_principal': D('100000')}
        return make_account(self.user, kind, kind, 0, deposit_rate=D('7'), deposit_compounding='QUARTERLY', deposit_start_date=start,
                            deposit_maturity_date=start + relativedelta(months=12), **terms, **more)

    def test_a_matured_deposit_is_paid_out_and_closed_and_counts_once(self):
        page = self.new_page(self.user, phone=True)
        # how long each RD installment grows depends on the day of the month the deposit was opened, so its worth is worked out, not typed in
        start, end = self.today - relativedelta(months=14), self.today - relativedelta(months=14) + relativedelta(months=12)
        installments = [(day, D('5000')) for day in monthly_dates(start, 5, 14) if start <= day < end]
        for kind, worth in (('RD', rd_value(installments, 7, end, 'QUARTERLY')), ('FD', D('107185.90')), ('PPF', D('107185.90'))):
            paid = str(worth // 1000 * 1000)
            with self.subTest(kind):
                account = self.deposit(kind)
                self.says(page, account, worth, 'matured')
                self.move(page, account, self.bank, paid)
                self.says(page, account, worth - D(paid), 'paid out')
                open_account(self, page, account)
                if kind == 'PPF':                                       # (a scheme has no "When it matures": its form has the date)
                    self.open(page, reverse('account-edit', args=[account.uuid]) + '#id_deposit_closed_date')
                else:
                    page.click('#close-deposit-link')                   # ("When it matures", step 3)
                page.wait_for_selector('#id_deposit_closed_date', state='visible')          # (the form opens on its second step)
                page.fill('#id_deposit_closed_date', self.today.isoformat())
                with page.expect_navigation():
                    save_account_form(page)
                self.says(page, account, D('0'), 'closed')
                account.delete()
                self.bank.balance = D('500000')
                self.bank.save()

    def test_the_interest_can_be_left_out(self):
        page = self.new_page(self.user)
        for kind, without in (('RD', '60000'), ('FD', '100000'), ('NPS', '100000')):
            with self.subTest(kind):
                account = self.deposit(kind)
                self.open(page, reverse('account-edit', args=[account.uuid]))
                if not page.locator('#id_show_accrued_balance').is_visible():
                    page.click('#nextBtn')
                page.click('#id_show_accrued_balance')
                with page.expect_navigation():
                    save_account_form(page)
                self.says(page, account, D(without), 'without interest')
                self.move(page, account, self.bank, '25000')
                self.says(page, account, D(without) - 25000, 'and 25,000 out')
                account.delete()

    def test_one_type_is_changed_for_another(self):
        """The money stays what it was, below zero or above."""
        page = self.new_page(self.user)
        for was, now, balance in (('SAVINGS_ACCOUNT', 'DEMAT', '7000.25'), ('DEMAT', 'CASH_WALLET', '7000.25'), ('CREDIT_CARD', 'OVERDRAFT', '-900'),
                                  ('OVERDRAFT', 'CURRENT_ACCOUNT', '-900'), ('BANK', 'SALARY_ACCOUNT', '12'), ('INVESTMENT', 'MUTUAL_FUND', '300')):
            with self.subTest(f'{was} to {now}'):
                account = make_account(self.user, f'{was} {now}', was, D(balance))
                self.open(page, reverse('account-edit', args=[account.uuid]))
                self.set_select(page, '#id_account_type', now)
                with page.expect_navigation():
                    save_account_form(page)
                account.refresh_from_db()
                self.assertEqual((account.account_type, account.balance), (now, D(balance)))
                self.says(page, account, D(balance), 'changed')
                account.delete()

    def test_long_names_and_large_amounts_fit_a_phone_in_hindi_and_the_dark_theme(self):
        from expenses.models import PhysicalAsset, UserProfile
        UserProfile.objects.filter(user=self.user).update(language='hi')
        page = self.new_page(self.user, phone=True)
        page.context.add_init_script("try { localStorage.setItem('theme', 'dark'); } catch (e) {}")
        page.context.add_cookies([{'name': 'django_language', 'value': 'hi', 'url': self.live_server_url}])
        long_name = 'Jawaharlal Nehru Urban Cooperative Bank Employees Joint Account No 2'
        for number, kind in enumerate(ACCOUNT_TYPE_META):
            way, more = strategy_for(kind), {}
            if way == STRATEGY.DEPOSIT:
                more = {'deposit_principal': D('987654321.55'), 'deposit_rate': D('7.1'), 'deposit_start_date': self.today - timedelta(days=70),
                        'deposit_maturity_date': self.today + timedelta(days=5), 'rd_installment_amount': D('98765432.55'), 'rd_installment_day': 5}
            elif way == STRATEGY.LOAN_OUTSTANDING:
                more = {'linked_loan': make_loan(self.user, name=f'{long_name} {number}', principal=987654321)}
            elif way in (STRATEGY.PHYSICAL_VALUATION, STRATEGY.INSURANCE_SURRENDER):
                more = {'linked_physical_asset': PhysicalAsset.objects.create(user=self.user, name=f'{long_name} {number}', asset_class='OTHER',
                                                                              acquisition_cost=D('987654321.55'), acquisition_date=self.today)}
            account = make_account(self.user, f'{long_name} {number}', kind, D('-987654321.55') if way == STRATEGY.REVOLVING_CREDIT else D('987654321.55'), **more)
            with self.subTest(kind):
                open_account(self, page, account)
                self.fits(page)
                self.assertEqual(page.get_attribute('html', 'lang'), 'hi')
                self.open(page, reverse('account-edit', args=[account.uuid]))
                self.fits(page)
        for path in ('account-list', 'home', 'holding-list'):
            self.open(page, reverse(path))
            self.fits(page)

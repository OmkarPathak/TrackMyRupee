"""Somebody who reads the app in Hindi or Marathi, or counts in another currency, adds and moves money as everybody else does."""
from decimal import Decimal as D

from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Expense, Income, Transfer, UserProfile

SHEET = '#tmr-money-sheet section:not([hidden]) '


class OtherTongueTests(E2ETestCase):
    def person(self, name, language, currency):
        user = make_user(name)
        UserProfile.objects.filter(user=user).update(language=language, currency=currency)
        self.bank, self.wallet = make_account(user, 'Bank', balance=90000), make_account(user, 'Wallet', 'CASH_WALLET', 100)
        type(self.bank).objects.filter(user=user).update(currency=currency)
        page = self.new_page(user, phone=True)
        page.context.add_cookies([{'name': 'django_language', 'value': language, 'url': self.live_server_url}])
        return user, page

    def money(self, account):
        account.refresh_from_db()
        return account.balance

    def sheet(self, page, kind, line):
        self.open(page, reverse('income-list'))
        page.click('[data-bs-target="#addActionsSheet"]')
        page.click(f'#addActionsSheet.show [data-money-sheet="{kind}"]')
        page.wait_for_selector('#tmr-money-sheet.show:not(.showing)')
        page.fill(SHEET + '[data-line]', line)
        page.click(SHEET + '[data-go]')
        page.wait_for_selector(SHEET + '[data-step="check"]', state='visible')

    def test_a_day_in_each(self):
        for language, currency, typed, amount in (('hi', '₹', '1,25,000 lunch', D('125000')), ('hi', '₹', '२५० lunch', D('250')),
                                                  ('mr', '$', '12.50 lunch', D('12.50')), ('en', '€', '€1,250 lunch', D('1250')), ('en', '¥', '900 lunch', D('900'))):
            with self.subTest(language=language, currency=currency, typed=typed):
                user, page = self.person(f'{language}{amount}', language, currency)
                if amount > 90000:
                    type(self.bank).objects.filter(pk=self.bank.pk).update(balance=D(900000))
                before = self.money(self.bank)
                self.open(page, reverse('expense-create'))
                page.fill('#tmr-quick-input', typed)
                page.click('#tmr-go')
                page.wait_for_selector('#tmr-add', state='visible')
                page.click('#tmr-add')
                page.wait_for_url('**' + reverse('expense-list'))
                spent = Expense.objects.get(user=user)
                self.assertEqual((spent.amount, spent.currency, before - self.money(self.bank)), (amount, currency, amount))

                self.sheet(page, 'income', '500 salary')
                with page.expect_navigation():                       # (the page opens again with what was saved)
                    page.click(SHEET + '[data-add]:visible')
                self.wait_until(lambda: Income.objects.filter(user=user).exists(), 'the income was not saved')
                self.assertEqual(before - self.money(self.bank), amount - 500)

                self.sheet(page, 'move', '40 bank to wallet')
                with page.expect_navigation():                       # (the page opens again with what was saved)
                    page.click(SHEET + '[data-add]:visible')
                self.wait_until(lambda: Transfer.objects.filter(user=user).exists(), 'the transfer was not saved')
                self.assertEqual((self.money(self.wallet), before - self.money(self.bank)), (D(140), amount - 460))

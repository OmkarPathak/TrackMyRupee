"""Every account type through its whole life, as a person does it: added, opened, saved again untouched, renamed, money moved in and
out, deleted and brought back. After each step the account's own page and net worth say the same, and the right, amount.

One test for each type on a phone and one on a wide screen. What is particular to a type is
in test_type_*.py."""
from datetime import timedelta
from decimal import Decimal as D

from django.test import tag
from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from e2e.loan_helpers import make_loan
from e2e.type_helpers import balance_on, deposit_value, net_worth, open_account, save_account_form
from expenses.account_types import ACCOUNT_TYPE_META, ACCOUNT_TYPES, STRATEGY, strategy_for
from expenses.models import Transfer

LEGACY = [code for group, kinds in ACCOUNT_TYPES if group == 'Legacy' for code, _label in kinds if code != 'CREDIT_CARD']
TOPPED_UP = ('PPF', 'EPF', 'VPF', 'NPS', 'SSY', 'POST_OFFICE', 'APY')
BANK = D('500000')


class AccountSteps(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('everytype')
        self.bank = make_account(self.user, 'Bank', 'SAVINGS_ACCOUNT', BANK)
        self.today = timezone.localdate()

    # ── one step each ──────────────────────────────────────────────────────

    def terms(self, kind):
        """(what is typed on the form, what the account is then worth, what net worth changes by when it is deleted)"""
        way, ago = strategy_for(kind), self.today - timedelta(days=200)
        if kind == 'RD':
            return {'rd_installment_amount': '1000', 'rd_installment_day': '5', 'deposit_rate': '7', 'deposit_start_date': self.today.isoformat()}, None
        if way == STRATEGY.DEPOSIT:
            return ({'deposit_principal': '100000', 'deposit_rate': '7', 'deposit_start_date': ago.isoformat()},
                    deposit_value(100000, 7, ago, self.today, 'QUARTERLY'))
        if way == STRATEGY.REVOLVING_CREDIT:
            return {'balance': '5000', 'credit_limit': '50000', 'credit_card_billing_day': '5'}, D('-5000')
        if way == STRATEGY.PHYSICAL_VALUATION:
            return {'acquisition_cost': '300000', 'acquisition_date': ago.isoformat()}, D('300000')
        if way == STRATEGY.INSURANCE_SURRENDER:
            return {'asset_name': 'My policy', 'sum_assured': '500000'}, D('0')
        if way == STRATEGY.LOAN_OUTSTANDING:
            return {'linked_loan': self.loan()}, D('-200000')
        if kind == 'MUTUAL_FUND':
            return {'uninvested': '20000.50'}, D('20000.50')           # (asked for instead of a balance)
        return {'balance': '20000.50'}, D('20000.50')

    def loan(self):
        loan = make_loan(self.user, name='My loan', principal=200000)
        return str(loan.pk)

    def add(self, page, kind, typed):
        from expenses.models import Account
        self.open(page, reverse('account-create') + f'?type={kind}')
        page.fill('#id_name', 'Mine')
        for step in ('first', 'next'):
            for field, value in typed.items():
                box = page.locator(f'[name="{field}"]').first
                if field == 'linked_loan':
                    self.set_select(page, '#id_linked_loan', value)
                elif box.is_visible():
                    box.fill(value)
            self.fits(page)
            if step == 'first' and page.locator('#nextBtn').is_visible():
                page.click('#nextBtn')
                page.wait_for_timeout(250)
        save_account_form(page)
        self.wait_until(lambda: Account.objects.filter(user=self.user, name='Mine').exists(), f'{kind} was not saved: {page.url}', seconds=15)
        return Account.objects.get(user=self.user, name='Mine')

    def fits(self, page):
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth - innerWidth'), 1, 'the page is wider than the screen')

    def saved_again(self, page, account, name=None):
        self.open(page, reverse('account-edit', args=[account.uuid]))
        if name:
            page.fill('#id_name', name)
        with page.expect_navigation():
            save_account_form(page)
        self.assertNotIn('/edit/', page.url)

    def move(self, page, source, to, amount):
        from expenses.models import Transfer
        before = Transfer.objects.count()
        self.open(page, reverse('transfer-create'))
        self.set_select(page, '#id_from_account', str(source.pk))
        self.set_select(page, '#id_to_account', str(to.pk))
        page.fill('#id_amount', amount)
        page.locator('form button[type="submit"]:visible').last.click()
        self.wait_until(lambda: Transfer.objects.count() == before + 1, f'{amount} was not moved', seconds=15)
        return Transfer.objects.latest('pk')

    def says(self, page, account, value, step):
        """The account's page, and net worth, which has the money that is in the bank too."""
        self.bank.refresh_from_db()
        open_account(self, page, account)
        self.fits(page)
        self.assertEqual(balance_on(page), value, f'{step}: the page')
        self.assertEqual(net_worth(self, page), self.bank.balance + value, f'{step}: net worth')

    def everything(self, account):
        from expenses.models import Account
        account = Account.objects.get(pk=account.pk)
        rows = [account] + ([account.linked_physical_asset] if account.linked_physical_asset else [])
        return {(type(row).__name__, f.attname): getattr(row, f.attname) for row in rows for f in row._meta.concrete_fields if f.name != 'updated_at'}


@tag('types')
class EveryTypeTests(AccountSteps):
    # ── the whole life ─────────────────────────────────────────────────────

    def life(self, kind, phone):
        from expenses.models import Account
        page = self.new_page(self.user, phone=phone)
        typed, worth = self.terms(kind)
        if kind in LEGACY:
            extra = {'deposit_principal': D('100000'), 'deposit_rate': D('7'), 'deposit_compounding': 'QUARTERLY',
                     'deposit_start_date': self.today - timedelta(days=200)} if kind == 'FIXED_DEPOSIT' else {}
            account = make_account(self.user, 'Mine', kind, typed.get('balance', 0), **extra)
        else:
            account = self.add(page, kind, typed)
        self.assertEqual(account.account_type, kind)
        if worth is None:                                       # an RD that starts today: the installment of today, if it is the day
            worth = D('1000') if self.today.day == 5 else D('0')
        self.says(page, account, worth, 'added')

        was = self.everything(account)
        self.saved_again(page, account)
        self.assertEqual(self.everything(account), was, 'saving it again changed it')
        self.saved_again(page, account, 'Renamed')
        self.assertEqual(self.everything(account), {**was, ('Account', 'name'): 'Renamed'}, 'a new name changed more')
        self.says(page, account, worth, 'renamed')

        way = strategy_for(kind)
        if way not in (STRATEGY.LOAN_OUTSTANDING, STRATEGY.PHYSICAL_VALUATION) and kind != 'HEALTH_INSURANCE':
            paid = self.move(page, self.bank, account, '1500.50')
            full = worth + (D('0') if kind in ('FD', 'FIXED_DEPOSIT') else D('1500.50'))        # (an FD takes no more: that is its principal arriving)
            self.says(page, account, full, 'money in')
            if way != STRATEGY.INSURANCE_SURRENDER:
                out = self.move(page, account, self.bank, '400.25')
                self.says(page, account, full - D('400.25'), 'money out')
                out.delete()
            paid.delete()
            self.says(page, account, worth, 'both taken back')

        self.bank.refresh_from_db()
        open_account(self, page, account)
        owing = way == STRATEGY.REVOLVING_CREDIT and Account.objects.get(pk=account.pk).balance < 0
        if owing:                                       # (a card is paid off before it can be closed)
            owed = -Account.objects.get(pk=account.pk).balance
            Transfer.objects.create(user=self.user, from_account=self.bank, to_account=account, amount=owed, date=timezone.localdate())
            self.bank.refresh_from_db()
            worth = D('0')
            self.open(page, reverse('account-detail', args=[account.uuid]))
        page.click('[aria-label="Account actions"]')
        page.click('.dropdown-menu.show a:has-text("Close account")')
        page.wait_for_selector('#accountSheet.show')
        if page.locator('label[for="money_gone"]').count():
            page.click('label[for="money_gone"]')
        with page.expect_navigation():
            page.click('#accountSheet button[type="submit"]')
        self.wait_until(lambda: not Account.objects.get(pk=account.pk).is_active, 'it was not closed')
        owed = D('-200000') if way == STRATEGY.LOAN_OUTSTANDING else D('0')         # (the loan itself is still there)
        self.assertEqual(net_worth(self, page), self.bank.balance + owed, 'closed: net worth')
        self.open(page, reverse('account-detail', args=[account.uuid]))
        page.click('[data-closed-note] button')
        page.wait_for_selector('#accountReopen.show')
        with page.expect_navigation():
            page.click('#accountReopen button[type="submit"]')
        self.wait_until(lambda: Account.objects.get(pk=account.pk).is_active, 'it was not brought back')
        self.says(page, account, worth, 'brought back')


def _add(kind, phone):
    def test(self):
        self.life(kind, phone)
    test.__name__ = f'test_{kind.lower()}_on_a_{"phone" if phone else "wide_screen"}'
    setattr(EveryTypeTests, test.__name__, test)


for _kind in ACCOUNT_TYPE_META:
    _add(_kind, True)
    _add(_kind, False)

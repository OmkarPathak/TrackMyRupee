"""Make recurring, driven as a person would: open a row's menu on each list, choose it, see the form filled in from that row with
the first repeat a month later, save it, and find the schedule in the Recurring list (and the original not doubled)."""
from datetime import timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user

D = Decimal


class Base(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.models import Expense, Income, Transfer
        self.user = make_user('repeater')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 100000)
        self.wallet = make_account(self.user, 'Wallet', 'CASH_WALLET', 3000)
        self.today = timezone.localdate()
        self.when = self.today                       # (inside the month every list opens on)
        self.expense = Expense.objects.create(user=self.user, account=self.bank, amount=D('666'), description='Broadband', category='Bills',
                                              date=self.when, currency='₹')
        self.income = Income.objects.create(user=self.user, account=self.bank, amount=D('50000'), source='Salary', source_type='Salary',
                                            date=self.when, currency='₹')
        self.transfer = Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.wallet, amount=D('2000'),
                                                date=self.when, description='Pocket money')

    def choose_from_menu(self, page, url):
        """Open the list, open the first row's menu and choose Make recurring."""
        self.open(page, url)
        page.locator('button[data-bs-toggle=dropdown]:visible').first.click()
        page.wait_for_selector('a[data-make-recurring]:visible')
        page.click('a[data-make-recurring]:visible')
        page.wait_for_selector('#subscriptionForm', state='attached')

    def amount(self, page):
        """The amount field's value without the grouping commas."""
        return page.input_value('input[name="amount"]').replace(',', '')

    def advance(self, page):
        for _ in range(2):
            page.click('button:has-text("Next") >> visible=true')

    def save(self, page):
        self.advance(page)
        page.click('button[type="submit"]:visible')
        page.wait_for_url(lambda url: '/recurring/create' not in url)

    def schedule(self):
        from expenses.models import RecurringTransaction
        return RecurringTransaction.objects.get(user=self.user)


class ExpenseTests(Base):
    def test_an_expense_becomes_a_monthly_schedule_from_the_next_month(self):
        from expenses.models import Expense
        page = self.new_page(self.user)
        self.choose_from_menu(page, reverse('expense-list'))
        self.assertEqual(self.amount(page), '666.00')
        self.assertEqual(page.input_value('textarea[name="description"]'), 'Broadband')
        self.assertIn('Based on your expense', page.inner_text('#prefill-note'))
        self.save(page)
        schedule = self.schedule()
        self.assertEqual((schedule.transaction_type, schedule.amount, schedule.frequency, schedule.category),
                         ('EXPENSE', D('666.00'), 'MONTHLY', 'Bills'))
        self.assertEqual(schedule.start_date, self.when + relativedelta(months=1))
        self.assertEqual(Expense.objects.filter(user=self.user, description='Broadband').count(), 1)
        self.open(page, reverse('recurring-list'))
        self.assertIn('Broadband', page.inner_text('body'))

    def test_the_first_repeat_can_be_changed_before_saving(self):
        page = self.new_page(self.user)
        self.choose_from_menu(page, reverse('expense-list'))
        later = self.today + timedelta(days=45)
        page.evaluate("d => { const i = document.querySelector('input[name=start_date]'); i.value = d; i.dispatchEvent(new Event('change', {bubbles: true})); }",
                      later.isoformat())
        self.save(page)
        page.wait_for_url(lambda url: '/recurring/create' not in url)
        self.assertEqual(self.schedule().start_date, later)


class IncomeAndTransferTests(Base):
    def test_an_income_becomes_a_monthly_schedule(self):
        page = self.new_page(self.user)
        self.choose_from_menu(page, reverse('income-list'))
        self.assertEqual(self.amount(page), '50000.00')
        self.assertIn('Based on your income', page.inner_text('#prefill-note'))
        self.save(page)
        schedule = self.schedule()
        self.assertEqual((schedule.transaction_type, schedule.amount, schedule.source, schedule.frequency),
                         ('INCOME', D('50000.00'), 'Salary', 'MONTHLY'))
        self.assertEqual(schedule.start_date, self.when + relativedelta(months=1))

    def test_a_transfer_becomes_a_monthly_schedule_between_the_same_accounts(self):
        page = self.new_page(self.user)
        self.choose_from_menu(page, reverse('transfer-list'))
        self.assertIn('Based on your transfer', page.inner_text('#prefill-note'))
        self.save(page)
        schedule = self.schedule()
        self.assertEqual((schedule.transaction_type, schedule.amount, schedule.from_account_id, schedule.to_account_id),
                         ('TRANSFER', D('2000.00'), self.bank.pk, self.wallet.pk))
        self.assertEqual(schedule.start_date, self.when + relativedelta(months=1))


class AllTransactionsAndPhoneTests(Base):
    def test_all_transactions_offers_it_too(self):
        page = self.new_page(self.user)
        self.open(page, reverse('all-transactions'))
        links = page.locator('a[data-make-recurring]')
        self.assertGreaterEqual(links.count(), 3)
        hrefs = {links.nth(i).get_attribute('href').split('=')[0] for i in range(links.count())}
        self.assertEqual(hrefs, {'/recurring/create/?from_expense', '/recurring/create/?from_income', '/recurring/create/?from_transfer'})
        page.locator('a[data-make-recurring][href*="from_expense"]').first.evaluate('e => e.click()')
        page.wait_for_selector('#prefill-note')
        self.assertEqual(self.amount(page), '666.00')

    def test_a_phone_gets_it_in_the_rows_sheet(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('transfer-list'))
        page.locator('.tx-row__hit').first.tap(position={'x': 30, 'y': 30})
        page.wait_for_selector('#txSheet.show a[data-make-recurring]')
        page.click('#txSheet a[data-make-recurring]')
        page.wait_for_selector('#prefill-note')
        self.assertEqual(self.amount(page), '2000.00')
        self.assertEqual(page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), True)


class SafetyTests(Base):
    def test_a_link_to_someone_elses_transaction_opens_an_empty_form(self):
        from django.contrib.auth.models import User
        from expenses.models import Expense
        other = User.objects.create_user('other-person', 'other@example.com', 'pass12345!')
        theirs = Expense.objects.create(user=other, amount=D('9'), description='Secret thing', category='Food', date=self.today, currency='₹')
        page = self.new_page(self.user)
        self.open(page, reverse('recurring-create') + f'?from_expense={theirs.uuid}')
        self.assertEqual(page.locator('#prefill-note').count(), 0)
        self.assertNotIn('Secret thing', page.inner_text('body'))

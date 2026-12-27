"""All Transactions on a phone: the row's sheet with its actions, "Add again", and the header's figure."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from expenses.models import CapitalEvent, Holding, HoldingTransaction, Account, Expense, Income, Loan, LoanRepayment, Transfer, UserProfile

D = Decimal


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('tx-phone', password='pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', has_seen_tutorial=True, consent_granted=True, currency='₹')
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.earlier = self.today - timedelta(days=40)
        self.bank = self.account('HDFC Savings')
        self.cash = self.account('Cash')

    def account(self, name, user=None):
        return Account.objects.create(user=user or self.user, name=name, account_type='SAVINGS_ACCOUNT', balance=D('10000'), currency='₹')

    def expense(self, **kwargs):
        values = dict(user=self.user, category='Food', amount=D('649'), base_amount=D('649'), currency='₹', date=self.today,
                      account=self.bank, description='Dinner out', payment_method='UPI')
        return Expense.objects.create(**{**values, **kwargs})

    def phone(self, page='all-transactions', **query):
        html = self.client.get(reverse(page), query).content.decode()
        return html[html.index(f'id="{"transactions" if page == "all-transactions" else page}-shell"'):]


class SheetTests(Base):
    def test_an_expenses_sheet_has_every_action_of_its_menu_and_add_again(self):
        e = self.expense()
        html = self.phone()
        sheet = html[html.index('<template>'):html.index('</template>')]
        for part in (reverse('expense-edit', args=[e.uuid.hex]), reverse('expense-delete', args=[e.uuid.hex]),
                     reverse('expense-convert', args=[e.uuid.hex]), f'from_expense={e.uuid.hex}',
                     f"{reverse('expense-create')}?again={e.uuid.hex}", 'Paid from', '<dd>UPI</dd>'):
            self.assertIn(part, sheet)

    def test_a_row_is_one_button_with_no_menu(self):
        self.expense()
        html = self.phone()
        grid = html[html.index('id="mobileGridView"'):html.index('<template>')]
        self.assertEqual(grid.count('data-tx-open'), 1)
        self.assertIn(f'href="{reverse("account-detail", args=[self.bank.uuid])}"', grid)      # the account is its own link
        self.assertNotIn('dropdown', grid)
        self.assertIn('>Today<', grid)

    def test_the_figure_says_what_was_spent_and_received(self):
        self.expense()
        Income.objects.create(user=self.user, amount=D('5000'), base_amount=D('5000'), currency='₹', date=self.today,
                              account=self.bank, source_type='Salary', source='Salary')
        html = self.phone()
        figure = html[html.index('tx-figure mb-2'):html.index('id="tx-figures"')]
        for part in ('Spent', '₹649', '₹5,000', '2 entries'):
            self.assertIn(part, figure)

    def test_the_filter_button_counts_what_is_on(self):
        self.expense()
        self.assertNotIn('rounded-pill bg-primary', self.phone())
        self.assertIn('rounded-pill bg-primary">2<', self.phone(type='EXPENSE', sort='amount_desc'))


class FigureByTypeTests(Base):
    def figure(self, **query):
        html = self.phone(**query)
        return html[html.index('tx-figure mb-2'):html.index('id="tx-figures"')]

    def test_a_type_filter_leaves_the_other_kinds_out_of_the_figure(self):
        self.expense()
        Income.objects.create(user=self.user, amount=D('5000'), base_amount=D('5000'), currency='₹', date=self.today,
                              account=self.bank, source_type='Salary', source='Salary')
        income = self.figure(type='INCOME')
        self.assertIn('Received', income)
        self.assertNotIn('₹649', income)
        expense = self.figure(type='EXPENSE')
        self.assertIn('₹649', expense)
        self.assertNotIn('₹5,000', expense)

    def test_a_type_with_no_total_of_its_own_shows_no_figure(self):
        self.expense()
        figure = self.figure(type='LOAN_RECEIVED')
        self.assertNotIn('tx-figure__amount', figure)
        self.assertNotIn('Spent', figure)


class DayTotalTests(Base):
    def test_a_day_counts_what_the_large_figure_counts(self):
        self.expense()
        CapitalEvent.objects.create(user=self.user, date=self.today, amount=D('45000'), base_amount=D('45000'), currency='₹',
                                    subtype='other', account=self.bank, note='New laptop')
        html = ' '.join(self.phone().split())
        self.assertIn('₹649 spent', html)
        self.assertNotIn('45,649', html)


class OtherListsTests(Base):
    """Expenses, Income and Transfers use the same phone rows, figure and sheet as All Transactions."""

    def test_expenses(self):
        expense = self.expense()
        html = self.phone('expense-list')
        self.assertIn('data-tx-search', html)
        self.assertIn('data-tx-filter', html)
        self.assertIn('tx-figure__amount', html)
        self.assertIn(f'value="{expense.pk}"', html[html.index('id="mobileGridView"'):])     # still choosable for bulk edit
        for action in ('?refund_for_expense=', f'again={expense.uuid}', reverse('expense-edit', args=[expense.uuid])):
            self.assertIn(action, html)

    def test_income(self):
        income = Income.objects.create(user=self.user, amount=D('5000'), base_amount=D('5000'), currency='₹', date=self.today,
                                       account=self.bank, source_type='Salary', source='Acme')
        html = self.phone('income-list')
        self.assertIn('Received', html)
        self.assertIn('data-bs-target="#editIncomeModal"', html[html.index('<template>'):])
        self.assertIn(f'again={income.uuid}', html)

    def test_transfers(self):
        transfer = Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.cash, amount=D('2000'),
                                           converted_amount=D('2000'), date=self.today)
        html = self.phone('transfer-list')
        self.assertIn('Moved', html)
        self.assertIn(f'again={transfer.uuid}', html)
        self.assertIn(reverse('transfer-delete', args=[transfer.uuid]), html)


class FundSheetTests(Base):
    """A transfer that bought funds lists them in its own sheet, not in a second drawer."""

    def setUp(self):
        super().setUp()
        fund = Account.objects.create(user=self.user, name='Funds', account_type='MUTUAL_FUND', balance=D('0'), currency='₹')
        transfer = Transfer.objects.create(user=self.user, from_account=self.bank, to_account=fund, amount=D('5000'),
                                           converted_amount=D('5000'), date=self.today, description='SIP')
        holding = Holding.objects.create(account=fund, instrument_name='Alpha Small Cap Fund')
        HoldingTransaction.objects.create(holding=holding, transfer=transfer, kind='BUY', date=self.today, units=D('10'),
                                          price=D('500'), amount=D('5000'))

    def test_both_pages_list_the_funds_in_the_sheet(self):
        for page in ('all-transactions', 'transfer-list'):
            html = self.phone(page)
            sheet = html[html.index('<template>'):html.index('</template>')]
            self.assertIn('Alpha Small Cap Fund', sheet, page)
            self.assertIn('1 fund', sheet, page)
            self.assertNotIn('data-fund-open', html[html.index('id="mobileGridView"'):], page)

    def test_the_transfer_filters_load_their_accounts(self):
        response = self.client.get(reverse('filter-options-api'), {'page': 'transfers', 'filter': 'from_account'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('HDFC Savings', [o['label'] for o in response.json()['options']])


class DayNameTests(Base):
    """A row's day is said the same way whether the list has day headings or is sorted by amount."""

    def test_today_and_yesterday_then_the_date(self):
        for days in (0, 1, 5):
            self.expense(date=self.today - timedelta(days=days), description=f'Meal {days}')
        older = date_format(self.today - timedelta(days=5), 'j M')
        for query in ({}, {'sort': 'amount_desc'}):
            grid = self.phone(time_period='all', **query)
            grid = grid[grid.index('id="mobileGridView"'):]
            for word in ('Today', 'Yesterday', older):
                self.assertIn(word, grid, query)


class GeneratedWordsTests(Base):
    """Labels the query builds itself are shown in the user's language, and are still searched in English."""

    def test_an_income_type_and_a_loan_row_are_translated(self):
        loan = Loan.objects.create(user=self.user, name='Car', loan_type='PERSONAL', initial_principal=Decimal('100000'),
                                   duration_months=10, start_date=self.today - timedelta(days=20), currency='₹')
        LoanRepayment.objects.create(loan=loan, from_account=self.bank, date=self.today, amount=Decimal('100'),
                                     base_amount=Decimal('100'), principal_portion=Decimal('100'), interest_portion=Decimal('0'))
        Income.objects.create(user=self.user, amount=Decimal('5'), base_amount=Decimal('5'), currency='₹', date=self.today,
                              account=self.bank, source_type='Salary', source='Acme', description='Pay')
        self.user.profile.language = 'hi'
        self.user.profile.save(update_fields=['language'])
        rows = self.client.get(reverse('all-transactions'), {'time_period': 'all'}).context['transactions']
        by_type = {row['type']: row for row in rows}
        self.assertEqual(by_type['INCOME']['cat'], 'वेतन')
        self.assertEqual(by_type['LOAN']['tx_description'], 'लोन भुगतान - Car')


class EmptyIncomeTests(Base):
    def empty_text(self, **query):
        return self.client.get(reverse('income-list'), query).content.decode()

    def test_a_search_with_no_match_does_not_say_there_is_no_income(self):
        Income.objects.create(user=self.user, amount=Decimal('5'), base_amount=Decimal('5'), currency='₹', date=self.today,
                              account=self.bank, source_type='Salary', source='Acme')
        page = self.empty_text(search='zzzz')
        self.assertIn('find any income records matching your filters', page)
        self.assertIn('Clear Filters', page)
        self.assertNotIn('recorded any income yet', page)

    def test_someone_without_income_is_invited_to_add_it(self):
        self.assertIn('recorded any income yet', self.empty_text())


class CustomRangeTests(Base):
    def label(self, **query):
        html = self.phone(time_period='custom', **query)
        return ' '.join(html[html.index('data-tx-period'):html.index('bi-chevron-down', html.index('data-tx-period'))].split())

    def test_the_phone_says_the_dates_in_words(self):
        for query, words in (({'start_date': '2026-12-16', 'end_date': '2026-12-24'}, '16–24 Dec 2026'),
                             ({'start_date': '2026-11-28', 'end_date': '2026-12-04'}, '28 Nov – 4 Dec 2026'),
                             ({'start_date': '2025-12-28', 'end_date': '2026-01-03'}, '28 Dec 2025 – 3 Jan 2026'),
                             ({'start_date': '2026-12-16', 'end_date': '2026-12-16'}, '16 Dec 2026'),
                             ({'start_date': '2026-12-16'}, 'From 16 Dec 2026'),
                             ({'end_date': '2026-12-24'}, 'Until 24 Dec 2026')):
            self.assertIn(words, self.label(**query), query)


class QuietListTests(Base):
    def rows(self):
        html = self.phone()
        return html[html.index('id="mobileGridView"'):]

    def test_a_day_of_several_entries_says_what_was_spent(self):
        self.expense(amount=D('49'), base_amount=D('49'))
        self.expense(amount=D('600'), base_amount=D('600'))
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.cash, amount=D('200'),
                                converted_amount=D('200'), date=self.today - timedelta(days=1))
        Income.objects.create(user=self.user, amount=D('5000'), base_amount=D('5000'), currency='₹', date=self.today,
                              account=self.bank, source_type='Salary', source='Salary')
        rows = self.phone(time_period='all')
        self.assertEqual(rows.count('₹649 spent'), 1)
        yesterday = rows[rows.index('>Yesterday<'):]
        self.assertNotIn('spent', yesterday[:yesterday.index('</div>')])

    def test_a_day_of_one_entry_has_no_total_and_each_day_is_its_own_block(self):
        self.expense()
        self.expense(date=self.today - timedelta(days=1))
        rows = self.phone(time_period='all')
        self.assertNotIn('spent</span>', rows)
        self.assertEqual(rows.count('<div class="tx-group">'), 2)

    def test_the_recurring_mark_is_in_the_sheet_and_not_on_the_row(self):
        self.expense(description='Netflix (Recurring)')
        html = self.rows()
        self.assertNotIn('bi-arrow-repeat', html[:html.index('<template>')])
        self.assertIn('bi-arrow-repeat', html[html.index('<template>'):html.index('</template>')])


class AddAgainTests(Base):
    def again(self, url_name, entry):
        return self.client.get(reverse(url_name), {'again': entry.uuid.hex})

    def test_an_expense_is_offered_with_the_same_details_and_nothing_is_saved(self):
        e = self.expense(date=self.earlier)
        response = self.again('expense-create', e)
        self.assertEqual(response.context['again'], {'amount': '649.00', 'currency': '₹', 'description': 'Dinner out',
                                                     'category': 'Food', 'account_id': self.bank.pk, 'payment_method': 'UPI'})
        self.assertContains(response, 'id="tmr-c-again"')
        self.assertEqual(Expense.objects.count(), 1)

    def test_what_a_schedule_posted_is_added_again_as_a_one_off(self):
        e = self.expense(description='Netflix (Recurring)')
        self.assertEqual(self.again('expense-create', e).context['again']['description'], 'Netflix')

    def test_an_income_opens_filled_with_todays_date(self):
        income = Income.objects.create(user=self.user, amount=D('5000'), base_amount=D('5000'), currency='₹', date=self.earlier,
                                       account=self.bank, source_type='Salary', source='Acme', description='Pay')
        form = self.again('income-create', income).context['form']
        self.assertEqual((form['amount'].value(), form['account'].value(), form['source_type'].value(), form['description'].value()),
                         (D('5000.00'), self.bank.pk, 'Salary', 'Pay'))
        self.assertNotEqual(form['date'].value(), self.earlier)

    def test_a_transfer_opens_filled(self):
        t = Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.cash, amount=D('200'),
                                    converted_amount=D('200'), date=self.earlier, description='Pocket money')
        form = self.again('transfer-create', t).context['form']
        self.assertEqual((form['from_account'].value(), form['to_account'].value(), form['amount'].value()),
                         (self.bank.pk, self.cash.pk, D('200.00')))

    def test_another_persons_entry_or_nonsense_fills_nothing(self):
        other = User.objects.create_user('someone-else', password='pw')
        theirs = self.expense(user=other, account=self.account('Theirs', other))
        self.assertIsNone(self.again('expense-create', theirs).context['again'])
        for raw in ('nonsense', '999999', ''):
            response = self.client.get(reverse('expense-create'), {'again': raw})
            self.assertIsNone(response.context['again'])

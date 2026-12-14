"""Make recurring: a row's menu starts a recurring transaction from a transaction already recorded, pre-filled, with the
first repeat a month after it (never on it) so the original is not created twice."""
from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses import recurring_prefill
from expenses.models import Account, CapitalEvent, Expense, Income, Loan, RecurringTransaction, Transfer, UserProfile

D = Decimal


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('maker', 'maker@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True, consent_granted=True, tier='PRO')
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='HDFC Savings', account_type='SAVINGS_ACCOUNT', balance=D('100000'), currency='₹')
        self.wallet = Account.objects.create(user=self.user, name='Cash', account_type='CASH_WALLET', balance=D('5000'), currency='₹')

    def expense(self, when=None, **extra):
        data = dict(user=self.user, account=self.bank, amount=D('666'), description='Rent', category='Rent', date=when or self.today, currency='₹')
        data.update(extra)
        return Expense.objects.create(**data)

    def income(self, when=None, **extra):
        data = dict(user=self.user, account=self.bank, amount=D('50000'), source='Salary', source_type='Salary', date=when or self.today, currency='₹')
        data.update(extra)
        return Income.objects.create(**data)

    def transfer(self, when=None):
        return Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.wallet, amount=D('2000'), date=when or self.today,
                                       description='Pocket money')

    def form(self, **params):
        response = self.client.get(reverse('recurring-create'), params)
        self.assertEqual(response.status_code, 200)
        return response


class PrefillTests(Base):
    def test_an_expense_fills_the_form(self):
        expense = self.expense(payment_method='UPI')
        initial = self.form(from_expense=expense.uuid).context['form'].initial
        self.assertEqual(initial['transaction_type'], 'EXPENSE')
        self.assertEqual((initial['amount'], initial['description'], initial['category'], initial['currency']), (D('666'), 'Rent', 'Rent', '₹'))
        self.assertEqual((initial['account'], initial['payment_method'], initial['frequency']), (self.bank.pk, 'UPI', 'MONTHLY'))

    def test_an_income_fills_the_form(self):
        income = self.income()
        initial = self.form(from_income=income.uuid).context['form'].initial
        self.assertEqual(initial['transaction_type'], 'INCOME')
        self.assertEqual((initial['amount'], initial['source'], initial['account'], initial['frequency']), (D('50000'), 'Salary', self.bank.pk, 'MONTHLY'))

    def test_a_transfer_fills_the_form(self):
        transfer = self.transfer()
        initial = self.form(from_transfer=transfer.uuid).context['form'].initial
        self.assertEqual(initial['transaction_type'], 'TRANSFER')
        self.assertEqual((initial['from_account'], initial['to_account'], initial['amount'], initial['description']),
                         (self.bank.pk, self.wallet.pk, D('2000'), 'Pocket money'))

    def test_the_numeric_id_works_as_well_as_the_uuid(self):
        expense = self.expense()
        self.assertEqual(self.form(from_expense=expense.pk).context['form'].initial['description'], 'Rent')

    def test_the_id_without_dashes_that_all_transactions_writes_works_too(self):
        expense = self.expense()
        self.assertEqual(self.form(from_expense=expense.uuid.hex).context['form'].initial['description'], 'Rent')

    def test_the_first_repeat_is_a_month_after_the_transaction(self):
        when = self.today + timedelta(days=3)                        # (not yet past, so there is nothing to roll forward)
        initial = self.form(from_expense=self.expense(when=when).uuid).context['form'].initial
        self.assertEqual(initial['start_date'], when + relativedelta(months=1))

    def test_an_old_transaction_gives_the_next_monthly_date_not_a_date_in_the_past(self):
        old = self.today - relativedelta(months=3, days=-5)
        start = self.form(from_expense=self.expense(when=old).uuid).context['form'].initial['start_date']
        self.assertGreaterEqual(start, self.today)
        self.assertLess(start, self.today + relativedelta(months=1, days=1))
        self.assertEqual((start.year * 12 + start.month - old.year * 12 - old.month) >= 1, True)

    def test_the_first_repeat_function(self):
        self.assertEqual(recurring_prefill.first_repeat(date(2026, 1, 31), date(2026, 1, 31)), date(2026, 2, 28))
        self.assertEqual(recurring_prefill.first_repeat(date(2026, 1, 5), date(2026, 4, 1)), date(2026, 4, 5))
        self.assertEqual(recurring_prefill.first_repeat(date(2026, 1, 5), date(2026, 4, 5)), date(2026, 4, 5))
        self.assertEqual(recurring_prefill.first_repeat(date(2026, 1, 5), date(2026, 4, 6)), date(2026, 5, 5))


class SafetyTests(Base):
    def test_someone_elses_transaction_is_not_used(self):
        other = User.objects.create_user('other', 'other@example.com', 'pw')
        theirs = Expense.objects.create(user=other, amount=D('9'), description='Secret', category='Food', date=self.today, currency='₹')
        response = self.form(from_expense=theirs.uuid)
        self.assertNotIn('Secret', response.content.decode())
        self.assertIsNone(response.context['prefill_note'])

    def test_a_deleted_one_a_wrong_id_or_no_id_opens_the_empty_form(self):
        income = self.income()
        Income.objects.filter(pk=income.pk).update(is_deleted=True)
        for params in ({'from_income': income.uuid}, {'from_expense': 'nonsense'}, {'from_transfer': '999999'}, {}):
            response = self.form(**params)
            self.assertIsNone(response.context['prefill_note'], params)
            self.assertNotEqual(response.context['form'].initial.get('frequency'), 'MONTHLY', params)

    def test_the_old_prefill_by_name_and_amount_still_works(self):
        initial = self.form(description='Netflix', amount='649').context['form'].initial
        self.assertEqual((initial['description'], initial['amount']), ('Netflix', '649'))


class NoteTests(Base):
    def test_the_page_says_what_it_is_based_on_and_when_the_first_repeat_is(self):
        expense = self.expense(when=self.today + timedelta(days=3))
        html = self.form(from_expense=expense.uuid).content.decode()
        self.assertIn('id="prefill-note"', html)
        self.assertIn('Based on your expense of ₹666', html)
        self.assertIn('counted twice', html)
        self.assertIn((expense.date + relativedelta(months=1)).strftime('%-d %b %Y'), html)

    def test_the_amount_in_the_note_is_grouped_the_way_its_currency_is_and_keeps_its_paise(self):
        rupees = self.expense(amount=D('250000.00'))
        self.assertIn('Based on your expense of ₹2,50,000 on', self.form(from_expense=rupees.uuid).content.decode())
        paise = self.expense(amount=D('1234567.50'))
        self.assertIn('of ₹12,34,567.50 on', self.form(from_expense=paise.uuid).content.decode())
        dollars = self.expense(amount=D('1234567.89'), currency='$')
        self.assertIn('of $1,234,567.89 on', self.form(from_expense=dollars.uuid).content.decode())

    def test_a_plain_new_form_has_no_note(self):
        self.assertNotIn('prefill-note', self.form().content.decode())


class MenuTests(Base):
    def test_every_list_offers_it_for_its_rows(self):
        expense, income, transfer = self.expense(), self.income(), self.transfer()
        for url, param, row in ((reverse('expense-list'), 'from_expense', expense), (reverse('income-list'), 'from_income', income),
                                (reverse('transfer-list'), 'from_transfer', transfer)):
            html = self.client.get(url).content.decode()
            self.assertIn('Make recurring', html, url)
            self.assertIn(f'{param}={row.uuid}', html, url)

    def test_an_entry_a_schedule_posted_is_not_offered_it_again(self):
        posted = self.expense(description='Gym (Recurring)')
        plain = self.expense(description='Cab')
        income = self.income(description='Pay (Recurring)')
        transfer = self.transfer()
        Transfer.objects.filter(pk=transfer.pk).update(description='SIP (Recurring)')
        for url in (reverse('expense-list'), reverse('income-list'), reverse('transfer-list'), reverse('all-transactions')):
            html = self.client.get(url).content.decode()
            for param, row in (('from_expense', posted), ('from_income', income), ('from_transfer', transfer)):
                self.assertNotIn(f'{param}={row.uuid}', html, url)
                self.assertNotIn(f'{param}={row.uuid.hex}', html, url)   # (the all-transactions page writes the id without dashes)
        self.assertIn(f'from_expense={plain.uuid}', self.client.get(reverse('expense-list')).content.decode())
        self.assertIn(f'from_expense={plain.uuid.hex}', self.client.get(reverse('all-transactions')).content.decode())

    def test_all_transactions_offers_it_for_expenses_incomes_and_transfers_only(self):
        self.expense(), self.income(), self.transfer()
        html = self.client.get(reverse('all-transactions')).content.decode()
        for param in ('from_expense=', 'from_income=', 'from_transfer='):
            self.assertIn(param, html, param)

    def test_both_the_table_and_the_phone_cards_get_it(self):
        expense = self.expense()
        html = self.client.get(reverse('expense-list')).content.decode()
        self.assertEqual(html.count(f'from_expense={expense.uuid}'), 2)


class SavingTests(Base):
    def test_saving_the_prefilled_form_creates_the_schedule_and_does_not_double_the_original(self):
        when = self.today + timedelta(days=3)
        expense = self.expense(when=when, category='Bills')
        initial = self.form(from_expense=expense.uuid).context['form'].initial
        data = {'transaction_type': 'EXPENSE', 'amount': '666.00', 'currency': '₹', 'account': self.bank.pk, 'category': 'Bills',
                'description': 'Rent', 'frequency': 'MONTHLY', 'start_date': initial['start_date'].isoformat(), 'payment_method': 'Cash',
                'is_active': 'on'}
        response = self.client.post(reverse('recurring-create'), data)
        self.assertRedirects(response, reverse('recurring-list'), fetch_redirect_response=False)
        schedule = RecurringTransaction.objects.get(user=self.user)
        self.assertEqual((schedule.amount, schedule.frequency, schedule.start_date), (D('666.00'), 'MONTHLY', when + relativedelta(months=1)))
        self.assertEqual(Expense.objects.filter(user=self.user, description='Rent').count(), 1)

    def test_at_the_plan_limit_the_existing_message_and_pricing_page_still_apply(self):
        UserProfile.objects.filter(user=self.user).update(tier='FREE')
        for i in range(2):
            RecurringTransaction.objects.create(user=self.user, transaction_type='EXPENSE', amount=D('1'), description=f'x{i}', frequency='MONTHLY',
                                                start_date=self.today + timedelta(days=5), next_due_date=self.today + timedelta(days=5), account=self.bank)
        expense = self.expense()
        response = self.client.get(reverse('recurring-create'), {'from_expense': expense.uuid})
        self.assertRedirects(response, reverse('pricing'), fetch_redirect_response=False)


class BigPurchaseTests(Base):
    """A big purchase (capital event) can be made recurring too, except a loan prepayment or down payment, which change the
    loan itself and not only the money."""

    def big(self, when=None, **extra):
        data = dict(user=self.user, account=self.bank, amount=D('90000'), date=when or self.today, subtype='large_purchase', note='Laptop',
                    category='Electronics', currency='₹', exclude_from_averages=False, exclude_from_budget=True, include_in_net_worth=True)
        data.update(extra)
        return CapitalEvent.objects.create(**data)

    def loan(self):
        return Loan.objects.create(user=self.user, name='Home Loan', loan_type='HOME', initial_principal=D('500000'), duration_months=60,
                                   start_date=self.today - timedelta(days=90), currency='₹')

    def test_a_big_purchase_fills_the_form(self):
        event = self.big()
        initial = self.form(from_capital_event=event.uuid).context['form'].initial
        self.assertEqual(initial['transaction_type'], 'CAPITAL')
        self.assertEqual((initial['amount'], initial['description'], initial['currency']), (D('90000'), 'Laptop', '₹'))
        self.assertEqual((initial['account'], initial['capital_subtype'], initial['frequency']), (self.bank.pk, 'large_purchase', 'MONTHLY'))
        self.assertEqual((initial['exclude_from_averages'], initial['exclude_from_budget'], initial['include_in_net_worth']), (False, True, True))
        self.assertEqual(initial['start_date'], event.date + relativedelta(months=1))

    def test_a_category_that_is_not_one_of_the_persons_own_is_left_out_and_one_that_is_kept(self):
        event = self.big(category='Electronics')                    # free text on a big purchase: not a category of the person
        self.assertEqual(self.form(from_capital_event=event.uuid).context['form'].initial['category'], '')
        from expenses.models import Category
        Category.objects.get_or_create(user=self.user, name='Electronics')
        self.assertEqual(self.form(from_capital_event=event.uuid).context['form'].initial['category'], 'Electronics')

    def test_the_page_names_it_a_big_purchase(self):
        event = self.big()
        self.assertIn('Based on your big purchase of ₹90,000', self.form(from_capital_event=event.uuid).content.decode())

    def test_a_loan_prepayment_or_down_payment_opens_the_empty_form(self):
        for subtype in ('loan_prepayment', 'loan_down_payment'):
            event = self.big(subtype=subtype)
            self.assertNotIn('transaction_type', self.form(from_capital_event=event.uuid).context['form'].initial, subtype)

    def test_an_event_linked_to_a_loan_opens_the_empty_form(self):
        event = self.big(linked_loan=self.loan())
        self.assertNotIn('transaction_type', self.form(from_capital_event=event.uuid).context['form'].initial)

    def test_someone_elses_big_purchase_is_not_used(self):
        other = User.objects.create_user('other', 'other@example.com', 'pw')
        theirs = CapitalEvent.objects.create(user=other, amount=D('5'), date=self.today, subtype='other', currency='₹')
        self.assertNotIn('transaction_type', self.form(from_capital_event=theirs.uuid).context['form'].initial)

    def test_saving_the_prefilled_form_creates_the_schedule_and_does_not_double_the_original(self):
        when = self.today + timedelta(days=3)
        event = self.big(when=when)
        initial = self.form(from_capital_event=event.uuid).context['form'].initial
        data = {'transaction_type': 'CAPITAL', 'amount': '90000.00', 'currency': '₹', 'account': self.bank.pk, 'category': '',
                'description': 'Laptop', 'frequency': 'MONTHLY', 'start_date': initial['start_date'].isoformat(), 'capital_subtype': 'large_purchase',
                'exclude_from_budget': 'on', 'include_in_net_worth': 'on', 'payment_method': 'Cash', 'is_active': 'on'}
        response = self.client.post(reverse('recurring-create'), data)
        self.assertEqual(response.status_code, 302, response.context['form'].errors.as_json() if response.context else '')
        schedule = RecurringTransaction.objects.get(user=self.user)
        self.assertEqual((schedule.transaction_type, schedule.capital_subtype, schedule.start_date), ('CAPITAL', 'large_purchase', when + relativedelta(months=1)))
        self.assertEqual(CapitalEvent.objects.filter(user=self.user).count(), 1)

    def test_the_menu_offers_it_on_all_transactions_and_on_the_big_purchases_page(self):
        event = self.big()
        html = self.client.get(reverse('all-transactions')).content.decode()
        self.assertIn(f'from_capital_event={event.uuid.hex}', html)
        self.assertEqual(html.count(f'from_capital_event={event.uuid.hex}'), 2)          # the table and the phone cards
        html = self.client.get(reverse('capital-event-list')).content.decode()
        self.assertIn(f'from_capital_event={event.uuid}', html)

    def test_an_entry_a_schedule_posted_and_a_loan_linked_one_are_not_offered_it(self):
        posted = self.big(note='Laptop (Recurring)')
        linked = self.big(note='Prepayment', subtype='loan_prepayment', linked_loan=self.loan())
        for url in (reverse('all-transactions'), reverse('capital-event-list')):
            html = self.client.get(url).content.decode()
            for event in (posted, linked):
                self.assertNotIn(f'from_capital_event={event.uuid}', html, url)
                self.assertNotIn(f'from_capital_event={event.uuid.hex}', html, url)

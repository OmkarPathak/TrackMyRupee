"""What is sent twice is saved once; what is turned into something else, or taken back, twice at once happens once."""
from datetime import timedelta
from decimal import Decimal as D
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, CapitalEvent, Expense, Income, Loan, LoanRepayment, RecurringTransaction, SavingsGoal, UserProfile


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('twice', password='x')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True)
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('100000'))

    def money(self):
        self.bank.refresh_from_db()
        return self.bank.balance


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'once'}})
class SentTwiceTests(Base):
    def purchase(self, mark='a', **more):
        return self.client.post(reverse('capital-event-create'), {
            'date': self.today, 'amount': '5000', 'currency': '₹', 'subtype': 'other', 'account': self.bank.pk, 'note': 'Sofa',
            'include_in_net_worth': 'on', '_once': mark, **more})

    def test_the_second_copy_gets_the_first_answer_and_saves_nothing(self):
        first, second = self.purchase(), self.purchase()
        self.assertEqual((first.status_code, second.status_code, first['Location']), (302, 302, second['Location']))
        self.assertEqual((CapitalEvent.objects.count(), self.money()), (1, D('95000')))

    def test_the_same_thing_bought_again_or_another_one_is_saved(self):
        self.purchase()
        self.purchase(mark='b')                 # the page was opened again
        self.purchase(amount='6000')            # gone back, and changed
        self.assertEqual(CapitalEvent.objects.count(), 3)

    def test_a_form_with_a_mistake_can_be_sent_again(self):
        for _again in range(2):
            self.assertEqual(self.purchase(amount='').status_code, 200)
        self.assertEqual(CapitalEvent.objects.count(), 0)

    def test_without_the_mark_or_without_the_cache_forms_work_as_before(self):
        self.purchase(mark='')
        with patch('expenses.once.cache.add', side_effect=ConnectionError), self.assertLogs('expenses.once', 'WARNING'):
            self.purchase()
        self.assertEqual(CapitalEvent.objects.count(), 2)

    def test_somebody_else_sending_the_same_words_is_somebody_else(self):
        form = {'name': 'Trip', 'target_amount': '1000', 'currency': '₹', 'icon': '🎯', 'color': 'primary', '_once': 'same'}
        self.client.post(reverse('goal-create'), form)
        other = User.objects.create_user('other', password='x')
        UserProfile.objects.filter(user=other).update(tier='PRO', is_lifetime=True)
        self.client.force_login(other)
        self.client.post(reverse('goal-create'), form)
        self.assertEqual(SavingsGoal.objects.values('user').distinct().count(), 2)


class AtTheSameMomentTests(Base):
    """Both requests read the entry before either has finished: here the second one is given the entry as it was read then."""

    def again(self, where, url, entry):
        with patch(where, return_value=entry):
            return self.client.post(url)

    def test_an_expense_becomes_one_purchase(self):
        spent = Expense.objects.create(user=self.user, account=self.bank, amount=D('700'), currency='₹', date=self.today, category='Food', description='Sofa')
        stale = Expense.objects.select_related('account').get(pk=spent.pk)
        url = reverse('expense-convert', args=[spent.uuid])
        self.client.post(url)
        self.again('expenses.views.expenses.get_object_by_uuid_or_pk', url, stale)
        self.assertEqual((CapitalEvent.objects.count(), Expense.objects.count(), self.money()), (1, 0, D('99300')))

    def test_a_purchase_becomes_one_expense(self):
        event = CapitalEvent.objects.create(user=self.user, account=self.bank, amount=D('700'), currency='₹', date=self.today, subtype='other')
        stale = CapitalEvent.objects.get(pk=event.pk)
        url = reverse('capital-event-convert', args=[event.uuid])
        self.client.post(url)
        self.again('expenses.views.capital_events.get_object_by_uuid_or_pk', url, stale)
        self.assertEqual((CapitalEvent.objects.count(), Expense.objects.count(), self.money()), (0, 1, D('99300')))

    def test_a_prepayment_deleted_twice_gives_the_months_back_once(self):
        loan = Loan.objects.create(user=self.user, name='Home', loan_type='HOME', repayment_type='EMI', initial_principal=D('1200000'), currency='₹',
                                   duration_months=110, start_date=self.today)
        event = CapitalEvent.objects.create(user=self.user, account=self.bank, amount=D('5000'), currency='₹', date=self.today,
                                            subtype='loan_prepayment', linked_loan=loan, prepay_effect='term', prepay_months_cut=10)
        stale = CapitalEvent.objects.get(pk=event.pk)
        url = reverse('capital-event-delete', args=[event.uuid])
        self.client.post(url)
        self.again('expenses.views.capital_events.CapitalEventDeleteView.get_object', url, stale)
        loan.refresh_from_db()
        self.assertEqual((loan.duration_months, self.money()), (120, D('100000')))


class NoRoomForAScheduleTests(Base):
    """A schedule over the plan's limit would be saved and never run: none is made, and the page says why."""

    def setUp(self):
        super().setUp()
        for n in range(30):
            RecurringTransaction.objects.create(user=self.user, transaction_type='EXPENSE', amount=D('10'), currency='₹', account=self.bank,
                                                description=f'Bill {n}', category='Bills', frequency='MONTHLY', start_date=self.today + timedelta(days=9))
        UserProfile.objects.filter(user=self.user).update(tier='PLUS')

    def test_income_is_saved_without_one(self):
        page = self.client.post(reverse('income-create'), {
            'date': self.today, 'amount': '900', 'currency': '₹', 'source_type': 'Salary', 'account': self.bank.pk,
            'description': 'Pay', 'add_to_recurring': 'on', 'frequency': 'MONTHLY'}, follow=True)
        self.assertEqual((Income.objects.count(), RecurringTransaction.objects.count()), (1, 30))
        self.assertContains(page, 'No schedule was added')

    def test_a_repayment_is_saved_without_one(self):
        loan = Loan.objects.create(user=self.user, name='Car', loan_type='CAR', repayment_type='EMI', initial_principal=D('100000'), currency='₹',
                                   duration_months=24, start_date=self.today - timedelta(days=40))
        page = self.client.post(reverse('loan-repayment-create', args=[loan.uuid]), {
            'date': self.today, 'amount': '5000', 'principal_portion': '4000', 'interest_portion': '1000', 'from_account': self.bank.pk,
            'add_to_recurring': 'on', 'recurring_frequency': 'MONTHLY'}, follow=True)
        self.assertEqual((LoanRepayment.objects.count(), RecurringTransaction.objects.count()), (1, 30))
        self.assertContains(page, 'No schedule was added')


class ReconcileACardTests(Base):
    def setUp(self):
        super().setUp()
        self.card = Account.objects.create(user=self.user, name='Visa', account_type='CREDIT_CARD', balance=D('0'))
        Expense.objects.create(user=self.user, account=self.card, amount=D('4200'), currency='₹', date=self.today, category='Food', description='Dinner')
        self.url = reverse('account-reconcile', args=[self.card.uuid])

    def test_it_asks_what_was_owed_as_the_account_form_does(self):
        self.assertContains(self.client.get(self.url), 'How much did you owe that day?')
        self.assertNotContains(self.client.get(reverse('account-reconcile', args=[self.bank.uuid])), 'How much did you owe')

    def test_what_was_owed_is_held_below_zero_on_both_steps(self):
        form = {'statement_date': self.today, 'statement_balance': '4200', 'balance_owed': '1'}
        self.assertTrue(self.client.post(self.url, form).context['comparison'].matched)
        page = self.client.post(self.url, {**form, 'statement_balance': '5000'})
        self.assertEqual(page.context['comparison'].difference, D('-800'))
        self.assertContains(page, 'name="statement_balance" value="-5000.00"')
        self.client.post(reverse('account-reconcile-confirm', args=[self.card.uuid]),
                         {'statement_date': self.today, 'statement_balance': '-5000.00', 'action': 'adjust'})
        self.card.refresh_from_db()
        self.assertEqual(self.card.balance, D('-5000'))

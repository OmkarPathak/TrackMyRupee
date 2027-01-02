"""Closing and reopening an account: what it asks, what it does to the money and to past net worth, and what a closed account refuses."""
import importlib
from datetime import timedelta
from decimal import Decimal as D

from django.apps import apps
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses import account_closing
from expenses.account_closing import AccountClosed
from expenses.importing.undo import undo_batch
from expenses.ledger_alignment import align_ledger_to_balance, drift
from expenses.ledger_read_service import LedgerReadService
from expenses.models import (
    Account,
    CapitalEvent,
    Expense,
    FXRate,
    GoalContribution,
    Holding,
    HoldingTransaction,
    ImportBatch,
    Income,
    Loan,
    LoanDisbursement,
    LoanRepayment,
    PhysicalAsset,
    RecurringTransaction,
    SavingsGoal,
    Transfer,
    UserProfile,
)
from expenses.views.settings import delete_user_account


class ClosingCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('asha', password='x')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', currency='₹')
        self.user = User.objects.get(pk=self.user.pk)
        Account.objects.filter(user=self.user).delete()
        self.today = timezone.localdate()
        self.hdfc = self.account('HDFC Savings', 50000)
        self.sbi = self.account('SBI Savings', 6000)
        self.client.force_login(self.user)

    def account(self, name, balance=0, kind='SAVINGS_ACCOUNT', **more):
        made = Account.objects.create(user=self.user, name=name, balance=D(balance), account_type=kind, currency=more.pop('currency', '₹'), **more)
        if made.balance and kind in ('SAVINGS_ACCOUNT', 'CURRENT_ACCOUNT', 'CREDIT_CARD'):
            align_ledger_to_balance(made, kind='opening')
        return made

    def ago(self, days):
        return self.today - timedelta(days=days)

    def spend(self, account, amount, days=5, **more):
        return Expense.objects.create(user=self.user, account=account, amount=D(amount), currency=account.currency, date=self.ago(days),
                                      category='Bills', description=more.pop('description', 'Electricity bill'), **more)

    def close(self, account, **data):
        data.setdefault('closed_on', self.today.isoformat())
        return self.client.post(reverse('account-close', args=[account.uuid]), data)

    def net_worth(self, days=0):
        day = self.ago(days) if days else None
        alone = LedgerReadService.get_net_worth(User.objects.get(pk=self.user.pk), as_of=day)[0]
        if day:
            self.assertEqual(LedgerReadService.get_net_worth_on_days(User.objects.get(pk=self.user.pk), [day, self.ago(400)])[day][0], alone)
        return alone


class ClosingTests(ClosingCase):
    def test_the_money_moves_to_another_account(self):
        self.spend(self.sbi, 1100)
        before = self.net_worth()
        answer = self.close(self.sbi, money='moved', move_to=self.hdfc.pk)
        self.assertRedirects(answer, reverse('account-detail', args=[self.sbi.uuid]))
        self.sbi.refresh_from_db(), self.hdfc.refresh_from_db()
        self.assertEqual((self.sbi.is_active, self.sbi.closed_on, self.sbi.balance, self.sbi.closing_correction), (False, self.today, D('0'), None))
        self.assertEqual(self.hdfc.balance, D('54900'))
        self.assertEqual(Transfer.objects.get().amount, D('4900'))
        self.assertEqual(self.net_worth(), before)
        self.assertEqual(Expense.objects.get().account, self.sbi)

    def test_money_that_is_gone_is_corrected_and_is_not_spending(self):
        self.spend(self.sbi, 1100)
        then = self.net_worth(2)
        self.close(self.sbi, money='gone')
        self.sbi.refresh_from_db()
        self.assertEqual((self.sbi.balance, self.sbi.closing_correction), (D('0'), D('-4900')))
        self.assertEqual(drift(self.sbi), D('0'))
        self.assertEqual(self.net_worth(), D('50000'))
        self.assertEqual(self.net_worth(2), then)                       # (the past keeps the money it had)
        self.assertFalse(Transfer.objects.exists())
        self.assertEqual(Expense.objects.count(), 1)

    def test_an_answer_sent_twice_is_taken_once_and_ends_on_the_same_page(self):
        page = reverse('account-detail', args=[self.sbi.uuid])
        for money in (dict(money='moved', move_to=self.hdfc.pk), dict(money='gone')):
            for moved in Transfer.objects.all():
                moved.delete()
            self.sbi.refresh_from_db()
            self.assertEqual(self.sbi.balance, 6000)
            for _copy in range(2):
                self.assertRedirects(self.close(self.sbi, **money), page)
            self.assertEqual(Transfer.objects.count(), 1 if 'move_to' in money else 0)
            in_sheet = self.client.post(reverse('account-close', args=[self.sbi.uuid]), money, headers={'HX-Request': 'true'})
            self.assertEqual(in_sheet['HX-Redirect'], page)
            for _copy in range(2):
                self.assertRedirects(self.client.post(reverse('account-restore', args=[self.sbi.uuid])), page)
            self.sbi.refresh_from_db()
            self.assertTrue(self.sbi.is_active)
            self.assertEqual(self.sbi.balance, 0 if 'move_to' in money else 6000)

    def test_an_overdrawn_account_is_settled_from_the_other(self):
        owes = self.account('Overdraft', -700, kind='CURRENT_ACCOUNT')
        self.close(owes, money='moved', move_to=self.hdfc.pk)
        owes.refresh_from_db(), self.hdfc.refresh_from_db()
        self.assertEqual((owes.balance, self.hdfc.balance, owes.is_active), (D('0'), D('49300'), False))

    def test_a_foreign_account_ends_at_zero(self):
        FXRate.objects.create(from_currency='USD', to_currency='INR', rate=D('83.37'), as_of_date=self.ago(1), source='test')
        for money, data in ((D('101.37'), 'up'), (D('-55.55'), 'down')):
            with self.subTest(data):
                dollars = self.account(f'Dollars {data}', money, currency='$')
                self.assertEqual(self.close(dollars, money='moved', move_to=self.hdfc.pk).status_code, 302)
                dollars.refresh_from_db()
                self.assertEqual((dollars.balance, drift(dollars)), (D('0'), D('0')))

    def test_a_card_has_to_be_paid_off_first(self):
        card = self.account('ICICI Card', -8420, kind='CREDIT_CARD')
        self.assertContains(self.client.get(reverse('account-close', args=[card.uuid])), 'Pay this card off first')
        self.assertEqual(self.close(card, money='gone').status_code, 200)
        card.refresh_from_db()
        self.assertTrue(card.is_active)
        Transfer.objects.create(user=self.user, from_account=self.hdfc, to_account=card, amount=D('8420'), date=self.today)
        self.assertEqual(self.close(card).status_code, 302)
        card.refresh_from_db()
        self.assertFalse(card.is_active)

    def test_the_pay_link_fills_in_the_transfer(self):
        card = self.account('ICICI Card', -8420, kind='CREDIT_CARD')
        page = self.client.get(reverse('account-close', args=[card.uuid])).content.decode()
        link = f"{reverse('transfer-create')}?to_account={card.pk}&amp;amount=8420.00"
        self.assertIn(link.replace('&amp;', '&'), page.replace('&amp;', '&'))
        form = self.client.get(link.replace('&amp;', '&')).context['form']
        self.assertEqual((form['to_account'].value(), str(form['amount'].value())), (card.pk, '8420.00'))

    def test_a_card_in_credit_can_give_it_back(self):
        card = self.account('ICICI Card', 300, kind='CREDIT_CARD')
        self.assertEqual(self.close(card, money='moved', move_to=self.hdfc.pk).status_code, 302)
        self.hdfc.refresh_from_db()
        self.assertEqual(self.hdfc.balance, D('50300'))

    def test_the_day_is_not_before_the_last_entry_nor_after_today(self):
        self.spend(self.sbi, 100, days=3)
        for day, words in ((self.ago(4), 'has an entry on'), (self.today + timedelta(days=1), 'in the future')):
            self.assertContains(self.close(self.sbi, closed_on=day.isoformat(), money='gone'), words)
        self.assertEqual(self.close(self.sbi, closed_on=self.ago(3).isoformat(), money='moved', move_to=self.hdfc.pk).status_code, 302)
        self.sbi.refresh_from_db()
        self.assertEqual((self.sbi.closed_on, Transfer.objects.get().date), (self.ago(3), self.ago(3)))

    def test_it_asks_where_the_money_went(self):
        self.assertContains(self.close(self.sbi), 'Say where the money went.')
        self.assertContains(self.close(self.sbi, money='moved'), 'Choose the account.')
        other = User.objects.create_user('ravi', password='x')
        theirs = Account.objects.create(user=other, name='Theirs', balance=0, account_type='SAVINGS_ACCOUNT', currency='₹')
        for wrong in (theirs.pk, self.sbi.pk):
            self.assertEqual(self.close(self.sbi, money='moved', move_to=wrong).status_code, 200)
        self.assertFalse(Transfer.objects.exists())
        self.sbi.refresh_from_db()
        self.assertTrue(self.sbi.is_active)

    def test_another_persons_account_is_not_found(self):
        self.client.force_login(User.objects.create_user('ravi', password='x'))
        unused = self.account('Never used')
        for name in ('account-close', 'account-restore', 'account-delete'):
            self.assertEqual(self.client.post(reverse(name, args=[unused.uuid]), {'closed_on': self.today}).status_code, 404)
        unused.refresh_from_db()
        self.assertEqual((unused.is_active, unused.closed_on), (True, None))

    def test_schedules_stop_and_stay_off_after_reopening(self):
        plan = RecurringTransaction.objects.create(user=self.user, transaction_type='EXPENSE', amount=D('100'), description='Gym', category='Health',
                                                   frequency='MONTHLY', start_date=self.today + timedelta(days=5), account=self.sbi)
        self.close(self.sbi, money='gone')
        plan.refresh_from_db()
        self.assertFalse(plan.is_active)
        self.client.post(reverse('account-restore', args=[self.sbi.uuid]))
        plan.refresh_from_db()
        self.assertFalse(plan.is_active)

    def test_reopening_brings_a_corrected_balance_back(self):
        self.close(self.sbi, money='gone')
        self.assertRedirects(self.client.post(reverse('account-restore', args=[self.sbi.uuid])), reverse('account-detail', args=[self.sbi.uuid]))
        self.sbi.refresh_from_db()
        self.assertEqual((self.sbi.is_active, self.sbi.closed_on, self.sbi.closing_correction, self.sbi.balance, drift(self.sbi)),
                         (True, None, None, D('6000'), D('0')))
        self.assertEqual(self.net_worth(), D('56000'))
        self.close(self.sbi, money='gone')                              # (and again, the same way)
        self.sbi.refresh_from_db()
        self.assertEqual((self.sbi.balance, drift(self.sbi), self.net_worth()), (D('0'), D('0'), D('50000')))

    def test_reopening_keeps_the_plan_limit_and_the_name_rule(self):
        self.close(self.sbi, money='gone')
        self.account('sbi savings')
        answer = self.client.post(reverse('account-restore', args=[self.sbi.uuid]), follow=True)
        self.assertContains(answer, 'Rename that one before reopening')
        self.sbi.refresh_from_db()
        self.assertFalse(self.sbi.is_active)

    def test_closing_twice_does_nothing_more(self):
        self.close(self.sbi, money='moved', move_to=self.hdfc.pk)
        self.close(self.sbi, money='moved', move_to=self.hdfc.pk)
        account_closing.close(self.sbi, self.today, move_to=self.hdfc)
        self.assertEqual(Transfer.objects.count(), 1)

    def test_the_dialog_is_a_part_and_the_page_is_whole(self):
        url = reverse('account-close', args=[self.sbi.uuid])
        part, page = self.client.get(url, HTTP_HX_REQUEST='true'), self.client.get(url)
        self.assertNotContains(part, '<html')
        self.assertContains(page, '<html')
        for answer in (part, page):
            self.assertContains(answer, 'It still has ₹6,000. Where did it go?')
        done = self.client.post(url, {'closed_on': self.today, 'money': 'gone'}, HTTP_HX_REQUEST='true')
        self.assertEqual(done['HX-Redirect'], reverse('account-detail', args=[self.sbi.uuid]))

    def test_every_kind_of_account_can_be_closed(self):
        for code, label in (c for _g, kinds in Account.ACCOUNT_TYPES for c in kinds):
            with self.subTest(code):
                made = self.account(f'One {label}', 0, kind=code)
                self.assertEqual(self.client.get(reverse('account-close', args=[made.uuid])).status_code, 200)
                self.assertEqual(self.close(made, money='gone').status_code, 302)
                made.refresh_from_db()
                self.assertEqual(made.closed_on, self.today)
                self.assertEqual(self.client.get(reverse('account-detail', args=[made.uuid])).status_code, 200)

    def test_a_policy_stops_and_comes_back_with_its_account(self):
        policy = PhysicalAsset.objects.create(user=self.user, name='LIC', asset_class='INSURANCE', currency='₹')
        account = self.account('LIC', 0, kind='LIFE_INSURANCE', linked_physical_asset=policy)
        self.close(account)
        policy.refresh_from_db()
        self.assertFalse(policy.is_active)
        self.client.post(reverse('account-restore', args=[account.uuid]))
        policy.refresh_from_db()
        self.assertTrue(policy.is_active)


class DeletingTests(ClosingCase):
    def test_only_an_account_with_nothing_in_it_can_be_deleted(self):
        mistake = self.account('Typo')
        self.assertEqual(self.client.get(reverse('account-delete', args=[mistake.uuid])).status_code, 200)
        self.client.post(reverse('account-delete', args=[mistake.uuid]))
        self.assertFalse(Account.objects.filter(pk=mistake.pk).exists())
        self.spend(self.sbi, 10)
        self.assertRedirects(self.client.post(reverse('account-delete', args=[self.sbi.uuid])), reverse('account-close', args=[self.sbi.uuid]))
        self.sbi.refresh_from_db()
        self.assertTrue(self.sbi.is_active)

    def test_the_menus_offer_delete_only_then(self):
        self.spend(self.sbi, 10)
        mistake = self.account('Typo')
        for account, offered in ((self.sbi, False), (mistake, True)):
            page = self.client.get(reverse('account-detail', args=[account.uuid])).content.decode()
            self.assertEqual(reverse('account-delete', args=[account.uuid]) in page, offered)
            self.assertIn(reverse('account-close', args=[account.uuid]), page)
        rows = self.client.get(reverse('account-list')).content.decode()
        self.assertIn(reverse('account-delete', args=[mistake.uuid]), rows)
        self.assertNotIn(reverse('account-delete', args=[self.sbi.uuid]), rows)

    def test_a_person_with_closed_accounts_can_delete_everything(self):
        self.spend(self.sbi, 10)
        Transfer.objects.create(user=self.user, from_account=self.sbi, to_account=self.hdfc, amount=D('5'), date=self.today)
        account_closing.close(self.sbi, self.today, correct=True)
        fund = self.account('Demat', 0, kind='MUTUAL_FUNDS')
        holding = Holding.objects.create(account=fund, instrument_name='Nifty', units=0)
        for kind in ('BUY', 'SELL'):
            HoldingTransaction.objects.create(holding=holding, kind=kind, date=self.ago(3), units=D('1'), price=D('10'), amount=D('10'))
        account_closing.close(fund, self.today)
        delete_user_account(self.user.pk)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        self.assertFalse(Account.objects.filter(name__in=('SBI Savings', 'Demat')).exists())


class LockedEntryTests(ClosingCase):
    """Whatever the way in, an entry of a closed account keeps its amount, date and account."""

    def setUp(self):
        super().setUp()
        user, sbi = self.user, self.sbi
        loan = Loan.objects.create(user=user, name='Car', initial_principal=D('50000'), duration_months=12, start_date=self.ago(90), currency='₹')
        goal = SavingsGoal.objects.create(user=user, name='Goa', target_amount=D('9000'), currency='₹', target_date=self.today + timedelta(days=90))
        fund = self.account('Demat', 0, kind='MUTUAL_FUNDS')
        holding = Holding.objects.create(account=fund, instrument_name='Nifty', units=0)
        when = self.ago(10)
        self.entries = {
            'expense': self.spend(sbi, 1240, days=10),
            'income': Income.objects.create(user=user, account=sbi, amount=D('900'), currency='₹', date=when, source='Gift'),
            'transfer': Transfer.objects.create(user=user, from_account=sbi, to_account=self.hdfc, amount=D('50'), date=when),
            'contribution': GoalContribution.objects.create(goal=goal, account=sbi, amount=D('70'), date=when),
            'repayment': LoanRepayment.objects.create(loan=loan, from_account=sbi, amount=D('80'), principal_portion=D('80'), interest_portion=D('0'), date=when),
            'disbursement': LoanDisbursement.objects.create(loan=loan, account=sbi, amount=D('500'), date=when),
            'purchase': CapitalEvent.objects.create(user=user, account=sbi, amount=D('60'), currency='₹', date=when, note='Sofa', subtype='other'),
            'holding': HoldingTransaction.objects.create(holding=holding, kind='BUY', date=when, units=D('2'), price=D('10'), amount=D('20')),
        }
        self.sbi.refresh_from_db()
        account_closing.close(sbi, self.today, correct=True)
        account_closing.close(fund, self.today)

    def fresh(self, name):
        return type(self.entries[name])._base_manager.get(pk=self.entries[name].pk)

    def total(self):
        return list(Account.objects.filter(user=self.user).order_by('pk').values_list('balance', flat=True))

    def test_amount_and_date_cannot_change_and_nothing_can_be_deleted(self):
        before = self.total()
        for name in self.entries:
            for field, value in (('amount', D('1')), ('date', self.ago(2))):
                with self.subTest(name, field=field):
                    entry = self.fresh(name)
                    setattr(entry, field, value)
                    if name == 'repayment' and field == 'amount':
                        entry.principal_portion = value
                    with self.assertRaises((AccountClosed, ValidationError)), transaction.atomic():
                        entry.save()
            with self.subTest(name, field='delete'), self.assertRaises(AccountClosed), transaction.atomic():
                self.fresh(name).delete()
        self.assertEqual(self.total(), before)
        for name in self.entries:
            self.assertEqual((self.fresh(name).amount, self.fresh(name).date), (self.entries[name].amount, self.entries[name].date))
            self.assertFalse(getattr(self.fresh(name), 'is_deleted', False))

    def test_nothing_new_can_be_added(self):
        for make in (lambda: self.spend(self.sbi, 5),
                     lambda: Income.objects.create(user=self.user, account=self.sbi, amount=5, currency='₹', date=self.today, source='x'),
                     lambda: Transfer.objects.create(user=self.user, from_account=self.hdfc, to_account=self.sbi, amount=5, date=self.today)):
            self.sbi.refresh_from_db()
            with self.assertRaises(AccountClosed), transaction.atomic():
                make()

    def test_an_entry_cannot_leave_or_enter(self):
        entry = self.fresh('expense')
        entry.account = self.hdfc
        with self.assertRaises(AccountClosed), transaction.atomic():
            entry.save()
        mine = self.spend(self.hdfc, 5)
        mine.account = Account.objects.get(pk=self.sbi.pk)
        with self.assertRaises(AccountClosed), transaction.atomic():
            mine.save()

    def test_the_words_of_an_entry_can_be_put_right_on_its_page(self):
        before = self.total()
        page = self.client.get(reverse('expense-edit', args=[self.entries['expense'].uuid]))
        self.assertContains(page, 'SBI Savings is closed, so the amount, account and date are locked.')
        # what is locked is not taken from the page, even when something else sends it
        answer = self.client.post(reverse('expense-edit', args=[self.entries['expense'].uuid]), {
            'amount': '1', 'date': self.today.isoformat(), 'account': self.hdfc.pk, 'currency': '$', 'category': 'Bills',
            'description': 'Light bill', 'payment_method': 'Cash'})
        self.assertEqual(answer.status_code, 302, getattr(answer, 'context', None) and answer.context['form'].errors)
        now = self.fresh('expense')
        self.assertEqual((now.description, now.amount, now.date, now.account_id, now.currency), ('Light bill', D('1240'), self.ago(10), self.sbi.pk, '₹'))
        self.assertEqual(self.total(), before)

    def test_an_entry_in_another_currency_is_not_priced_again(self):
        FXRate.objects.create(from_currency='USD', to_currency='INR', rate=D('80'), as_of_date=self.ago(5), source='test')
        shop = self.account('Shop', 9000)
        abroad = Expense.objects.create(user=self.user, account=shop, amount=D('10'), currency='$', date=self.ago(9), category='Travel', description='Taxi')
        abroad.refresh_from_db()
        account_closing.close(shop, self.today, correct=True)
        was = (abroad.exchange_rate, abroad.base_amount)
        cache.clear()
        FXRate.objects.update(rate=D('95'))
        abroad = Expense.objects.get(pk=abroad.pk)
        abroad.description = 'Taxi to the hotel'
        abroad.save()
        abroad.refresh_from_db(), shop.refresh_from_db()
        self.assertEqual(((abroad.exchange_rate, abroad.base_amount), shop.balance, drift(shop)), (was, D('0'), D('0')))
        abroad.category = 'Work'
        with self.assertRaises(AccountClosed), transaction.atomic():
            abroad.save()
        self.assertTrue(self.client.get(reverse('expense-edit', args=[abroad.uuid])).context['form'].fields['category'].disabled)

    def test_every_edit_page_opens_and_saves(self):
        for name, page, extra in (('income', 'income-edit', {'source_type': 'Other', 'description': 'from Ravi'}),
                                  ('transfer', 'transfer-edit', {'description': 'rent share'}),
                                  ('purchase', 'capital-event-edit', {'note': 'Blue sofa'}),
                                  ('contribution', 'goal-contribution-edit', {})):
            with self.subTest(name):
                url, before = reverse(page, args=[self.entries[name].uuid]), self.total()
                self.assertContains(self.client.get(url), 'SBI Savings is closed')
                answer = self.client.post(url, extra)
                self.assertEqual(answer.status_code, 302, answer.context and answer.context['form'].errors)
                self.assertEqual((self.total(), self.fresh(name).amount), (before, self.entries[name].amount))
                for field, value in extra.items():
                    if field == 'source_type':
                        continue
                    self.assertEqual(getattr(self.fresh(name), field), value)

    def test_a_refused_delete_is_explained_and_nothing_goes(self):
        before = self.total()
        for name, page in (('expense', 'expense-delete'), ('income', 'income-delete'), ('transfer', 'transfer-delete'), ('purchase', 'capital-event-delete'),
                           ('contribution', 'goal-contribution-delete'), ('repayment', 'loan-repayment-delete'), ('disbursement', 'loan-disbursement-delete')):
            with self.subTest(name):
                answer = self.client.post(reverse(page, args=[self.entries[name].uuid]), follow=True)
                self.assertEqual(answer.status_code, 200)
                self.assertContains(answer, 'SBI Savings is closed, so its entries are locked.')
        open_one = self.spend(self.hdfc, 1)
        answer = self.client.post(reverse('expense-bulk-delete'), {'expense_ids': [self.entries['expense'].pk, open_one.pk]}, follow=True)
        self.assertContains(answer, 'SBI Savings is closed')
        self.assertTrue(Expense.objects.filter(pk=open_one.pk).exists())
        self.assertEqual(self.total()[2:], before[2:])
        answer = self.client.post(reverse('expense-composer-undo', args=[self.entries['expense'].uuid]), HTTP_ACCEPT='application/json')
        self.assertEqual((answer.status_code, answer.json()['success']), (409, False))

    def test_a_loan_or_goal_paid_from_it_is_not_deleted_by_half(self):
        before = self.total()
        for page, thing in (('loan-delete', self.entries['repayment'].loan), ('goal-delete', self.entries['contribution'].goal)):
            with self.subTest(page):
                self.assertContains(self.client.post(reverse(page, args=[thing.uuid]), follow=True), 'SBI Savings is closed, so its entries are locked.')
                self.assertTrue(type(thing).objects.filter(pk=thing.pk).exists())
        self.assertEqual(self.total(), before)

    def test_the_lists_still_show_and_filter_by_it(self):
        page = self.client.get(reverse('account-list'))
        self.assertContains(page, 'Closed accounts')
        self.assertContains(page, 'Closed on')
        self.assertContains(self.client.get(reverse('account-list') + '?status=inactive'), 'SBI Savings')
        self.assertContains(self.client.get(reverse('expense-list') + f'?account={self.sbi.pk}&time_period=all'), 'Electricity bill')
        self.assertRedirects(self.client.get(reverse('account-edit', args=[self.sbi.uuid])), reverse('account-detail', args=[self.sbi.uuid]))

    def test_reopened_it_all_works_again(self):
        account_closing.reopen(self.sbi)
        entry = self.fresh('expense')
        entry.amount = D('1000')
        entry.save()
        self.fresh('income').delete()
        self.sbi.refresh_from_db()
        self.assertEqual(drift(self.sbi), D('0'))

    def test_an_import_with_entries_in_it_is_not_undone_by_half(self):
        batch = ImportBatch.objects.create(user=self.user)
        ours = self.spend(self.hdfc, 3, import_batch=batch)
        Expense.objects.filter(pk=self.entries['expense'].pk).update(import_batch=batch)
        with self.assertRaises(AccountClosed):
            undo_batch(batch)
        self.assertTrue(Expense.objects.filter(pk=ours.pk).exists())
        account_closing.reopen(self.sbi)
        batch.refresh_from_db()
        self.assertEqual(undo_batch(batch), (2, 0))


class PastNetWorthTests(ClosingCase):
    def test_closing_does_not_change_any_day_before_it(self):
        gold = self.account('Gold', 0, kind='SAVINGS_ACCOUNT')
        Income.objects.create(user=self.user, account=gold, amount=D('2500'), currency='₹', date=self.ago(40), source='x')
        self.spend(self.sbi, 1100, days=20)
        days = (1, 5, 19, 21, 39, 41, 100)
        before = {d: self.net_worth(d) for d in days}
        account_closing.close(gold, self.ago(10), correct=True)
        account_closing.close(self.sbi, self.ago(3), correct=True)
        for d in days:
            gone = (D('2500') if d <= 10 else 0) + (D('4900') if d <= 3 else 0)
            with self.subTest(days_ago=d):
                self.assertEqual(self.net_worth(d), before[d] - gone)

    def test_the_day_it_closes_no_longer_has_it(self):
        account_closing.close(self.sbi, self.ago(3), correct=True)
        self.assertEqual([self.net_worth(d) for d in (4, 3, 2, 0)], [D('56000'), D('50000'), D('50000'), D('50000')])

    def test_money_moved_out_is_counted_once_on_every_day(self):
        account_closing.close(self.sbi, self.ago(3), move_to=self.hdfc)
        self.assertEqual({self.net_worth(d) for d in (0, 2, 3, 4, 30)}, {D('56000')})

    def test_the_chart_follows(self):
        from expenses.analytics.networth import net_worth_points
        account_closing.close(self.sbi, self.ago(3), correct=True)
        points = net_worth_points(self.user, [self.ago(10), self.ago(1), self.today], self.today)
        self.assertEqual([p.total for p in points], [D('56000'), D('50000'), D('50000')])
        self.assertEqual([self.sbi.pk in p.accounts for p in points], [True, False, False])

    def test_a_closed_loan_account_leaves_what_is_owed(self):
        loan = Loan.objects.create(user=self.user, name='Car', initial_principal=D('50000'), duration_months=12, start_date=self.ago(90), currency='₹')
        account = self.account('Car loan', 0, kind='VEHICLE_LOAN', linked_loan=loan)
        before = {d: self.net_worth(d) for d in (0, 2, 30)}
        account_closing.close(account, self.ago(3))
        self.assertEqual({d: self.net_worth(d) for d in (0, 2, 30)}, before)


class DatingOldClosedAccountsTests(ClosingCase):
    def test_accounts_removed_earlier_get_the_day_of_their_last_entry(self):
        self.spend(self.sbi, 10, days=30)
        self.spend(self.sbi, 10, days=12)
        empty, soon = self.account('Never used'), self.account('Ahead')
        Expense.objects.create(user=self.user, account=soon, amount=1, currency='₹', date=self.today + timedelta(days=9), category='x', description='x')
        Account.objects.filter(pk__in=(self.sbi.pk, empty.pk, soon.pk)).update(is_active=False)
        importlib.import_module('expenses.migrations.0175_date_closed_accounts').date_them(apps, None)
        self.assertEqual({a.name: a.closed_on for a in Account.objects.filter(user=self.user)},
                         {'HDFC Savings': None, 'SBI Savings': self.ago(12), 'Never used': None, 'Ahead': self.today})

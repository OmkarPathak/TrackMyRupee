"""Which way each kind of big purchase moves its account.

A gift you were given brings money IN; every other kind (a purchase, a down payment, a prepayment, a medical bill, a
gift you gave, an investment lump sum, anything else) takes money OUT. The account's stored balance, the ledger and every
screen that reads either must agree, through create, edit, move, delete and a change of kind.
"""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from expenses.capital_kinds import CAPITAL_INFLOW_SUBTYPES, capital_account_sign
from expenses.ledger_read_service import LedgerReadService
from expenses.models import CapitalEvent, JournalEntry
from expenses.reconciliation import current_balance
from expenses.tests.test_ledger_invariant import DAY, InvariantBase

D = Decimal
ALL_KINDS = [value for value, _label in CapitalEvent.SUBTYPE_CHOICES]
OUT_KINDS = [k for k in ALL_KINDS if k not in CAPITAL_INFLOW_SUBTYPES]


class DirectionRuleTests(TestCase):
    def test_only_a_gift_received_brings_money_in(self):
        self.assertEqual(CAPITAL_INFLOW_SUBTYPES, ('gift_received',))
        self.assertEqual({k: capital_account_sign(k) for k in ALL_KINDS},
                         {k: (1 if k == 'gift_received' else -1) for k in ALL_KINDS})

    def test_the_model_says_the_same(self):
        self.assertEqual(CapitalEvent(subtype='gift_received').account_sign, 1)
        self.assertEqual(CapitalEvent(subtype='gift_given').account_sign, -1)


class AccountMovesTests(InvariantBase):
    """Every kind, with and without 'include in cash flow / net worth', keeps stored balance and ledger together."""

    def event(self, subtype, amount='1000', **extra):
        return CapitalEvent.objects.create(user=self.user, account=self.bank, date=DAY, amount=D(amount),
                                           subtype=subtype, **extra)

    def balance(self):
        self.bank.refresh_from_db()
        return self.bank.balance

    def shown(self):
        """What the app shows: the ledger's figure."""
        return current_balance(self.bank)

    def test_every_kind_moves_the_balance_the_right_way_and_the_ledger_agrees(self):
        for kind in ALL_KINDS:
            with self.subTest(kind=kind):
                before = self.balance()
                self.event(kind, '1000')
                expected = before + (D('1000') if kind == 'gift_received' else D('-1000'))
                self.assertEqual(self.balance(), expected)
                self.assertEqual(self.shown(), expected)
                self.assertInStep()

    def test_a_kind_left_out_of_net_worth_never_moves_the_account_or_the_ledger(self):
        for kind in ALL_KINDS:
            with self.subTest(kind=kind):
                before = self.balance()
                self.event(kind, '777', include_in_net_worth=False)
                self.assertEqual(self.balance(), before)
                self.assertEqual(self.shown(), before)
                self.assertInStep()

    def test_edit_amount_move_account_and_delete_each_kind(self):
        for kind in ALL_KINDS:
            with self.subTest(kind=kind):
                start = self.balance()
                sign = 1 if kind == 'gift_received' else -1
                e = self.event(kind, '1000')
                e.amount = D('1500')
                e.save()
                self.assertEqual(self.balance(), start + sign * D('1500'))
                self.assertInStep()
                e.account = self.cash
                e.save()
                self.assertEqual(self.balance(), start)
                self.assertInStep()
                e.account = self.bank
                e.save()
                self.assertEqual(self.balance(), start + sign * D('1500'))
                self.assertInStep()
                e.delete()
                self.assertEqual(self.balance(), start)
                self.assertEqual(self.shown(), start)
                self.assertInStep()

    def test_changing_the_kind_flips_the_effect_and_the_ledger_follows(self):
        start = self.balance()
        e = self.event('large_purchase', '1000')
        self.assertEqual(self.balance(), start - 1000)
        e.subtype = 'gift_received'
        e.save()
        self.assertEqual(self.balance(), start + 1000)
        self.assertEqual(self.shown(), start + 1000)
        self.assertInStep()
        e.subtype = 'gift_given'
        e.save()
        self.assertEqual(self.balance(), start - 1000)
        self.assertEqual(self.shown(), start - 1000)
        self.assertInStep()
        e.delete()
        self.assertEqual(self.balance(), start)
        self.assertInStep()

    def test_turning_include_in_net_worth_on_and_off_keeps_the_two_together(self):
        for kind in ('gift_received', 'large_purchase'):
            with self.subTest(kind=kind):
                start = self.balance()
                e = self.event(kind, '600', include_in_net_worth=False)
                e.include_in_net_worth = True
                e.save()
                self.assertInStep()
                e.include_in_net_worth = False
                e.save()
                self.assertEqual(self.balance(), start)
                self.assertEqual(self.shown(), start)
                self.assertInStep()
                e.delete()
                self.assertInStep()

    def test_a_gift_received_is_filed_on_an_income_ledger_and_the_rest_on_expense_ones(self):
        gift = self.event('gift_received')
        spent = self.event('gift_given')
        kinds = {}
        for event in (gift, spent):
            entry = JournalEntry.objects.filter(source_type='CAPITAL_EVENT', source_id=event.pk).first()
            kinds[event.subtype] = {ln.ledger_account.account_type for ln in entry.lines.all() if not ln.account_ref_id}
        self.assertEqual(kinds, {'gift_received': {'INCOME'}, 'gift_given': {'EXPENSE'}})

    def test_a_foreign_currency_gift_is_undone_at_the_amount_it_added(self):
        start = self.balance()
        e = CapitalEvent.objects.create(user=self.user, account=self.bank, date=DAY, amount=D('100'),
                                        currency='$', subtype='gift_received')
        added = self.balance() - start
        self.assertGreater(added, 0)
        self.assertInStep()
        e.delete()
        self.assertEqual(self.balance(), start)
        self.assertInStep()


class ReadersAgreeTests(InvariantBase):
    """Everything that reads the balance or the spending sees a gift received as money in, and not as spending."""

    def make(self, subtype, amount='1000', **extra):
        return CapitalEvent.objects.create(user=self.user, account=self.bank, date=DAY, amount=D(amount), subtype=subtype,
                                           exclude_from_averages=extra.pop('exclude_from_averages', False), **extra)

    def test_the_account_page_adds_a_gift_and_takes_off_the_rest(self):
        self.make('gift_received', '1000')
        self.make('gift_given', '400')
        response = self.client.get(reverse('account-detail', args=[self.bank.pk]))
        self.assertEqual(response.status_code, 200)
        by_kind = {i.subtype: i for i in response.context['page_obj'] if getattr(i, 'transaction_type', '') == 'CAPITAL_EVENT'}
        self.assertTrue(by_kind['gift_received'].row_is_inflow)
        self.assertFalse(by_kind['gift_given'].row_is_inflow)
        self.assertEqual(by_kind['gift_received'].row_badge_variant, 'success')
        # (the figure at the top is what the filtered rows add up to: the seed income, +1000, -400)
        self.assertEqual(response.context['filtered_net_total'], D('100000') + 1000 - 400)

    def test_the_balance_history_chart_steps_up_for_a_gift(self):
        from expenses.views.accounts import AccountDetailView
        self.make('gift_received', '1000')
        view = AccountDetailView()
        rows = view.get_all_transactions(self.bank, self.user)
        self.assertIn(D('1000.00'), [r['net_amount'] for r in rows])

    def test_the_balance_on_an_earlier_day_does_not_count_a_later_gift_the_wrong_way(self):
        from datetime import timedelta
        e = self.make('gift_received', '1000')
        e.date = DAY + timedelta(days=5)
        e.save()
        self.bank.refresh_from_db()
        now = current_balance(self.bank)
        from expenses.reconciliation import balance_as_of
        self.assertEqual(balance_as_of(self.bank, DAY), now - 1000)
        gone = self.make('gift_given', '300')
        gone.date = DAY + timedelta(days=6)
        gone.save()
        self.assertEqual(balance_as_of(self.bank, DAY), current_balance(self.bank) + 300 - 1000)
        balances = LedgerReadService._roll_back_balances([self.bank], {self.bank.id: current_balance(self.bank)}, DAY)
        self.assertEqual(balances[self.bank.id], current_balance(self.bank) + 300 - 1000)

    def test_a_later_foreign_currency_gift_is_rolled_back_the_right_way_too(self):
        from datetime import timedelta
        start = current_balance(self.bank)
        gift = CapitalEvent.objects.create(user=self.user, account=self.bank, date=DAY + timedelta(days=3), amount=D('50'),
                                           currency='$', subtype='gift_received')
        added = current_balance(self.bank) - start
        self.assertGreater(added, 0)
        rolled = LedgerReadService._roll_back_balances([self.bank], {self.bank.id: current_balance(self.bank)}, DAY)
        self.assertEqual(rolled[self.bank.id], start)
        self.assertTrue(gift.pk)

    def test_the_list_of_all_transactions_shows_a_plus_for_a_gift_and_a_minus_for_the_rest(self):
        import re
        from django.utils import timezone
        for kind, amount in (('gift_received', '1234'), ('gift_given', '4321')):
            e = self.make(kind, amount)
            CapitalEvent.objects.filter(pk=e.pk).update(date=timezone.localdate())      # (the list opens on the current month)
        html = self.client.get(reverse('all-transactions'), HTTP_HX_REQUEST='true').content.decode()
        # each amount cell (the desktop table): the sign sits just before the currency and figure
        cells = re.findall(r'signed-amount">\s*(\+|&minus;|)\s*₹\s*([^<\s]+)', html)
        gift = next((sign for sign, figure in cells if figure.startswith(('1.2', '1,23', '1234'))), None)
        spent = next((sign for sign, figure in cells if figure.startswith(('4.3', '4,32', '4321'))), None)
        self.assertEqual((gift, spent), ('+', '&minus;'), cells)

    def test_a_gift_received_is_not_spending_anywhere_even_when_counted_in_averages(self):
        from expenses.savings import counted_capital_total, period_totals
        from expenses.models import Expense, Income, LoanRepayment
        self.make('gift_received', '5000', exclude_from_averages=False)
        self.make('large_purchase', '700', exclude_from_averages=False)
        qs = CapitalEvent.objects.filter(user=self.user)
        self.assertEqual(counted_capital_total(qs), D('700'))
        totals = period_totals(Income.objects.none(), Expense.objects.none(), LoanRepayment.objects.none(), qs)
        self.assertEqual(totals['capital'], D('700'))

    def test_a_gift_received_stays_out_of_the_budget_figures(self):
        from expenses.budgets import monthly_spend_by_category
        self.make('gift_received', '5000', exclude_from_budget=False)
        self.make('large_purchase', '700', exclude_from_budget=False)
        by_category, total = monthly_spend_by_category(self.user, DAY.year, DAY.month)
        self.assertEqual(total, D('700'))
        self.assertNotIn('Gift Received', by_category)

    def test_the_calendar_does_not_count_a_gift_as_spending_and_shows_it_as_money_in(self):
        from expenses.calendar_data import build_month, day_detail
        self.make('gift_received', '5000')
        self.make('large_purchase', '700')
        weeks = build_month(self.user, DAY.year, DAY.month, DAY)
        cell = next(c for week in weeks for c in week if c and c['date'] == DAY)
        self.assertEqual(cell['expense'], D('700'))
        detail = day_detail(self.user, DAY, DAY)
        flows = {i['title']: i['flow'] for i in detail['items'] if i['kind'] == 'capital'}
        self.assertEqual(sorted(flows.values()), ['in', 'out'])

    def test_a_gift_received_cannot_be_paid_back_or_turned_into_an_expense(self):
        from expenses.forms import IncomeForm
        from expenses.refund_targets import search_refund_targets
        gift = self.make('gift_received', '5000')
        spent = self.make('large_purchase', '700')
        found = {(r['kind'], r['id']) for r in search_refund_targets(self.user, '')}
        self.assertIn(('event', spent.pk), found)
        self.assertNotIn(('event', gift.pk), found)
        self.assertEqual(set(IncomeForm(user=self.user).fields['refund_for_capital_event'].queryset), {spent})
        self.bank.refresh_from_db()
        before = self.bank.balance
        response = self.client.post(reverse('capital-event-convert', args=[gift.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(CapitalEvent.objects.filter(pk=gift.pk).exists())     # still there: not turned into spending
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, before)


class RepairTests(InvariantBase):
    """The one-off repair for entries saved before the rule was fixed (built by hand the way the old code saved them)."""

    def run_repair(self):
        from expenses.capital_event_repair import repair
        from expenses.models import Account, JournalEntry, JournalLine, LedgerAccount
        return repair(CapitalEvent, Account, JournalEntry, JournalLine, LedgerAccount)

    def old_style(self, subtype, **extra):
        """An event saved the way the old code did: every kind taken out of the account, whatever its subtype said."""
        e = CapitalEvent.objects.create(user=self.user, account=self.bank, date=DAY, amount=D('1000'),
                                        subtype='large_purchase', **extra)
        CapitalEvent.objects.filter(pk=e.pk).update(subtype=subtype)
        return e

    def test_a_gift_saved_the_old_way_is_put_right_in_the_stored_balance_and_the_ledger(self):
        self.old_style('gift_received')
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, D('99000.00'))               # the old, wrong figure
        self.assertEqual(self.run_repair(), 1)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, D('101000.00'))
        self.assertEqual(current_balance(self.bank), D('101000.00'))
        self.assertInStep()

    def test_the_repair_is_a_no_op_the_second_time(self):
        self.old_style('gift_received')
        self.run_repair()
        self.assertEqual(self.run_repair(), 0)
        self.assertEqual(current_balance(self.bank), D('101000.00'))
        self.assertInStep()

    def test_a_repaired_gift_can_be_edited_and_deleted_like_any_other(self):
        e = self.old_style('gift_received')
        self.run_repair()
        e = CapitalEvent.objects.get(pk=e.pk)
        e.amount = D('1500')
        e.save()
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, D('101500.00'))
        self.assertEqual(current_balance(self.bank), D('101500.00'))
        self.assertInStep()
        e.delete()
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, D('100000.00'))
        self.assertEqual(current_balance(self.bank), D('100000.00'))
        self.assertInStep()

    def test_a_purchase_left_out_of_net_worth_that_the_old_code_still_posted_is_taken_off_the_ledger(self):
        e = CapitalEvent.objects.create(user=self.user, account=self.bank, date=DAY, amount=D('800'), subtype='large_purchase')
        CapitalEvent.objects.filter(pk=e.pk).update(include_in_net_worth=False)       # (what the old code did on a later save)
        type(self.bank).objects.filter(pk=self.bank.pk).update(balance=D('100000.00'))  # the stored balance never held it
        self.assertEqual(current_balance(self.bank), D('99200.00'))                  # but the ledger did
        self.assertEqual(self.run_repair(), 1)
        self.assertEqual(current_balance(self.bank), D('100000.00'))
        self.assertInStep()
        self.assertEqual(self.run_repair(), 0)

    def test_the_other_kinds_and_events_already_right_are_left_alone(self):
        for kind in OUT_KINDS:
            CapitalEvent.objects.create(user=self.user, account=self.bank, date=DAY, amount=D('100'), subtype=kind)
        CapitalEvent.objects.create(user=self.user, account=self.bank, date=DAY, amount=D('250'), subtype='gift_received')
        before = current_balance(self.bank)
        self.assertEqual(self.run_repair(), 0)
        self.assertEqual(current_balance(self.bank), before)
        self.assertInStep()

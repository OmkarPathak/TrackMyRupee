"""Follow-ups to the phone lists: totals that agree, one note per category, and buttons with names."""
from datetime import timedelta
from decimal import Decimal as D

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.dashboard_simple import month_totals
from expenses.insights import engine
from expenses.insights.types import Insight, Kind, Module, Surface, Tone
from expenses.models import Holding, HoldingTransaction, InsightState, Loan, LoanRepayment, RecurringTransaction, Transfer

from .test_transactions_phone import Base


class TotalTests(Base):
    def test_the_count_on_a_computer_is_the_number_of_rows(self):
        self.expense()
        fund = self.account('Stocks')
        holding = Holding.objects.create(account=fund, instrument_name='Infosys')
        HoldingTransaction.objects.create(holding=holding, kind='BUY', date=self.today, units=D('2'), price=D('100'), amount=D('200'))
        context = self.client.get(reverse('all-transactions'), {'time_period': 'all'}).context
        self.assertEqual(context['filtered_count'], context['page_obj'].paginator.count)
        self.assertEqual(context['phone']['other_count'], 1)
        filtered = self.client.get(reverse('all-transactions'), {'time_period': 'all', 'type': 'EXPENSE'}).context
        self.assertEqual((filtered['phone']['other_count'], filtered['filtered_count']), (0, 1))      # only what the list shows

    def test_loan_interest_is_named_so_the_spent_figure_adds_up(self):
        self.expense()
        loan = Loan.objects.create(user=self.user, name='Car', initial_principal=D('10000'), duration_months=10,
                                   start_date=self.today)
        LoanRepayment.objects.create(loan=loan, from_account=self.bank, date=self.today, amount=D('1000'), base_amount=D('1000'),
                                     principal_portion=D('900'), interest_portion=D('100'))
        totals = month_totals(self.user, self.today.replace(day=1), self.today)
        self.assertEqual(totals['loans'], D('100'))
        self.assertEqual(totals['spent'], D('649') + totals['loans'] + totals['big_purchases'])


class AccountPageTests(Base):
    def page(self, **query):
        return self.client.get(reverse('account-detail', args=[self.bank.uuid]), query).content.decode()

    def test_a_phone_has_the_round_buttons_and_add_again(self):
        e = self.expense()
        t = Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.cash, amount=D('10'), date=self.today)
        html = self.page()
        for wanted in ('data-tx-search', 'data-tx-filter', 'data-tx-period', f'?again={e.uuid}', f'?again={t.uuid}'):
            self.assertIn(wanted, html)
        self.assertNotIn('class="tx-searching"', html)
        self.assertIn('id="account-detail-shell" class="tx-searching"', self.page(search='Dinner'))

    def test_the_page_buttons_have_names(self):
        for n in range(30):
            self.expense(description=f'Lunch {n}')
        self.assertIn('aria-label="Next"', self.page())


class OneNotePerCategoryTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        cache.clear()
        self.user = User.objects.create_user('notes', password='pw')
        self.end = timezone.localdate() + timedelta(days=9)

    def store(self, rule, key, **extra):
        insight = Insight(rule_id=rule, module=Module.EXPENSES, kind=Kind.PATTERN, tone=Tone.CALM, priority=45, title=key, message='Calm.',
                          dedupe_key=key, valid_until=self.end, surfaces=frozenset({Surface.MODULE}))
        return InsightState.objects.create(user=self.user, rule_id=rule, dedupe_key=key, payload=insight.to_payload(), priority=45,
                                           valid_until=self.end, **extra)

    def shown(self):
        return {row.dedupe_key for _i, row in engine.candidates(self.user, Surface.MODULE)}

    def test_the_same_category_is_mentioned_once(self):
        self.store('expenses.category_above_usual', 'Dining Out:2026-12')
        self.store('expenses.category_change', 'up:Dining Out:2026-12')
        self.store('expenses.category_change', 'down:Travel:2026-12')
        self.assertEqual(self.shown(), {'Dining Out:2026-12', 'down:Travel:2026-12'})

    def test_closing_it_does_not_bring_the_other(self):
        self.store('expenses.category_above_usual', 'Dining Out:2026-12', dismissed_at=timezone.now())
        self.store('expenses.category_change', 'up:Dining Out:2026-12')
        self.assertEqual(self.shown(), set())

    def test_another_category_keeps_its_note(self):
        self.store('expenses.category_above_usual', 'Dining Out:2026-12')
        self.store('expenses.category_change', 'up:Travel:2026-12')
        self.assertEqual(len(self.shown()), 2)


class DemoDataTests(TestCase):
    def test_the_demo_uses_a_frequency_the_app_knows(self):
        from pathlib import Path

        from expenses import demo_seed_extras
        self.assertNotIn('ANNUALLY', Path(demo_seed_extras.__file__).read_text())
        self.assertIn('YEARLY', dict(RecurringTransaction.FREQUENCY_CHOICES))

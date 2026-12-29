"""Figures worked out by hand for the places a full walk through the app found wrong: schedules that wait for money,
interest-only loans, retirement schemes, the next EMI, loans paid out in stages, Analytics, the dashboard's filters and
net worth card, and the guided setups. Each expected number is written out here, not taken from the app's own maths."""
import uuid
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from freezegun import freeze_time

from expenses.account_valuation import holdings_cash_summary
from expenses.analytics.networth import net_worth_points
from expenses.flows.registry import FlowRegistry
from expenses.ledger_read_service import LedgerReadService
from expenses.ledger_service import LedgerPostingService
from expenses.models import (
    Account,
    CapitalEvent,
    Expense,
    Holding,
    HoldingTransaction,
    Income,
    JournalLine,
    Loan,
    LoanDisbursement,
    LoanInterestRate,
    LoanRepayment,
    NetWorthSnapshot,
    RecurringTransaction,
    Transfer,
    UserProfile,
)
from expenses.services import LoanService
from expenses.views.mixins import process_user_recurring_transactions

D = Decimal
NOW = '2026-12-28 12:00:00'
TODAY = date(2026, 12, 28)


@override_settings(LEDGER_WRITE_ENABLED=True)          # (as in the live app; tests leave it off)
class Base(TestCase):
    def setUp(self):
        clock = freeze_time(NOW)
        clock.start()
        self.addCleanup(clock.stop)
        cache.clear()
        self.user = User.objects.create_user('byhand', 'byhand@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', has_seen_tutorial=True, dashboard_view='DETAILED')
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        Account.objects.filter(user=self.user).delete()
        self.bank = self.account('Bank', 'SAVINGS_ACCOUNT', '500000')

    def account(self, name, kind, balance='0', **more):
        return Account.objects.create(user=self.user, name=name, account_type=kind, balance=D(balance), currency='₹', **more)

    def balance(self, account):
        return LedgerReadService.get_account_balance(Account.objects.get(pk=account.pk))

    def net_worth(self, as_of=None):
        return LedgerReadService.get_net_worth(User.objects.get(pk=self.user.pk), as_of=as_of)[0]

    def run_schedules(self):
        process_user_recurring_transactions(User.objects.get(pk=self.user.pk), force=True)

    def schedule(self, **more):
        values = dict(user=self.user, currency='₹', frequency='MONTHLY', description='Plan')
        return RecurringTransaction.objects.create(**{**values, **more})

    def loan(self, amount, rate, months, start, **more):
        loan = Loan.objects.create(user=self.user, name='Loan', initial_principal=D(amount), duration_months=months,
                                   start_date=start, currency='₹', **more)
        LoanInterestRate.objects.create(loan=loan, interest_rate=D(rate), effective_date=start)
        return loan

    def setup_flow(self, key, **data):
        flow = FlowRegistry.get(key)
        form = flow.form_class(data, user=self.user)
        self.assertTrue(form.is_valid(), dict(form.errors))
        return flow.commit(self.user, form.cleaned_data, uuid.uuid4()).created

    def page(self, name, query=''):
        cache.clear()
        response = self.client.get(reverse(name) + query, follow=True)
        self.assertEqual(response.status_code, 200)
        return response


class WaitingTransferTests(Base):
    """A SIP of 10,000 on the 5th, from an account that had 2,000 in October and got 50,000 today."""

    def setUp(self):
        super().setUp()
        self.poor = self.account('Poor', 'SAVINGS_ACCOUNT', '2000')
        self.fund = self.account('Fund', 'MUTUAL_FUND')
        self.sip = self.schedule(transaction_type='TRANSFER', amount=D('10000'), from_account=self.poor, to_account=self.fund,
                                 start_date=date(2026, 10, 5))

    def made(self):
        return list(Transfer.objects.filter(recurring_schedule=self.sip).order_by('id').values_list('date', flat=True))

    def pay_in(self, amount):
        Income.objects.create(user=self.user, account=self.poor, date=TODAY, amount=D(amount), base_amount=D(amount),
                              source='Salary', source_type='Salary', currency='₹')

    def run_now(self):
        response = self.client.post(reverse('recurring-run-now', args=[self.sip.pk]))
        return ' '.join(str(m) for m in get_messages(response.wsgi_request))

    def test_it_waits_and_goes_on_once_the_money_is_there(self):
        self.run_schedules()
        self.assertEqual(self.made(), [])
        self.pay_in('50000')
        self.run_schedules()
        self.assertEqual(self.made(), [TODAY] * 3)              # October, November and December, on the day they could be made
        self.assertEqual(self.balance(self.poor), D('22000.00'))
        self.sip.refresh_from_db()
        self.assertEqual((self.sip.is_active, self.sip.next_due_date), (True, date(2027, 1, 5)))

    def test_only_as_many_as_the_money_allows(self):
        self.pay_in('10000')                                    # 12,000: one instalment
        self.run_schedules()
        self.assertEqual((self.made(), self.balance(self.poor)), ([TODAY], D('2000.00')))
        self.run_schedules()
        self.assertEqual(self.made(), [TODAY])

    def test_a_late_one_is_not_taken_for_the_one_due_that_day(self):
        self.sip.delete()
        self.sip = self.schedule(transaction_type='TRANSFER', amount=D('10000'), from_account=self.poor, to_account=self.fund,
                                 start_date=date(2026, 10, 28))
        self.pay_in('9000')                                     # 11,000: October's, made today, the day December's is due
        self.run_schedules()
        self.assertEqual(self.made(), [TODAY])
        self.pay_in('30000')
        self.run_schedules()
        self.assertEqual((self.made(), self.balance(self.poor)), ([TODAY] * 3, D('11000.00')))
        self.assertEqual(list(Transfer.objects.filter(recurring_schedule=self.sip).order_by('id').values_list('scheduled_for', flat=True)),
                         [date(2026, 10, 28), date(2026, 11, 28), None])
        self.run_now()
        self.run_schedules()
        self.assertEqual(len(self.made()), 3)

    def test_run_now_says_it_is_waiting_and_never_pays_twice(self):
        message = self.run_now()
        self.assertIn('Poor does not have enough money', message)
        self.assertNotIn('already exists', message)
        self.pay_in('50000')
        self.assertIn('Done', self.run_now())
        self.assertIn('already exists', self.run_now())
        self.assertEqual(len(self.made()), 3)

    def test_a_transfer_the_account_could_pay_keeps_its_own_date(self):
        rich = self.schedule(transaction_type='TRANSFER', amount=D('1000'), from_account=self.bank, to_account=self.fund,
                             start_date=date(2026, 11, 5), description='Other')
        self.run_schedules()
        self.assertEqual(list(Transfer.objects.filter(recurring_schedule=rich).order_by('date').values_list('date', flat=True)),
                         [date(2026, 11, 5), date(2026, 12, 5)])


class InterestOnlyLoanTests(Base):
    def test_each_month_posts_the_interest_and_leaves_the_principal(self):
        for kind in ('INTEREST_ONLY', 'BULLET'):
            loan = self.loan('120000', '12', 12, date(2026, 9, 10), repayment_type=kind)
            rt = self.schedule(transaction_type='LOAN', amount=D('1200'), account=self.bank, loan=loan, start_date=date(2026, 9, 10),
                               description=kind)
            self.run_schedules()
            rows = list(LoanRepayment.objects.filter(loan=loan).values_list('interest_portion', 'principal_portion'))
            self.assertEqual(rows, [(D('1200.00'), D('0.00'))] * 4, kind)       # 10 Sep, Oct, Nov and Dec at 1% a month
            rt.refresh_from_db()
            self.assertTrue(rt.is_active)
            self.assertEqual(Loan.objects.get(pk=loan.pk).remaining_principal, D('120000.00'))

    def test_paying_more_than_the_interest_still_pays_principal(self):
        loan = self.loan('120000', '12', 12, date(2026, 12, 10), repayment_type='INTEREST_ONLY')
        self.schedule(transaction_type='LOAN', amount=D('5000'), account=self.bank, loan=loan, start_date=date(2026, 12, 10))
        self.run_schedules()
        row = LoanRepayment.objects.get(loan=loan)
        self.assertEqual((row.interest_portion, row.principal_portion), (D('1200.00'), D('3800.00')))

    def test_an_emi_that_does_not_cover_the_interest_still_stops(self):
        loan = self.loan('120000', '12', 12, date(2026, 12, 10))
        rt = self.schedule(transaction_type='LOAN', amount=D('1000'), account=self.bank, loan=loan, start_date=date(2026, 12, 10))
        self.run_schedules()
        rt.refresh_from_db()
        self.assertFalse(rt.is_active or LoanRepayment.objects.filter(loan=loan).exists())


class RetirementSchemeTests(Base):
    START = '2024-12-28'          # two years ago to the day: contributions on 28 Dec 2024, 2025 and 2026

    def setup_scheme(self, opening):
        made = self.setup_flow('ppfepfnps', scheme_type='PPF', name='PPF', annual_amount='50000', from_account=self.bank.pk,
                               deposit_principal=opening, deposit_rate='7.1', deposit_start_date=self.START,
                               deposit_compounding='ANNUAL', create_historical_entries='on', show_accrued_balance='on')
        self.run_schedules()
        return next(a for a in made if isinstance(a, Account))

    @staticmethod
    def grown(amount, days):
        return float(amount) * 1.071 ** (days / 365.25)

    def value(self, account):
        return float(self.net_worth()) - float(self.balance(self.bank))

    def test_the_first_contribution_comes_on_top_of_the_opening_amount(self):
        account = self.setup_scheme('100000')
        self.assertEqual(self.balance(self.bank), D('350000.00'))
        self.assertAlmostEqual(self.value(account), self.grown(150000, 730) + self.grown(50000, 365) + 50000, delta=20)

    def test_a_scheme_opened_with_nothing_earns_interest(self):
        account = self.setup_scheme('0')
        self.assertAlmostEqual(self.value(account), self.grown(50000, 730) + self.grown(50000, 365) + 50000, delta=20)

    def test_an_opening_amount_that_is_the_first_contribution_counts_once(self):
        account = self.setup_scheme('50000')
        self.assertAlmostEqual(self.value(account), self.grown(50000, 730) + self.grown(50000, 365) + 50000, delta=20)

    def test_money_moved_in_by_hand_on_the_first_day_is_the_opening_amount(self):
        account = self.account('PPF 2', 'PPF', deposit_principal=D('100000'), deposit_rate=D('7.1'),
                               deposit_start_date=date(2025, 12, 28), deposit_compounding='ANNUAL', show_accrued_balance=True)
        Transfer.objects.create(user=self.user, date=date(2025, 12, 28), amount=D('100000'), from_account=self.bank, to_account=account)
        self.assertAlmostEqual(self.value(account), self.grown(100000, 365), delta=20)

    def test_money_taken_out_of_a_scheme_opened_with_nothing_is_gone(self):
        account = self.account('PPF 3', 'PPF', deposit_principal=D('0'), deposit_rate=D('7.1'),
                               deposit_start_date=date(2025, 12, 28), deposit_compounding='ANNUAL', show_accrued_balance=True)
        Transfer.objects.create(user=self.user, date=date(2025, 12, 28), amount=D('100000'), from_account=self.bank, to_account=account)
        Transfer.objects.create(user=self.user, date=TODAY, amount=D('40000'), from_account=account, to_account=self.bank)
        self.assertAlmostEqual(self.value(account), self.grown(100000, 365) - 40000, delta=20)


class NextEmiTests(Base):
    """2,40,000 at 12% over 24 months: the EMI is 11,297.63."""
    EMI = D('11297.63')

    def loan_with_schedule(self, first):
        loan = self.loan('240000', '12', 24, date(2026, 1, 5))
        self.schedule(transaction_type='LOAN', amount=self.EMI, account=self.bank, loan=loan, start_date=first)
        self.run_schedules()
        return Loan.objects.get(pk=loan.pk)

    def rows(self, loan):
        return LoanService.generate_amortization_schedule(Loan.objects.get(pk=loan.pk))

    def test_first_emi_on_the_day_the_loan_starts(self):
        rows = self.rows(self.loan_with_schedule(date(2026, 1, 5)))         # 12 paid, 5 Jan to 5 Dec
        self.assertEqual((len(rows), rows[0]['date'], rows[-1]['date']), (12, date(2027, 1, 5), date(2027, 12, 5)))
        self.assertAlmostEqual(rows[0]['emi'], float(self.EMI), delta=0.05)

    def test_first_emi_a_month_after_the_loan_starts(self):
        rows = self.rows(self.loan_with_schedule(date(2026, 2, 5)))         # 11 paid, 5 Feb to 5 Dec
        self.assertEqual((len(rows), rows[0]['date'], rows[-1]['date']), (13, date(2027, 1, 5), date(2028, 1, 5)))
        self.assertAlmostEqual(rows[0]['emi'], float(self.EMI), delta=0.05)

    def test_first_emi_on_another_day_of_the_month(self):
        rows = self.rows(self.loan_with_schedule(date(2026, 2, 20)))
        self.assertEqual((len(rows), rows[0]['date']), (13, date(2027, 1, 20)))

    def test_without_a_schedule_it_is_a_month_after_the_loan_starts(self):
        rows = self.rows(self.loan('240000', '12', 24, date(2026, 12, 28)))
        self.assertEqual((len(rows), rows[0]['date']), (24, date(2027, 1, 28)))

    def test_a_schedule_begun_part_way_only_gives_the_day(self):
        loan = self.loan('240000', '12', 24, date(2026, 1, 5))
        self.schedule(transaction_type='LOAN', amount=self.EMI, account=self.bank, loan=loan, start_date=date(2027, 1, 5))
        self.assertEqual((len(self.rows(loan)), self.rows(loan)[0]['date']), (13, date(2027, 1, 5)))

    def test_an_emi_paid_early_is_not_asked_for_again(self):
        loan = self.loan_with_schedule(date(2026, 1, 5))
        rt = RecurringTransaction.objects.get(loan=loan)
        self.client.post(reverse('recurring-run-now', args=[rt.pk]), {'mode': 'early'})
        self.assertEqual((len(self.rows(loan)), self.rows(loan)[0]['date']), (11, date(2027, 2, 5)))

    def test_a_schedule_made_with_todays_payment_counts_that_payment(self):
        loan = self.loan('240000', '12', 24, date(2026, 11, 28))
        self.client.post(reverse('loan-repayment-create', args=[loan.uuid]), {
            'from_account': self.bank.pk, 'amount': self.EMI, 'date': '2026-12-28', 'add_to_recurring': 'on', 'recurring_frequency': 'MONTHLY'})
        self.assertEqual(LoanRepayment.objects.filter(loan=loan).count(), 1)
        rows = self.rows(loan)
        self.assertEqual((len(rows), rows[0]['date']), (23, date(2027, 1, 28)))

    def test_lowering_the_emi_spreads_it_over_the_months_really_left(self):
        loan = self.loan_with_schedule(date(2026, 1, 5))
        owed = float(loan.remaining_principal)
        event = CapitalEvent(user=self.user, amount=D('20000'), date=TODAY, subtype='loan_prepayment', linked_loan=loan,
                             account=self.bank, currency='₹', prepay_effect='emi')
        event.save()
        plan = LoanService.apply_prepayment_effect(event)
        power = 1.01 ** 12
        self.assertAlmostEqual(float(plan['new_emi']), (owed - 20000) * 0.01 * power / (power - 1), delta=0.02)


class StagedLoanTests(Base):
    """30 lakh sanctioned, 10 lakh paid out so far."""

    def setUp(self):
        super().setUp()
        self.staged = self.loan('3000000', '9', 240, date(2026, 11, 1), pre_emi_enabled=True, emi_start_date=date(2027, 6, 5),
                                pre_emi_day=5)
        self.receive('1000000', date(2026, 11, 1))

    def receive(self, amount, on):
        return LoanDisbursement.objects.create(loan=self.staged, account=self.bank, amount=D(amount), date=on)

    def owed(self):
        return Loan.objects.get(pk=self.staged.pk).remaining_principal

    def test_receiving_the_money_leaves_net_worth_as_it_was(self):
        self.assertEqual((self.owed(), self.net_worth()), (D('1000000.00'), D('500000.00')))
        self.receive('500000', TODAY)
        self.assertEqual((self.owed(), self.net_worth()), (D('1500000.00'), D('500000.00')))

    def test_a_past_day_counts_only_what_had_been_paid_out(self):
        self.receive('500000', date(2026, 12, 10))
        for day in (date(2026, 11, 30), date(2026, 12, 15)):
            alone = self.net_worth(as_of=day)
            self.assertEqual(alone, D('500000.00'))
            self.assertEqual(LedgerReadService.get_net_worth_on_days(self.user, [day])[day][0], alone)

    def test_the_loan_pages_say_what_is_owed_and_nothing_is_repaid_yet(self):
        page = self.client.get(reverse('loan-detail', args=[self.staged.uuid]))
        self.assertEqual((page.context['summary']['remaining_principal'], page.context['repaid_percent']), (1000000.0, 0))
        row = self.client.get(reverse('loan-list')).context['loan_summaries'][0]
        self.assertEqual((row['remaining_principal'], row['progress']), (1000000.0, 0.0))

    def test_paying_back_all_that_was_received_does_not_close_a_loan_with_more_to_come(self):
        CapitalEvent.objects.create(user=self.user, amount=D('1000000'), date=TODAY, subtype='loan_prepayment',
                                    linked_loan=self.staged, account=self.bank, currency='₹')
        self.staged.refresh_from_db()
        self.assertEqual((self.owed(), self.staged.is_active), (D('0.00'), True))


class AnalyticsTests(Base):
    def setUp(self):
        super().setUp()
        self.card = self.account('Card', 'CREDIT_CARD', '-12000')
        self.loan('200000', '12', 24, date(2026, 10, 2))                      # no account stands for it
        for month in (10, 11, 12):
            Expense.objects.create(user=self.user, account=self.bank, date=date(2026, month, 1), amount=D('50000'),
                                   base_amount=D('50000'), currency='₹', category='Rent', description='Rent')

    def test_what_you_owe_includes_a_loan_without_an_account(self):
        tiles = {str(t['label']): t['value'] for t in self.page('analytics-networth').context['tiles']}
        self.assertEqual((tiles['What you own'], tiles['What you owe'], tiles['Net worth']), ('₹3,50,000', '₹2,12,000', '₹1,38,000'))

    def test_each_past_month_has_its_own_debt(self):
        points = net_worth_points(self.user, [date(2026, 9, 30), date(2026, 10, 31), TODAY], TODAY)
        self.assertEqual([p.groups['debt'] for p in points], [D('-12000'), D('-212000'), D('-212000')])
        self.assertEqual([p.groups['other'] for p in points], [D('0')] * 3)

    def test_the_emergency_fund_counts_only_the_months_with_entries(self):
        # 3,50,000 in the bank; 1,50,000 spent in the 89 days since 1 Oct (2.93 months) is 51,236 a month: 6.8 months
        rows = {str(r['label']): r['value'] for r in self.page('analytics-cashflow', '?time_period=this_year').context['health']}
        self.assertEqual(rows['Emergency fund'], '6.8 months')


class DashboardTests(Base):
    def setUp(self):
        super().setUp()
        self.income = Income.objects.create(user=self.user, account=self.bank, date=date(2026, 12, 1), amount=D('100000'),
                                            base_amount=D('100000'), source='Salary', source_type='Salary', currency='₹')
        for category, amount in (('Groceries', '5000'), ('Rent', '25000')):
            Expense.objects.create(user=self.user, account=self.bank, date=date(2026, 12, 3), amount=D(amount),
                                   base_amount=D(amount), currency='₹', category=category, description=category, payment_method='UPI')
        loan = self.loan('200000', '12', 24, date(2026, 11, 2))
        LoanRepayment.objects.create(loan=loan, from_account=self.bank, date=date(2026, 12, 5), amount=D('10000'),
                                     interest_portion=D('2000'), principal_portion=D('8000'))
        self.event(D('6000'), 'Groceries', False)
        self.event(D('40000'), 'Shopping', True)

    def event(self, amount, category, left_out):
        CapitalEvent.objects.create(user=self.user, amount=amount, date=date(2026, 12, 17), subtype='large_purchase', category=category,
                                    account=self.bank, currency='₹', exclude_from_averages=left_out, exclude_from_budget=left_out)

    def spent(self, query=''):
        return self.page('home', query).context['total_expenses']

    def test_a_category_filter_shows_that_category_only(self):
        self.assertEqual(self.spent(), D('38000'))                           # 5,000 + 25,000 + 2,000 interest + 6,000
        self.assertEqual(self.spent('?category=Groceries'), D('11000'))      # 5,000 and the big purchase put in Groceries
        self.assertEqual(self.spent('?category=Rent'), D('25000'))
        page = self.page('home', '?category=Rent')
        self.assertEqual([(c['category'], c['total']) for c in page.context['category_data']], [('Rent', 25000.0)])

    def test_the_filter_agrees_with_analytics(self):
        tiles = {t.get('key'): t['value'] for t in self.page('analytics', '?time_period=this_month&category=Groceries').context['tiles']}
        self.assertEqual(tiles['spending'], '₹11,000')

    def test_a_payment_method_filter_leaves_loan_interest_out(self):
        self.assertEqual(self.spent('?payment_method=UPI'), D('30000'))

    def moved(self):
        context = self.page('home').context
        return context['net_worth_moved'], [int(v) for v in context['net_worth_trend'][:6]]

    def test_net_worth_this_month_counts_every_big_purchase(self):
        # 3,00,000 at the end of November (5,00,000 less the 2,00,000 loan); + 1,00,000 - 38,000 - 40,000 since
        moved, trend = self.moved()
        self.assertEqual(moved, D('22000.00'))
        self.assertEqual(trend, [500000, 500000, 500000, 500000, 300000, 322000])

    def test_a_snapshot_is_still_what_a_month_ended_at(self):
        NetWorthSnapshot.objects.create(user=self.user, as_of_date=date(2026, 11, 30), total_net_worth=D('310000'),
                                        total_assets=D('310000'), total_liabilities=D('0'), breakdown={})
        moved, trend = self.moved()
        self.assertEqual((moved, trend[4]), (D('12000.00'), 310000))

    def test_an_entry_dated_last_month_moves_last_months_end(self):
        self.moved()
        Expense.objects.create(user=self.user, account=self.bank, date=date(2026, 11, 20), amount=D('9000'), base_amount=D('9000'),
                               currency='₹', category='Rent', description='Late')
        context = self.client.get(reverse('home')).context                  # (nothing cleared by hand)
        self.assertEqual(([int(v) for v in context['net_worth_trend'][4:6]], context['net_worth_moved']), ([291000, 313000], D('22000.00')))

    def test_a_fund_bought_this_month_was_not_held_last_month(self):
        before = self.moved()[0]
        fund = self.account('Fund', 'MUTUAL_FUND')
        holding = Holding.objects.create(account=fund, instrument_name='A', instrument_type='MF', units=D('0'), currency='₹')
        moved = Transfer.objects.create(user=self.user, date=date(2026, 12, 10), amount=D('15000'), from_account=self.bank, to_account=fund)
        HoldingTransaction.objects.create(holding=holding, kind='BUY', date=date(2026, 12, 10), units=D('100'), price=D('150'),
                                          amount=D('15000'), transfer=moved)
        after, trend = self.moved()
        self.assertEqual((after, trend[4]), (before, 300000))


class GuidedSetupTests(Base):
    def test_updating_a_card_changes_what_it_owes_everywhere(self):
        card = self.account('Card', 'CREDIT_CARD', '-12000')
        LedgerPostingService.post_opening_balance(account=card)       # (as the live app does; the signal is off under test)
        self.assertEqual(self.net_worth(), D('488000.00'))
        self.setup_flow('creditcard', existing_account=card.pk, balance='15000', currency='₹', credit_limit='200000', billing_day='5')
        card.refresh_from_db()
        self.assertEqual((card.balance, self.balance(card), self.net_worth()), (D('-15000.00'), D('-15000.00'), D('485000.00')))

    def test_a_new_card_owes_what_was_typed(self):
        card = self.setup_flow('creditcard', name='New', balance='15000', currency='₹', credit_limit='200000', billing_day='5')[0]
        self.assertEqual((self.balance(card), self.net_worth()), (D('-15000.00'), D('485000.00')))

    def gold(self, **more):
        made = self.setup_flow('gold', route='digital', name='SGB', amount='60000', acquisition_date='2026-10-10', **more)
        return Account.objects.get(pk=next(a.pk for a in made if isinstance(a, Account)))

    def test_digital_gold_has_no_money_missing(self):
        account = self.gold(from_account=self.bank.pk)
        cash = holdings_cash_summary([account])[account.pk]
        self.assertEqual((cash['ledger'], cash['cost'], cash['uninvested'], cash['shortfall']), (D('60000.00'), D('60000.00'), D('0.00'), D('0.00')))
        self.assertEqual((self.balance(self.bank), self.net_worth()), (D('440000.00'), D('500000.00')))
        self.assertEqual([self.net_worth(as_of=day) for day in (date(2026, 9, 30), date(2026, 10, 31))], [D('500000.00')] * 2)
        holding = Holding.objects.get(account=account)
        self.assertEqual((holding.units, holding.avg_cost), (D('1.000000'), D('60000.000000')))

    def test_digital_gold_already_owned(self):
        account = self.gold()
        self.assertEqual(holdings_cash_summary([account])[account.pk]['shortfall'], D('0.00'))
        self.assertEqual((self.balance(self.bank), self.net_worth()), (D('500000.00'), D('560000.00')))

    def test_digital_gold_is_recorded_even_when_the_bank_account_shows_less(self):
        poor = self.account('Poor', 'SAVINGS_ACCOUNT', '1000')
        self.gold(from_account=poor.pk)
        self.assertEqual(self.balance(poor), D('-59000.00'))

    def test_the_fixed_deposit_review_uses_the_chosen_compounding(self):
        flow = FlowRegistry.get('fd')
        for compounding, expected in (('QUARTERLY', 200000 * 1.0175 ** 8), ('ANNUAL', 200000 * 1.07 ** 2), ('SIMPLE', 200000 * 1.14)):
            form = flow.form_class({'name': 'FD', 'principal': '200000', 'annual_rate': '7', 'from_account': self.bank.pk,
                                    'deposit_start_date': '2026-12-28', 'maturity_date': '2028-12-28',
                                    'deposit_compounding': compounding}, user=self.user)
            self.assertTrue(form.is_valid(), dict(form.errors))
            self.assertAlmostEqual(flow.preview(self.user, form.cleaned_data)['headline'], expected, delta=25)

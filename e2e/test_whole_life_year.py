"""A year passes. Somebody sets everything up on one day and then opens the app once a month: see test_whole_life.py for how these
journeys work, and Person.move_to for the clock.

The test counts what each month should bring by itself: `monthly` is its own list of what is due, and the interest is worked out here.
"""
from datetime import timedelta
from decimal import ROUND_HALF_UP
from io import StringIO

from dateutil.relativedelta import relativedelta
from django.core.management import call_command

from e2e.test_whole_life import D, Person
from e2e.type_helpers import deposit_value, rd_value
from expenses.models import Expense, Income, LoanRepayment, NetWorthSnapshot, Notification, RecurringTransaction, SavingsGoal, Transfer

PAISA = D('0.01')


def cents(amount):
    return D(amount).quantize(PAISA, rounding=ROUND_HALF_UP)


class AYearPassesTests(Person):
    STEPS = ('set_everything_up', 'the_first_bill_of_the_card', 'the_months_go_by', 'the_loan_is_paid_off', 'looking_back')
    VISITS = 13

    def test_a_year_passes(self):
        self.hold_the_clock()
        self.settle_in('PRO', Main_Bank=500000)
        self.began = self.seen = self.today
        self.paid_out, self.set_apart = False, 0
        self.live()

    # -- what should happen, worked out without the app -----------------------------
    def visit(self, number):
        """The day of the nth visit: three days into each month since the start."""
        return self.began + relativedelta(months=number) + timedelta(days=3)

    def dates(self, first, until):
        found, n = [], 0
        while first + relativedelta(months=n) <= until:
            found.append(first + relativedelta(months=n))
            n += 1
        return found

    def interest_periods(self, until):
        """[(day, interest)] on the money paid out so far, from one 5th to the next, until the EMIs would start."""
        found, start = [], self.stages[0][0]
        while start < self.emis_start:
            end = start.replace(day=5) if start.day < 5 else (start + relativedelta(months=1)).replace(day=5)
            end = min(end, self.emis_start)
            if end > until:
                break
            total = sum(sum(amount for when, amount in self.stages if when <= start + timedelta(days=n)) * D(12) / 36500 for n in range((end - start).days))
            found.append((end, cents(total)))
            start = end
        return found

    def money_since_last_time(self):
        """Move the books on by everything that fell due since the last visit."""
        for amount, first, source, target in self.monthly:
            for day in self.dates(first, self.today):
                if day > self.seen:
                    if source:
                        self.books[source] -= amount
                    if target:
                        self.books[target] += amount
        for day in self.dates(self.first_due, self.today):
            if day > self.seen and self.owed:
                interest = cents(self.owed * 9 / 1200)
                paid = min(D(5300) - interest, self.owed)
                self.owed -= paid
                self.emis.append((day, paid + interest, interest))
                self.books[self.bank] -= paid + interest
        for day, interest in self.interest_periods(self.today):
            if day > self.seen:
                self.books[self.bank] -= interest
        if self.seen < self.fd_ends <= self.today:
            self.books['My FD'] += self.fd_interest
        self.seen = self.today

    # -- 1. The first day ----------------------------------------------------------------
    def set_everything_up(self):
        page, bank = self.page, self.account(self.bank)
        soon = self.today + timedelta(days=1)
        self.first_due = soon if soon.day <= 28 else (soon + relativedelta(months=1)).replace(day=1)
        self.fd_ends = self.today + relativedelta(months=6)
        self.emis_start = self.today + relativedelta(months=6)

        fund = self.new_account('MUTUAL_FUND', 'My Fund')
        deposit = self.new_account('FD', 'My FD', dict(deposit_principal='100000', deposit_rate='8', deposit_start_date=self.today,
                                                       deposit_maturity_date=self.fd_ends))
        self.edit('account-edit', deposit)                           # its interest is to be entered when it matures
        page.click('#nextBtn')
        page.locator('#id_record_maturity_income').check()
        self.submit()
        self.assertTrue(self.account('My FD').record_maturity_income)
        self.fd_interest = deposit_value(100000, 8, self.today, self.fd_ends, 'QUARTERLY') - 100000

        rd = self.new_account('RD', 'My RD', dict(rd_installment_amount='5000', rd_installment_day=str(self.first_due.day), deposit_rate='7',
                                                  deposit_start_date=self.today, deposit_maturity_date=self.today + relativedelta(years=2)))
        due = self.visit(1) + timedelta(days=1)
        self.new_account('CREDIT_CARD', 'Visa Card', dict(credit_limit='100000', credit_card_billing_day='5', credit_card_due_day=str(due.day)))
        self.add_recurring('INCOME', 'Salary', 60000, self.first_due, account=bank.pk, source='Salary')
        self.add_recurring('EXPENSE', 'Rent', 15000, self.first_due, account=bank.pk, category='Bills')
        self.add_recurring('TRANSFER', 'Index SIP', 4000, self.first_due, from_account=bank.pk, to_account=fund.pk)
        self.add_recurring('TRANSFER', 'RD instalment', 5000, self.first_due, from_account=bank.pk, to_account=rd.pk)
        self.monthly = [(D(60000), self.first_due, None, self.bank), (D(15000), self.first_due, self.bank, None),
                        (D(4000), self.first_due, self.bank, 'My Fund'), (D(5000), self.first_due, self.bank, 'My RD')]

        self.add_loan('Bike Loan', 60000, 'CAR', months='12')
        self.owed, self.emis = D(60000), []
        self.add_recurring('LOAN', 'Bike EMI', 5300, self.first_due, account=bank.pk, loan=self.loan('Bike Loan').pk)

        self.go('loan-create', '?quick=1')                           # a second loan, paid out in stages
        page.click('[data-chip-value="STAGES"]')
        self.fill(first_payout_amount=1000000, emi_start_date=self.emis_start)
        self.loan_form('Plot Loan', 4000000, rate='12', months='240', received_account=bank.pk, pre_emi_account=bank.pk)
        self.assertEqual(self.loan('Plot Loan').pre_emi_day, 5)
        self.stages = [(self.today, D(1000000))]
        self.books[self.bank] += 1000000

        self.set_budget('Food', 2000)
        self.food = []
        self.eat(1900)

        self.go('goal-create')
        self.fill(name='Goa', target_amount=12000, target_date=self.today + timedelta(days=360))
        self.submit()

    def eat(self, amount):
        """Spend on food, and see the budget count this month's food and nothing before it."""
        self.add_expense(f'groceries {amount}', amount)
        self.food.append((self.today, amount))
        spent = sum(amount for day, amount in self.food if (day.year, day.month) == (self.today.year, self.today.month))
        self.go('budget')
        food = self.budget_of('Food')
        self.assertEqual((food['limit'], food['spent'], food['over_by']), (2000, spent, max(spent - 2000, 0)))

    # -- 2. Month after month ---------------------------------------------------------------
    def come_in(self, number):
        """The nth visit: the app has entered what fell due, the balances agree, and today's net worth is kept."""
        self.move_to(self.visit(number))
        self.nightly()
        self.go('home')
        self.money_since_last_time()
        self.check_books()
        call_command('capture_net_worth_snapshot', stdout=StringIO())
        kept = NetWorthSnapshot.objects.get(user=self.me, as_of_date=self.today)
        shown = self.net_worth()
        self.assertLessEqual(abs(kept.total_net_worth - shown), 1)
        self.assertLessEqual(abs(shown - self.worked_out()), 1)

    def worked_out(self):
        """The net worth, added up here: a deposit counts the interest it has earned so far, and only what was paid out of a loan is owed."""
        books = dict(self.books)
        books['My FD'] = 0 if self.paid_out else deposit_value(100000, 8, self.began, min(self.today, self.fd_ends), 'QUARTERLY')
        paid_in = [(day, D(5000)) for day in self.dates(self.first_due, self.today)]
        books['My RD'] = 5000 * len(paid_in) + sum((rd_value([one], 7, self.today, 'QUARTERLY') - 5000 for one in paid_in if one[0] < self.today), D(0))
        return sum(books.values()) + self.set_apart - self.owed - sum(amount for _day, amount in self.stages)

    def the_first_bill_of_the_card(self):
        page = self.page
        self.add_expense('shoes 2500 visa card', 2500, account='Visa Card', category='Shopping')
        self.come_in(1)
        note = self.mine(Notification, kind='card').get()            # due tomorrow
        self.assertIn('Visa Card', note.title)
        self.assertIn('2,500', note.message)
        self.open(page, note.link)                                   # the reminder opens Move Money with the bill filled in
        self.assertEqual(D(page.input_value('#id_amount').replace(',', '')), 2500)
        self.set_select(page, '#id_from_account', str(self.account(self.bank).pk))
        self.submit()
        self.books[self.bank] -= 2500
        self.books['Visa Card'] += 2500
        self.check_books()
        self.assertEqual(self.books['Visa Card'], 0)
        self.nightly()
        self.assertEqual(self.mine(Notification, kind='card').count(), 1)              # paid: no more of it

    def the_months_go_by(self):
        for number in range(2, self.VISITS):
            self.come_in(number)
            self.eat(300 + number)
            if number == 3:                                          # the lender pays out the next stage
                with self.worth(0):
                    self.edit('loan-detail', self.loan('Plot Loan'))
                    self.window('disbursementModal', account=self.account(self.bank).pk, amount=500000, date=self.today)
                    self.stages.append((self.today, D(500000)))
                    self.books[self.bank] += 500000
            if number == 5:
                self.edit('goal-detail', self.mine(SavingsGoal).get())
                self.window('addContributionModal', amount=12000, account=self.account(self.bank).pk)
                self.books[self.bank] -= 12000                       # (set apart: out of the account, and still theirs)
                self.set_apart = 12000
                self.check_books()
                self.go('goal-list')
                self.shows('Goa')
            if number == 7:
                self.the_deposit_is_paid_out()

    def the_deposit_is_paid_out(self):
        interest = self.mine(Income, account__name='My FD').get()    # entered once, on the day it matured
        self.assertEqual((interest.amount, interest.date), (self.fd_interest, self.fd_ends))
        with self.worth(0):
            self.transfer('My FD', self.bank, 100000 + self.fd_interest)
        self.paid_out = True
        self.assertLessEqual(abs(self.net_worth() - self.worked_out()), 1)

    # -- 3. The end of the year -----------------------------------------------------------------
    def the_loan_is_paid_off(self):
        self.come_in(self.VISITS)
        self.assertEqual(self.owed, 0)
        loan = self.loan('Bike Loan')
        rows = [(r.date, r.amount, r.interest_portion) for r in LoanRepayment.objects.filter(loan=loan).order_by('date')]
        self.assertEqual(rows, self.emis)                            # the last one is only what was left
        self.assertLess(rows[-1][1], 5300)
        self.assertEqual(loan.remaining_principal, 0)
        self.assertFalse(loan.is_active)
        self.assertFalse(self.mine(RecurringTransaction).get(description='Bike EMI').is_active)
        interest = LoanRepayment.objects.filter(loan=self.loan('Plot Loan')).order_by('date').values_list('date', 'amount', 'principal_portion')
        self.assertEqual(list(interest), [(day, amount, D(0)) for day, amount in self.interest_periods(self.today)])

    def looking_back(self):
        days = self.dates(self.first_due, self.today)
        for model, amount in ((Income, 60000), (Expense, 15000), (Transfer, 4000), (Transfer, 5000)):      # every month once, on its day
            self.assertEqual(sorted(self.mine(model, amount=amount).values_list('date', flat=True)), days)
        history = list(self.mine(NetWorthSnapshot).order_by('as_of_date').values_list('as_of_date', flat=True))
        self.assertEqual(history, [self.visit(n) for n in range(1, self.VISITS + 1)])
        for name in ('analytics', 'analytics-cashflow', 'analytics-networth', 'calendar'):
            self.go(name)
        self.go('budget')
        last = (self.today.replace(day=1) - timedelta(days=1)).strftime('%Y-%m')
        food = self.budget_of('Food', last)
        self.assertEqual(food['spent'], sum(amount for day, amount in self.food if day.strftime('%Y-%m') == last))        # last month is still there
        self.see_balance(self.bank)

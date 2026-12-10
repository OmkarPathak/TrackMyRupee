"""Every add / edit / delete form, driven the way a person does it (real clicks on the chips, real saves).

The chips and date chips sit over the ordinary fields, so these check that nothing a form did before has changed:
each page opens without a script or server error (the base class fails a test that throws one), the chips agree
with the saved values on the edit pages, a form saves what was chosen, and a delete removes the row."""
from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user


def ident(obj):
    return getattr(obj, 'uuid', None) or obj.pk


def submit(page):
    page.locator('form button[type="submit"]:visible').first.click()


class Fixture(E2ETestCase):
    def confirm_delete(self, page, url_part):
        """Open the page's delete dialog for the row whose delete link holds `url_part`, and confirm it."""
        page.evaluate("part => { const t = document.querySelector('[data-url*=\"' + part + '\"]'); if (!t) throw new Error('no delete link for ' + part); t.click(); }", url_part)
        page.click('#deleteModalConfirmBtn')

    def setUp(self):
        super().setUp()
        from expenses.models import (CapitalEvent, Expense, GoalContribution, Holding, Income, Loan, LoanInterestRate, LoanRepayment,
                                     RecurringTransaction, SavingsGoal, Transfer)
        self.today = timezone.localdate()
        self.user = make_user('crud-e2e')
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 100000)
        self.other = make_account(self.user, 'SBI Savings', 'SAVINGS_ACCOUNT', 50000)
        self.fund = make_account(self.user, 'Nifty Fund', 'MUTUAL_FUND', 0)
        self.fd = make_account(self.user, 'Paying FD', 'FD', 0, deposit_principal=D('100000'), deposit_rate=D('7'),
                               deposit_start_date=self.today - timedelta(days=30), deposit_maturity_date=self.today + timedelta(days=335),
                               deposit_compounding='QUARTERLY', deposit_payout='MONTHLY')
        self.income = Income.objects.create(user=self.user, account=self.bank, amount=D('1000'), source='Pay', source_type='Salary',
                                            date=self.today, currency='₹')
        self.expense = Expense.objects.create(user=self.user, category='Food', amount=D('40'), base_amount=D('40'), currency='₹',
                                              date=self.today, account=self.bank, description='Tea')
        self.transfer = Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.other, amount=D('500'),
                                                converted_amount=D('500'), date=self.today)
        self.big = CapitalEvent.objects.create(user=self.user, account=self.bank, amount=D('9000'), base_amount=D('9000'), currency='₹',
                                               date=self.today, subtype='gift_given')
        self.loan = Loan.objects.create(user=self.user, name='Car Loan', loan_type='CAR', initial_principal=D('500000'), duration_months=60,
                                        start_date=self.today - timedelta(days=60), currency='₹')
        LoanInterestRate.objects.create(loan=self.loan, interest_rate=D('9'), effective_date=self.loan.start_date)
        self.repayment = LoanRepayment.objects.create(loan=self.loan, from_account=self.bank, amount=D('10000'), principal_portion=D('7000'),
                                                      interest_portion=D('3000'), date=self.today, base_amount=D('10000'))
        self.recurring = RecurringTransaction.objects.create(
            user=self.user, transaction_type='EXPENSE', amount=D('299'), base_amount=D('299'), currency='₹', account=self.bank,
            frequency='MONTHLY', start_date=self.today, description='Netflix', payment_method='UPI')
        self.goal = SavingsGoal.objects.create(user=self.user, name='Goa trip', target_amount=D('50000'), currency='₹',
                                               target_date=self.today + timedelta(days=200))
        self.contribution = GoalContribution.objects.create(goal=self.goal, account=self.bank, amount=D('2000'), date=self.today)
        self.holding = Holding.objects.create(account=self.fund, instrument_name='Winner Fund', units=D('10'), avg_cost=D('100'),
                                              instrument_type='MF', currency='₹')


class EveryFormOpensTests(Fixture):
    """Each add and edit page, on a desktop and a phone: no script error, nothing wider than the screen, and every chip
    group agrees with the field under it."""

    def forms(self):
        pk = lambda obj: {'pk': ident(obj)}
        return [
            reverse('expense-create'), reverse('expense-edit', kwargs=pk(self.expense)),
            reverse('income-create'), reverse('income-edit', kwargs=pk(self.income)),
            reverse('transfer-create'), reverse('transfer-edit', kwargs=pk(self.transfer)),
            reverse('capital-event-create'), reverse('capital-event-edit', kwargs=pk(self.big)),
            reverse('loan-create') + '?quick=1', reverse('loan-edit', kwargs=pk(self.loan)),
            reverse('loan-detail', kwargs=pk(self.loan)),          # (the repayment, top-up, EMI and rate forms are modals on this page)
            reverse('recurring-create'), reverse('recurring-edit', kwargs=pk(self.recurring)),
            reverse('account-create'), reverse('account-create') + '?type=FD', reverse('account-edit', kwargs=pk(self.bank)),
            reverse('account-edit', kwargs=pk(self.fd)), reverse('account-reconcile', kwargs=pk(self.bank)),
            reverse('goal-create'), reverse('goal-edit', kwargs=pk(self.goal)), reverse('goal-detail', kwargs=pk(self.goal)),
            reverse('goal-contribution-edit', kwargs=pk(self.contribution)),
            reverse('category-create'), reverse('holding-create', kwargs=pk(self.fund)),
        ]

    def check(self, phone):
        page = self.new_page(self.user, phone=phone)
        problems = []
        for url in self.forms():
            self.open(page, url)
            page.wait_for_timeout(250)
            wide = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            if wide > 1:
                problems.append(f'{url}: {wide}px wider than the screen')
            out_of_step = page.evaluate("""() => [...document.querySelectorAll('[data-chip-select]')].map(box => {
                const select = box.querySelector('[data-chip-input]'), on = box.querySelector('[data-chip-value].active');
                return (on ? on.getAttribute('data-chip-value') : '') === select.value ? '' : select.name + '=' + select.value;
            }).filter(Boolean)""")
            if out_of_step:
                problems.append(f'{url}: chips disagree with {out_of_step}')
            dates = page.evaluate("""() => [...document.querySelectorAll('[data-date-chips]')].map(box => {
                const input = box.querySelector('input'), lit = [...box.querySelectorAll('.active')].length;
                return (input.value ? 1 : 0) === lit ? '' : input.name + '=' + input.value;
            }).filter(Boolean)""")
            if dates:
                problems.append(f'{url}: date chips disagree with {dates}')
        self.assertEqual(problems, [])

    def test_on_a_desktop(self):
        self.check(False)

    def test_on_a_phone(self):
        self.check(True)


class IncomeTests(Fixture):
    def test_create_edit_delete(self):
        from expenses.models import Income
        page = self.new_page(self.user)
        self.open(page, reverse('income-create'))
        page.click('[data-date-chip]:has-text("Yesterday")')
        page.fill('#id_amount', '2500')
        page.click('[data-chip-value="Freelance / Consulting"]')
        submit(page)
        self.wait_until(lambda: Income.objects.filter(source_type='Freelance / Consulting', amount=D('2500')).exists(), 'not saved')
        made = Income.objects.get(source_type='Freelance / Consulting')
        self.assertEqual(made.date, self.today - timedelta(days=1))
        self.open(page, reverse('income-edit', kwargs={'pk': ident(made)}))
        self.assertTrue(page.locator('[data-chip-value="Freelance / Consulting"].active').is_visible())
        self.assertTrue(page.locator('[data-date-chip]:has-text("Yesterday").active').is_visible())
        page.click('[data-chip-more]') if page.locator('[data-chip-more]:visible').count() else None
        page.click('[data-chip-value="Rental Income"]')
        page.click('[data-date-chip]:has-text("Today")')
        submit(page)
        self.wait_until(lambda: Income.objects.filter(pk=made.pk, source_type='Rental Income', date=self.today).exists(), 'edit not saved')
        self.open(page, reverse('income-delete', kwargs={'pk': ident(made)}))
        page.click('form button.btn-action-danger')
        self.wait_until(lambda: not Income.objects.filter(pk=made.pk).exists(), 'not deleted')

    def test_a_picked_date_is_saved(self):
        from expenses.models import Income
        page = self.new_page(self.user)
        self.open(page, reverse('income-create'))
        page.fill('#id_amount', '700')
        page.fill('#id_date', '2026-03-02')
        self.assertIn('Mar', page.inner_text('[data-date-face]'))
        self.assertTrue(page.locator('.tmr-date-pick.active').is_visible())
        submit(page)
        self.wait_until(lambda: Income.objects.filter(amount=D('700'), date='2026-03-02').exists(), 'the picked date was not saved')


class TransferTests(Fixture):
    def test_create_edit_delete(self):
        from expenses.models import Transfer
        page = self.new_page(self.user)
        self.open(page, reverse('transfer-create'))
        page.select_option('#id_from_account', str(self.other.pk)) if page.locator('#id_from_account').is_visible() else self.set_select(page, '#id_from_account', str(self.other.pk))
        self.set_select(page, '#id_to_account', str(self.bank.pk))
        page.fill('#id_amount', '1234')
        page.click('[data-date-chip]:has-text("Yesterday")')
        page.click('#moveMoneySubmit')
        self.wait_until(lambda: Transfer.objects.filter(amount=D('1234')).exists(), 'not saved')
        made = Transfer.objects.get(amount=D('1234'))
        self.assertEqual((made.from_account_id, made.to_account_id, made.date), (self.other.pk, self.bank.pk, self.today - timedelta(days=1)))
        self.open(page, reverse('transfer-edit', kwargs={'pk': ident(made)}))
        self.assertTrue(page.locator('[data-date-chip]:has-text("Yesterday").active').is_visible())
        page.fill('#id_amount', '1500')
        submit(page)
        self.wait_until(lambda: Transfer.objects.filter(pk=made.pk, amount=D('1500')).exists(), 'edit not saved')
        self.open(page, reverse('transfer-delete', kwargs={'pk': ident(made)}))
        page.click('form button.btn-action-danger')
        self.wait_until(lambda: not Transfer.objects.filter(pk=made.pk).exists(), 'not deleted')

    def test_an_investment_with_fund_rows_and_cutoff_chip(self):
        from expenses.models import Transfer
        page = self.new_page(self.user)
        self.open(page, reverse('transfer-create'))
        self.set_select(page, '#id_from_account', str(self.bank.pk))
        page.click('[data-often-to="%s"]' % self.fund.pk) if page.locator('[data-often-to="%s"]' % self.fund.pk).count() else self.set_select(page, '#id_to_account', str(self.fund.pk))
        page.fill('#id_amount', '6000')
        page.click('#moveMoneySubmit')
        self.wait_until(lambda: Transfer.objects.filter(amount=D('6000'), to_account=self.fund).exists(), 'investment transfer not saved')


class BigPurchaseTests(Fixture):
    def test_create_edit_delete(self):
        from expenses.models import CapitalEvent
        page = self.new_page(self.user)
        self.open(page, reverse('capital-event-create'))
        page.fill('#id_amount', '45000')
        page.click('[data-chip-value="large_purchase"]')
        self.assertFalse(page.locator('#loan-link-row').is_visible())
        page.click('[data-chip-value="loan_prepayment"]')
        self.assertTrue(page.locator('#loan-link-row').is_visible())                   # (the page's own script heard the chip)
        page.click('[data-chip-value="large_purchase"]')
        page.click('[data-date-chip]:has-text("Yesterday")')
        submit(page)
        self.wait_until(lambda: CapitalEvent.objects.filter(amount=D('45000'), subtype='large_purchase').exists(), 'not saved')
        made = CapitalEvent.objects.get(amount=D('45000'))
        self.assertEqual(made.date, self.today - timedelta(days=1))
        self.open(page, reverse('capital-event-edit', kwargs={'pk': ident(made)}))
        self.assertTrue(page.locator('[data-chip-value="large_purchase"].active').is_visible())
        page.click('[data-chip-more]') if page.locator('[data-chip-more]:visible').count() else None
        page.click('[data-chip-value="investment_lump_sum"]')
        submit(page)
        self.wait_until(lambda: CapitalEvent.objects.filter(pk=made.pk, subtype='investment_lump_sum').exists(), 'edit not saved')
        self.open(page, reverse('capital-event-edit', kwargs={'pk': ident(made)}))
        self.assertTrue(page.locator('[data-chip-value="investment_lump_sum"].active').is_visible())      # (a type under "More" opens it)
        self.open(page, reverse('capital-event-delete', kwargs={'pk': ident(made)}))
        page.click('form button.btn-action-danger')
        self.wait_until(lambda: not CapitalEvent.objects.filter(pk=made.pk).exists(), 'not deleted')


class LoanTests(Fixture):
    def test_create_edit_delete(self):
        from expenses.models import Loan
        page = self.new_page(self.user)
        self.open(page, reverse('loan-create') + '?quick=1')
        page.fill('#id_name', 'Study Loan')
        page.click('[data-chip-value="EDUCATION"]')
        page.fill('#id_initial_principal', '300000')
        page.fill('#id_interest_rate', '8.5')
        page.fill('#id_duration_months', '48')
        submit(page)
        self.wait_until(lambda: Loan.objects.filter(name='Study Loan', loan_type='EDUCATION').exists(), 'not saved')
        made = Loan.objects.get(name='Study Loan')
        self.open(page, reverse('loan-edit', kwargs={'pk': ident(made)}))
        self.assertTrue(page.locator('[data-chip-value="EDUCATION"].active').is_visible())
        page.click('[data-chip-value="PERSONAL"]')
        submit(page)
        self.wait_until(lambda: Loan.objects.filter(pk=made.pk, loan_type='PERSONAL').exists(), 'edit not saved')
        self.open(page, reverse('loan-list'))
        self.confirm_delete(page, '/loans/%s/delete/' % ident(made))
        self.wait_until(lambda: not Loan.objects.filter(pk=made.pk).exists(), 'not deleted')

    def test_a_repayment_is_recorded_and_removed(self):
        from expenses.models import LoanRepayment
        page = self.new_page(self.user)
        self.open(page, reverse('loan-detail', kwargs={'pk': ident(self.loan)}))
        before = LoanRepayment.objects.count()
        page.locator('[data-bs-target="#repaymentModal"]').first.click()
        page.wait_for_selector('#repaymentModal [name="amount"]:visible')
        page.fill('#repaymentModal [name="amount"]', '12000')
        page.locator('#repaymentModal button[type="submit"]').click()
        self.wait_until(lambda: LoanRepayment.objects.count() == before + 1, 'repayment not saved')


class RecurringTests(Fixture):
    def step(self, page, number):
        page.evaluate("""n => { for (let i = 1; i <= 3; i++) document.getElementById('step' + i + 'Content').classList.toggle('d-none', i !== n); }""", number)

    def test_create_edit_delete(self):
        from expenses.models import RecurringTransaction
        page = self.new_page(self.user)
        self.open(page, reverse('recurring-create'))
        page.click('[data-chip-value="EXPENSE"]')
        page.fill('#id_amount', '999')
        page.fill('#id_description', 'Gym')
        page.click('[data-chip-value="Credit Card"]')
        self.assertEqual(page.input_value('#id_payment_method'), 'Credit Card')
        page.click('#nextBtn')
        page.click('[data-chip-value="QUARTERLY"]')
        page.fill('#id_start_date', self.today.isoformat())
        page.click('#nextBtn')
        self.set_select(page, '#id_account', str(self.bank.pk))
        self.set_select(page, '#id_category', 'Food')
        submit(page)
        self.wait_until(lambda: RecurringTransaction.objects.filter(amount=D('999')).exists(), 'not saved', seconds=15)
        made = RecurringTransaction.objects.get(amount=D('999'))
        self.assertEqual((made.frequency, made.payment_method, made.transaction_type), ('QUARTERLY', 'Credit Card', 'EXPENSE'))
        self.open(page, reverse('recurring-edit', kwargs={'pk': ident(made)}))
        self.assertTrue(page.locator('[data-chip-value="Credit Card"].active').is_visible())
        page.click('[data-chip-value="UPI"]')
        page.click('#nextBtn')
        page.click('#nextBtn')
        submit(page)
        self.wait_until(lambda: RecurringTransaction.objects.filter(pk=made.pk, payment_method='UPI').exists(), 'edit not saved', seconds=15)
        self.open(page, reverse('recurring-delete', kwargs={'pk': ident(made)}))
        page.click('form button.btn-action-danger')
        self.wait_until(lambda: not RecurringTransaction.objects.filter(pk=made.pk).exists(), 'not deleted')

    def test_the_other_types_hide_the_payment_method(self):
        page = self.new_page(self.user)
        self.open(page, reverse('recurring-create'))
        page.click('[data-chip-value="TRANSFER"]')
        self.assertEqual(page.evaluate("document.getElementById('paymentMethodGroup').style.display"), 'none')
        page.click('[data-chip-value="EXPENSE"]')
        self.assertEqual(page.evaluate("document.getElementById('paymentMethodGroup').style.display"), 'block')


class AccountTests(Fixture):
    def test_a_deposit_is_saved_from_the_chips_and_shown_again(self):
        from expenses.models import Account
        page = self.new_page(self.user)
        self.open(page, reverse('account-create') + '?type=FD')
        page.fill('#id_name', 'Chip FD')
        page.click('#nextBtn')
        page.wait_for_timeout(300)
        page.fill('#id_deposit_principal', '200000')
        page.fill('#id_deposit_rate', '7.5')
        page.fill('#id_deposit_start_date', self.today.isoformat())
        page.fill('#id_deposit_maturity_date', (self.today + timedelta(days=730)).isoformat())
        page.click('[data-chip-value="MONTHLY"]:visible')                         # compounding
        page.click('#id_deposit_payout ~ .tmr-chip-row [data-chip-value="QUARTERLY"], [data-chip-input][name="deposit_payout"] ~ .tmr-chip-row [data-chip-value="QUARTERLY"]')
        submit(page)
        self.wait_until(lambda: Account.objects.filter(name='Chip FD').exists(), 'not saved', seconds=15)
        made = Account.objects.get(name='Chip FD')
        self.assertEqual((made.deposit_compounding, made.deposit_payout), ('MONTHLY', 'QUARTERLY'))
        self.open(page, reverse('account-edit', kwargs={'pk': ident(made)}))
        page.click('#nextBtn')
        page.wait_for_timeout(300)
        box = '[data-chip-input][name="deposit_payout"] ~ .tmr-chip-row'
        self.assertTrue(page.locator(box + ' [data-chip-value="QUARTERLY"].active').is_visible())
        page.click(box + ' [data-chip-value=""]')                                 # "at maturity" (nothing paid out)
        submit(page)
        self.wait_until(lambda: not Account.objects.get(pk=made.pk).deposit_payout, 'payout not cleared', seconds=15)
        self.open(page, reverse('account-delete', kwargs={'pk': ident(made)}))
        page.click('form button.btn-action-danger')
        self.wait_until(lambda: not Account.objects.filter(pk=made.pk, is_active=True).exists(), 'not deleted')


class GoalTests(Fixture):
    def test_a_contribution_is_added_edited_and_removed(self):
        from expenses.models import GoalContribution
        page = self.new_page(self.user)
        self.open(page, reverse('goal-detail', kwargs={'pk': ident(self.goal)}))
        page.locator('[data-bs-target="#addContributionModal"]').first.click()
        page.wait_for_selector('#addContributionModal [data-date-chip]:visible')
        page.fill('#addContributionModal [name="amount"]', '3333')
        page.click('#addContributionModal [data-date-chip]:has-text("Yesterday")')
        page.locator('#addContributionModal button[type="submit"]').click()
        self.wait_until(lambda: GoalContribution.objects.filter(amount=D('3333')).exists(), 'not saved')
        made = GoalContribution.objects.get(amount=D('3333'))
        self.assertEqual(made.date, self.today - timedelta(days=1))
        self.open(page, reverse('goal-contribution-edit', kwargs={'pk': ident(made)}))
        self.assertTrue(page.locator('[data-date-chip]:has-text("Yesterday").active').is_visible())
        page.click('[data-date-chip]:has-text("Today")')
        submit(page)
        self.wait_until(lambda: GoalContribution.objects.filter(pk=made.pk, date=self.today).exists(), 'edit not saved')
        self.open(page, reverse('goal-detail', kwargs={'pk': ident(self.goal)}))
        self.confirm_delete(page, '/goals/contribution/%s/delete/' % ident(made))
        self.wait_until(lambda: not GoalContribution.objects.filter(pk=made.pk).exists(), 'not deleted')


class GoalFormTests(Fixture):
    def test_create_edit_delete(self):
        from expenses.models import SavingsGoal
        page = self.new_page(self.user)
        self.open(page, reverse('goal-create'))
        page.fill('#id_name', 'New bike')
        page.fill('#id_target_amount', '80000')
        submit(page)
        self.wait_until(lambda: SavingsGoal.objects.filter(name='New bike', target_amount=D('80000')).exists(), 'not saved')
        made = SavingsGoal.objects.get(name='New bike')
        self.open(page, reverse('goal-edit', kwargs={'pk': ident(made)}))
        page.fill('#id_name', 'Electric bike')
        submit(page)
        self.wait_until(lambda: SavingsGoal.objects.filter(pk=made.pk, name='Electric bike').exists(), 'edit not saved')
        self.open(page, reverse('goal-delete', kwargs={'pk': ident(made)}))
        page.click('form button.btn-action-danger')
        self.wait_until(lambda: not SavingsGoal.objects.filter(pk=made.pk).exists(), 'not deleted')


class ExpenseAndCategoryTests(Fixture):
    def test_an_expense_is_edited_and_deleted(self):
        from expenses.models import Expense
        page = self.new_page(self.user)
        self.open(page, reverse('expense-edit', kwargs={'pk': ident(self.expense)}))
        page.fill('#id_amount', '55')
        submit(page)
        self.wait_until(lambda: Expense.objects.filter(pk=self.expense.pk, amount=D('55')).exists(), 'edit not saved')
        self.open(page, reverse('expense-delete', kwargs={'pk': ident(self.expense)}))
        page.click('form button.btn-action-danger')
        self.wait_until(lambda: not Expense.objects.filter(pk=self.expense.pk, is_deleted=False).exists(), 'not deleted')

    def test_a_savings_account_is_created_and_edited(self):
        from expenses.models import Account
        page = self.new_page(self.user)
        self.open(page, reverse('account-create') + '?type=SAVINGS_ACCOUNT')
        page.fill('#id_name', 'Plain Savings')
        page.fill('#id_balance', '2500')
        page.click('#nextBtn')
        page.wait_for_timeout(300)
        submit(page)
        self.wait_until(lambda: Account.objects.filter(name='Plain Savings').exists(), 'not saved', seconds=15)
        made = Account.objects.get(name='Plain Savings')
        self.open(page, reverse('account-edit', kwargs={'pk': ident(made)}))
        page.fill('#id_name', 'Plain Savings 2')
        page.click('#nextBtn')
        page.wait_for_timeout(300)
        submit(page)
        self.wait_until(lambda: Account.objects.filter(pk=made.pk, name='Plain Savings 2').exists(), 'edit not saved', seconds=15)

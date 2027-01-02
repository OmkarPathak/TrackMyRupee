"""Every one-line field is as tall as a button on a phone (40px) and as it always was on a computer (38px), in every form, every
dialog and every step that is not open yet. A field of another height is named with its page."""
from datetime import timedelta
from decimal import Decimal as D

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from expenses.models import Expense, Holding, Income, RecurringTransaction, SavingsGoal, Transfer

from .base import E2ETestCase, make_account, make_user
from .loan_helpers import make_loan

# Each field is shown first (its dialog, tab or step opened by hand), so what is closed when the page loads is measured too.
MEASURE = """() => {
  const all = [...document.querySelectorAll('input.form-control, .form-select, .tmr-money-cur, .tmr-custom-date-input')].filter(e =>
    !e.matches('[type=file], [type=color], [type=hidden], .form-control-sm, .form-select-sm, .border-0, .tmr-search-input') && !e.closest('.tmr-money-cur > *, .searchable-select-dropdown')
    && !(e.tagName === 'SELECT' && e.closest('.searchable-select-wrapper, .tmr-chip-select, .tmr-money-cur')));
  const sizes = [];
  for (const e of all) {
    for (let up = e; up && up !== document.body; up = up.parentElement) {
      up.hidden = false;
      if (getComputedStyle(up).display === 'none') up.style.setProperty('display', 'block', 'important');
      if (up.tagName === 'DETAILS') up.open = true;
    }
    const box = e.getBoundingClientRect();
    if (box.width) sizes.push([e.name || e.id || e.className, Math.round(box.height)]);
  }
  return sizes;
}"""


@override_settings(FAMILY_ENABLED=True)
class FieldHeightTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = user = make_user('fields')
        today = timezone.localdate()
        bank = make_account(user, 'HDFC Savings')
        other = make_account(user, 'Cash', 'CASH_WALLET', 2000)
        demat = make_account(user, 'Zerodha', 'DEMAT', 0)
        loan = make_loan(user)
        spent = Expense.objects.create(user=user, account=bank, amount=D('450'), date=today, category='Food', description='Lunch', currency='₹')
        got = Income.objects.create(user=user, account=bank, amount=D('9000'), date=today, source='Salary', currency='₹')
        moved = Transfer.objects.create(user=user, from_account=bank, to_account=other, amount=D('300'), date=today)
        goal = SavingsGoal.objects.create(user=user, name='Trip', target_amount=D('50000'), currency='₹')
        held = Holding.objects.create(account=demat, instrument_name='Infosys', units=D('10'), avg_cost=D('1400'), instrument_type='EQUITY', currency='₹')
        plan = RecurringTransaction.objects.create(user=user, account=bank, transaction_type='EXPENSE', amount=D('499'), description='Netflix',
                                                   category='Bills', frequency='MONTHLY', start_date=today - timedelta(days=3), currency='₹')
        from expenses.family import households
        households.create_household(user)
        at = lambda name, thing: reverse(name, args=[thing.pk])
        self.pages = {
            'entries': [reverse('expense-create'), at('expense-edit', spent), reverse('income-create'), at('income-edit', got), reverse('transfer-create'),
                        at('transfer-edit', moved), reverse('recurring-create'), at('recurring-edit', plan), reverse('upload'), reverse('category-create')],
            'worth': [reverse('account-create'), at('account-edit', bank), at('account-edit', demat), at('account-reconcile', bank), at('account-close', bank),
                      at('account-detail', bank), reverse('holding-create-global'), at('holding-detail', held), reverse('capital-event-create'),
                      reverse('goal-create'), at('goal-edit', goal), at('goal-detail', goal)],
            'rest': [reverse('loan-create'), at('loan-edit', loan), at('loan-detail', loan), reverse('budget'), reverse('profile-settings'), reverse('currency-settings'),
                     reverse('language-settings'), reverse('account_change_password'), reverse('family-home'), reverse('family-inventory'), reverse('family-emergency'), reverse('onboarding'), reverse('contact')],
        }

    def measure(self, page, paths, height):
        seen, wrong = 0, {}
        for path in paths:
            self.open(page, path)
            page.wait_for_timeout(250)                                             # (the pickers and the currency boxes are drawn by scripts)
            sizes = page.evaluate(MEASURE)
            seen += len(sizes)
            odd = [f'{name}: {h}' for name, h in sizes if h != height]
            if odd:
                wrong[path] = odd
        self.assertFalse(wrong, f'not {height}px: {wrong}')
        return seen

    def check(self, part, at_least):
        phone = self.measure(self.new_page(self.user, phone=True), self.pages[part], 40)
        self.assertGreater(phone, at_least)

    def test_entries(self):
        self.check('entries', 20)

    def test_what_is_owned(self):
        self.check('worth', 20)

    def test_loans_budgets_and_settings(self):
        self.check('rest', 15)

    def test_signing_in(self):
        page = self.new_page(phone=True)
        self.assertGreater(self.measure(page, [reverse('account_login'), reverse('account_signup'), reverse('account_reset_password')], 40), 4)

    def test_a_computer_keeps_its_own(self):
        page = self.new_page(self.user)
        self.measure(page, [reverse('income-create'), reverse('transfer-create'), reverse('goal-create'), reverse('loan-create'), reverse('profile-settings')], 38)

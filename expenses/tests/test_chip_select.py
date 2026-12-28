"""Chips over a short list of choices: the <select> underneath is unchanged, so what a form sends, saves and validates is too."""
import re
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from expenses.chip_select import ChipSelect
from expenses.forms import IncomeForm, LoanForm, RecurringTransactionForm
from expenses.models import Account, CapitalEvent, Expense, Income, Loan, RecurringTransaction, UserProfile


def select_of(html, name):
    return re.search(r'<select[^>]*name="%s"[^>]*>.*?</select>' % name, html, re.S).group(0)


class WidgetTests(SimpleTestCase):
    choices = [('', '---'), ('A', 'Alpha'), ('B', 'Beta'), ('C', 'Gamma'), ('D', 'Delta')]

    def draw(self, value='B', **kw):
        return ChipSelect({'onchange': 'go()', 'id': 'id_x'}, choices=self.choices, **kw).render('x', value, {'id': 'id_x'})

    def test_a_new_form_lights_the_option_a_browser_would_show(self):
        html = ChipSelect(choices=[('A', 'Alpha'), ('B', 'Beta')]).render('x', None, {'id': 'id_x'})
        self.assertRegex(html, r'tmr-chip active"[^>]*data-chip-value="A"')
        blank = ChipSelect(choices=[('', '---'), ('A', 'Alpha')]).render('x', None, {'id': 'id_x'})
        self.assertNotIn('active', blank)               # (an empty first option is what the browser shows: nothing is lit)

    def test_the_select_is_kept_whole(self):
        html = self.draw()
        select = select_of(html, 'x')
        self.assertIn('id="id_x"', select)
        self.assertIn('onchange="go()"', select)
        self.assertEqual(re.findall(r'<option value="([^"]*)"', select), ['', 'A', 'B', 'C', 'D'])
        self.assertIn('<option value="B" selected>', select)
        self.assertIn('hidden', select)

    def test_a_chip_per_choice_with_the_chosen_one_lit(self):
        html = self.draw()
        values = re.findall(r'data-chip-value="([^"]*)"', html)
        self.assertEqual(values, ['A', 'B', 'C', 'D'])                  # (the blank choice is not a chip)
        self.assertRegex(html, r'tmr-chip active" role="radio" aria-checked="true" tabindex="0" data-chip-value="B"')

    def test_nothing_is_lit_for_no_value(self):
        self.assertNotIn('tmr-chip active', self.draw(value=''))

    def test_the_rest_wait_under_more(self):
        html = self.draw(value='A', primary=('A', 'B'))
        self.assertEqual(len(re.findall(r'd-none" role="radio"', html)), 2)       # C and D hidden
        self.assertIn('data-chip-more', html)

    def test_more_is_open_when_a_hidden_choice_is_chosen(self):
        html = self.draw(value='D', primary=('A', 'B'))
        self.assertEqual(len(re.findall(r'd-none" role="radio"', html)), 0)
        self.assertIn('aria-expanded="true"', html)

    def test_the_primary_order_is_kept(self):
        html = self.draw(primary=('C', 'A'))
        self.assertEqual(re.findall(r'data-chip-value="([^"]*)"', html), ['C', 'A', 'B', 'D'])

    def test_it_does_not_ask_the_browser_to_require_a_hidden_field(self):
        self.assertNotIn('required', select_of(self.draw(), 'x'))


class FormTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('chipper', password='pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', currency='₹', has_seen_tutorial=True, consent_granted=True)
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        self.account = Account.objects.create(user=self.user, name='HDFC', account_type='SAVINGS_ACCOUNT', balance=Decimal('1000'), currency='₹')

    def page(self, name, *args):
        return self.client.get(reverse(name, args=args)).content.decode()

    def test_the_forms_use_chips_and_keep_every_select(self):
        income = self.page('income-create')
        self.assertIn('data-chip-select', income)
        self.assertEqual([v.replace('&amp;', '&') for v in re.findall(r'<option value="([^"]+)"', select_of(income, 'source_type'))],
                         [v for v, _ in Income.SOURCE_TYPE_CHOICES])
        self.assertIn('id="id_source_type"', income)
        loan = self.client.get(reverse('loan-create') + '?quick=1').content.decode()
        self.assertEqual(re.findall(r'<option value="([^"]+)"', select_of(loan, 'loan_type')), [v for v, _ in Loan._meta.get_field('loan_type').choices])
        recurring = self.page('recurring-create')
        self.assertIn('onchange="toggleFields()"', select_of(recurring, 'transaction_type'))
        self.assertIn('onchange="toggleMonthlyOptions()"', select_of(recurring, 'frequency'))
        self.assertEqual(re.findall(r'<option value="([^"]+)"', select_of(recurring, 'frequency')),
                         [v for v, _ in RecurringTransaction.FREQUENCY_CHOICES])

    def test_phase_three_fields_are_chips_over_the_same_selects(self):
        big = self.page('capital-event-create')
        self.assertIn('id="id_subtype"', select_of(big, 'subtype'))
        self.assertEqual(re.findall(r'<option value="([^"]*)"', select_of(big, 'subtype')), [v for v, _ in CapitalEvent.SUBTYPE_CHOICES if v != 'investment_loss'])
        self.assertIn('data-chip-value="large_purchase"', big)
        recurring = self.page('recurring-create')
        self.assertEqual(re.findall(r'<option value="([^"]*)"', select_of(recurring, 'payment_method')), [v for v, _ in Expense.PAYMENT_OPTIONS])
        self.assertNotIn('payment-method-item', recurring)
        account = self.page('account-create')
        for name in ('deposit_compounding', 'deposit_payout'):
            self.assertIn('data-chip-input', select_of(account, name), name)
        self.assertIn('data-chip-value=""', account)       # "at maturity" is an answer too, so the empty choice is a chip

    def test_an_income_saves_the_same_as_before(self):
        response = self.client.post(reverse('income-create'), {
            'date': '2026-12-01', 'amount': '500', 'currency': '₹', 'account': self.account.pk, 'source_type': 'Freelance / Consulting',
            'description': 'a job'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Income.objects.get().source_type, 'Freelance / Consulting')

    def test_a_missing_choice_is_still_refused_by_the_form(self):
        form = IncomeForm(data={'date': '2026-12-01', 'amount': '5', 'currency': '₹', 'account': self.account.pk}, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn('source_type', form.errors)

    def test_a_choice_that_is_not_offered_is_still_refused(self):
        form = LoanForm(data={'name': 'L', 'loan_type': 'YACHT', 'initial_principal': '1', 'duration_months': '12', 'start_date': '2026-12-01',
                              'currency': '₹', 'interest_rate': '8'}, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn('loan_type', form.errors)

    def test_an_edit_shows_the_saved_choice(self):
        income = Income.objects.create(user=self.user, account=self.account, date=date(2026, 12, 1), amount=Decimal('5'), base_amount=Decimal('5'),
                                       currency='₹', source_type='Rental Income', source='Rental Income')
        html = self.page('income-edit', income.pk)
        self.assertRegex(html, r'tmr-chip( tmr-chip--tile)? active" role="radio" aria-checked="true" tabindex="0" data-chip-value="Rental Income"')
        self.assertIn('<option value="Rental Income" selected>', select_of(html, 'source_type'))


class DateChipTests(TestCase):
    def setUp(self):
        from django.utils import timezone
        self.today = timezone.localdate()

    def draw(self, value):
        from expenses.chip_select import DateChipInput
        return DateChipInput().render('date', value, {'id': 'id_date'})

    def test_the_input_is_unchanged(self):
        html = self.draw(self.today)
        self.assertRegex(html, r'<input type="date" name="date" value="%s" class="tmr-date-overlay" id="id_date"' % self.today.isoformat())

    def test_today_and_yesterday_chips_with_the_matching_one_lit(self):
        from datetime import timedelta
        html = self.draw(self.today)
        self.assertRegex(html, r'tmr-flow-cat active" data-date-chip="%s" aria-pressed="true">Today' % self.today.isoformat())
        self.assertIn('data-date-chip="%s" aria-pressed="false">Yesterday' % (self.today - timedelta(days=1)).isoformat(), html)

    def test_another_date_lights_the_pick_chip_only(self):
        html = self.draw('2020-01-01')
        self.assertNotIn('aria-pressed="true"', html)
        self.assertIn('tmr-flow-cat tmr-date-pick active', html)
        self.assertIn('Pick date', html)

    def test_the_four_forms_have_them(self):
        from expenses.forms import CapitalEventForm, GoalContributionForm, IncomeForm, TransferForm
        for form in (IncomeForm, GoalContributionForm, TransferForm, CapitalEventForm):
            self.assertIn('data-date-chips', str(form(user=None)['date']), form.__name__)


class TransferShortcutTests(TestCase):
    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        cache.clear()
        self.user = User.objects.create_user('shortcut', password='pw')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', currency='₹', has_seen_tutorial=True, consent_granted=True)
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        make = lambda n, t: Account.objects.create(user=self.user, name=n, account_type=t, balance=Decimal('100000'), currency='₹')
        self.hdfc, self.sbi, self.fund, self.ppf = make('HDFC', 'SAVINGS_ACCOUNT'), make('SBI', 'SAVINGS_ACCOUNT'), make('Nifty', 'MUTUAL_FUND'), make('PPF', 'PPF')
        from expenses.models import Transfer
        today = timezone.localdate()
        for days, source, target, amount in ((9, self.hdfc, self.fund, '5000'), (6, self.hdfc, self.fund, '10000'), (5, self.hdfc, self.fund, '5000'),
                                             (3, self.sbi, self.hdfc, '25000'), (1, self.hdfc, self.ppf, '12500')):
            Transfer.objects.create(user=self.user, from_account=source, to_account=target, amount=Decimal(amount), converted_amount=Decimal(amount),
                                    date=today - timedelta(days=days))

    def shortcuts(self):
        return self.client.get(reverse('transfer-create')).context['transfer_shortcuts']

    def test_recent_pairs_newest_first(self):
        pairs = self.shortcuts()['pairs']
        self.assertEqual([p['label'] for p in pairs], ['HDFC → PPF', 'SBI → HDFC', 'HDFC → Nifty'])

    def test_often_to_by_count(self):
        often = [d['name'] for d in self.shortcuts()['often']]
        self.assertEqual(often[0], 'Nifty')
        self.assertEqual(set(often), {'Nifty', 'PPF', 'HDFC'})

    def test_amounts_used_for_a_pair_without_repeats_newest_first(self):
        amounts = self.shortcuts()['amounts']
        self.assertEqual(amounts[f'{self.hdfc.pk}|{self.fund.pk}'], ['5000', '10000'])
        self.assertEqual(amounts[f'{self.hdfc.pk}|{self.ppf.pk}'], ['12500'])

    def test_nothing_for_someone_with_no_transfers(self):
        from expenses.models import Transfer
        Transfer.objects.all().delete()
        self.assertEqual(self.shortcuts(), {'pairs': [], 'often': [], 'amounts': {}})
        self.assertNotIn('id="recentPairs"', self.client.get(reverse('transfer-create')).content.decode())

    def test_the_page_shows_them_and_a_transfer_still_saves(self):
        from expenses.models import Transfer
        html = self.client.get(reverse('transfer-create')).content.decode()
        self.assertIn('id="recentPairs"', html)
        self.assertIn('data-often-to=', html)
        self.assertIn('id="allocCutoff"', html)
        before = Transfer.objects.count()
        response = self.client.post(reverse('transfer-create'), {
            'date': '2026-12-01', 'amount': '5000', 'from_account': self.hdfc.pk, 'to_account': self.sbi.pk, 'description': ''})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Transfer.objects.count(), before + 1)

    def test_an_edit_does_not_offer_them(self):
        from expenses.models import Transfer
        transfer = Transfer.objects.first()
        html = self.client.get(reverse('transfer-edit', args=[transfer.pk])).content.decode()
        self.assertNotIn('id="recentPairs"', html)

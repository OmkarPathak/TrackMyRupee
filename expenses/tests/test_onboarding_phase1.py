"""Onboarding data integrity and tap safety: nothing invented, amounts capped, a repeated tap changes nothing."""
import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from expenses.models import Account, Expense, Income, OnboardingState, RecurringTransaction
from expenses.onboarding_v2 import MAX_ONBOARDING_AMOUNT


class OnboardingPhase1Tests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='ob1', password='pw12345!')
        self.client = Client()
        self.client.login(username='ob1', password='pw12345!')
        self.url = reverse('onboarding')

    def post(self, **body):
        return self.client.post(self.url, json.dumps(body), content_type='application/json')

    def test_page_starts_with_no_invented_values(self):
        resp = self.client.get(self.url)
        state = resp.context['state_json']
        self.assertEqual(state['bank_chip'], '')
        self.assertEqual(state['salary_amount'], '')
        self.assertEqual(state['balance_now'], '')
        html = resp.content.decode()
        self.assertNotIn('choice-chip selected', html)
        self.assertIn('tmr-chip choice-chip', html)
        self.assertIn('chips-row tmr-chip-select', html)
        self.assertIn('placeholder="e.g. 50,000"', html)
        self.assertIn('placeholder="e.g. 35,000"', html)

    def test_skipping_an_empty_step_two_creates_nothing(self):
        self.assertTrue(self.post(action='step2', skip=True).json()['success'])
        self.assertEqual(Account.objects.filter(user=self.user).count(), 0)
        self.assertEqual(Income.objects.filter(user=self.user).count(), 0)
        self.assertEqual(RecurringTransaction.objects.filter(user=self.user).count(), 0)
        self.assertTrue(OnboardingState.objects.get(user=self.user).step2_skipped)

    def test_money_without_an_account_is_refused_and_changes_nothing(self):
        for body in ({'salary_amount': '50000'}, {'balance_now': '1000'}):
            data = self.post(action='step2', payday=25, **body).json()
            self.assertFalse(data['success'])
            self.assertEqual(data['error'], 'Pick the account this money is in.')
        self.assertEqual(Account.objects.filter(user=self.user).count(), 0)
        self.assertEqual(Income.objects.filter(user=self.user).count(), 0)

    def test_an_account_alone_is_fine(self):
        self.assertTrue(self.post(action='step2', payday=25, bank_choice='HDFC').json()['success'])
        self.assertEqual(Account.objects.filter(user=self.user, name='HDFC Savings Account').count(), 1)
        self.assertEqual(Income.objects.filter(user=self.user).count(), 0)

    def test_step_two_amounts_above_the_limit_are_refused(self):
        for body in ({'salary_amount': '100000001'}, {'balance_now': '999999999999'}):
            data = self.post(action='step2', payday=25, bank_choice='SBI', **body).json()
            self.assertFalse(data['success'])
        self.assertEqual(Account.objects.filter(user=self.user).count(), 0)

    def test_the_limit_itself_is_allowed(self):
        data = self.post(action='step2', payday=25, bank_choice='SBI', balance_now=str(MAX_ONBOARDING_AMOUNT)).json()
        self.assertTrue(data['success'])

    def test_first_expense_above_the_limit_is_refused(self):
        self.post(action='step2', payday=25, bank_choice='SBI')
        resp = self.post(action='step3_confirm', amount='100000001', description='x', category='Food')
        self.assertFalse(resp.json()['success'])
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 0)

    def test_repeating_the_first_expense_confirm_keeps_one_expense(self):
        self.post(action='step2', payday=25, bank_choice='SBI', balance_now='35000')
        for _ in range(2):
            data = self.post(action='step3_confirm', amount='450', description='Swiggy dinner', category='Food').json()
            self.assertTrue(data['success'])
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Account.objects.get(user=self.user).balance, Decimal('34550.00'))

    def test_footer_puts_back_skip_and_primary_in_that_order(self):
        html = self.client.get(self.url).content.decode()
        self.assertLess(html.index('id="backBtn"'), html.index('id="skipLink"'))
        self.assertLess(html.index('id="skipLink"'), html.index('id="primaryBtn"'))
        self.assertIn("'skip-centered'", html)

    def test_final_screen_left_this_month_card_starts_hidden_and_is_shown_only_with_a_salary(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn('id="finalLeftCard" style="display: none;"', html)
        self.assertIn("document.getElementById('finalLeftCard').style.display = 'none'", html)


class OnboardingLanguageCurrencyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='ob0', password='pw12345!')
        self.client = Client()
        self.client.login(username='ob0', password='pw12345!')
        self.url = reverse('onboarding')

    def post(self, **body):
        return self.client.post(self.url, json.dumps(body), content_type='application/json')

    def test_a_new_person_starts_on_the_language_and_currency_screen(self):
        resp = self.client.get(self.url)
        state = resp.context['state_json']
        self.assertEqual((state['current_step'], state['language'], state['currency']), (0, 'en', '₹'))
        html = resp.content.decode()
        for needle in ('id="step0Panel"', 'data-lang="hi"', 'data-lang="mr"', 'data-currency="$"', 'id="currencyMoreBtn"'):
            self.assertIn(needle, html)

    def test_choosing_a_language_saves_it_and_stays_on_screen_zero(self):
        self.assertTrue(self.post(action='step0', language='hi', currency='₹', proceed=False).json()['success'])
        profile = self.user.profile.__class__.objects.get(user=self.user)
        self.assertEqual(profile.language, 'hi')
        self.assertEqual(OnboardingState.objects.get(user=self.user).current_step, 0)

    def test_continue_saves_language_and_currency_and_moves_to_step_one(self):
        data = self.post(action='step0', language='mr', currency='$', proceed=True).json()
        self.assertEqual(data['step'], 1)
        profile = self.user.profile.__class__.objects.get(user=self.user)
        self.assertEqual((profile.language, profile.currency), ('mr', '$'))
        self.assertEqual(OnboardingState.objects.get(user=self.user).current_step, 1)

    def test_values_that_are_not_offered_are_ignored(self):
        self.post(action='step0', language='xx', currency='ZZZ', proceed=True)
        profile = self.user.profile.__class__.objects.get(user=self.user)
        self.assertEqual((profile.language, profile.currency), ('en', '₹'))

    def test_repeating_continue_never_sends_a_later_step_back(self):
        self.post(action='step0', language='en', currency='₹', proceed=True)
        self.post(action='step1', persona='SALARIED')
        self.post(action='step0', language='en', currency='₹', proceed=True)
        self.assertEqual(OnboardingState.objects.get(user=self.user).current_step, 2)

    def test_other_currencies_get_the_symbol_and_a_generic_limit_message(self):
        self.post(action='step0', language='en', currency='£', proceed=True)
        resp = self.client.get(self.url + '?force=true')
        state = resp.context['state_json']
        self.assertEqual(state['currency'], '£')
        self.assertEqual(state['over_limit_msg'], 'That amount is too large. Check it.')
        self.assertIn('<span class="tmr-money-sym" aria-hidden="true">£</span>', resp.content.decode())
        data = self.post(action='step2', payday=25, bank_choice='SBI', salary_amount='100000001').json()
        self.assertEqual(data['error'], 'That amount is too large. Check it.')

    def test_the_page_receives_its_saved_state_as_an_object_not_a_string(self):
        import re
        self.post(action='step0', language='en', currency='₹', proceed=True)
        html = self.client.get(self.url).content.decode()
        for ident in ('initial-state-data',):
            raw = re.search(r'<script id="%s" type="application/json">(.*?)</script>' % ident, html, re.S).group(1)
            self.assertIsInstance(json.loads(raw), dict)
        state = json.loads(re.search(r'<script id="initial-state-data" type="application/json">(.*?)</script>', html, re.S).group(1))
        self.assertEqual(state['current_step'], 1)

    def test_the_page_offers_the_25th_and_then_the_saved_payday(self):
        self.assertEqual(self.client.get(self.url).context['state_json']['salary_day'], 25)
        self.post(action='step0', language='en', currency='₹', proceed=True)
        self.post(action='step2', payday=7, bank_choice='SBI')
        self.assertEqual(self.client.get(self.url).context['state_json']['salary_day'], 7)


class OnboardingFirstExpenseCategoryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='ob2', password='pw12345!')
        self.client = Client()
        self.client.login(username='ob2', password='pw12345!')

    def parse(self, text, **extra):
        return self.client.post(reverse('parse-expense'), json.dumps({'text': text, **extra}),
                                content_type='application/json').json()['data']

    def test_chai_is_food_for_someone_who_has_the_starter_category(self):
        data = self.parse('chai 20', closest_category=True)
        self.assertEqual(data['category'], 'Food')

    def test_an_unmatched_name_falls_back_to_the_parsers_own_category(self):
        data = self.parse('uber 150', closest_category=True)
        self.assertEqual(data['category'], 'Transport')

    def test_the_normal_composer_still_leaves_an_unmatched_category_to_the_person(self):
        self.assertIsNone(self.parse('chai 20')['category'])

    def test_closest_category_helper(self):
        from expenses.composer import closest_category
        cats = ['Food', 'Shopping', 'Bills']
        self.assertEqual(closest_category('Dining Out', cats), 'Food')
        self.assertEqual(closest_category('Groceries', cats), 'Food')
        self.assertEqual(closest_category('shopping', cats), 'Shopping')
        self.assertIsNone(closest_category('Transport', cats))
        self.assertIsNone(closest_category('', cats))


class OnboardingPhase2Tests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='ob3', password='pw12345!')
        self.client = Client()
        self.client.login(username='ob3', password='pw12345!')

    def test_no_bottom_nav_or_plus_button_during_setup(self):
        html = self.client.get(reverse('onboarding')).content.decode()
        self.assertNotIn('mobile-bottom-nav', html)
        self.assertNotIn('id="global-fab"', html)

    def test_balance_label_and_hint(self):
        html = self.client.get(reverse('onboarding')).content.decode()
        self.assertIn('Balance today', html)
        self.assertNotIn('Balance now', html)
        self.assertIn('before the expense you log next', html)

    def test_final_screen_has_no_checklist(self):
        html = self.client.get(reverse('onboarding')).content.decode()
        self.assertNotIn('checklistRowsContainer', html)
        self.assertNotIn('NEXT STEPS', html)
        self.assertIn('Choose your dashboard', html)

    def test_started_event_is_recorded_once(self):
        from expenses.models import OnboardingEvent
        for _i in range(3):
            self.client.get(reverse('onboarding'))
        self.assertEqual(OnboardingEvent.objects.filter(user=self.user, event='onboarding_started').count(), 1)

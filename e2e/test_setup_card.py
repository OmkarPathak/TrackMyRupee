"""The "Finish setting up" card on a brand-new account: its Start button takes them to the step."""
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase


class SetupCardTests(E2ETestCase):
    def new_person(self, view):
        from expenses import onboarding_v2
        from expenses.models import UserProfile
        user = User.objects.create_user('newcomer', 'newcomer@example.com', 'pass12345!')
        UserProfile.objects.get_or_create(user=user)
        UserProfile.objects.filter(user=user).update(
            dashboard_view=view, onboarding_completed_at=timezone.now(), has_seen_tutorial=True, app_tour_pending=False,
            consent_granted=True, prompt_state={'cookie': {'choice': 'declined'}})
        user = User.objects.get(pk=user.pk)
        state = onboarding_v2.get_or_create_onboarding_state(user)     # skipped everything in the welcome
        state.step2_skipped = state.step3_skipped = True
        state.save()
        from expenses.models import Account
        Account.objects.create(user=user, name='Cash', account_type='CASH_WALLET', balance=100, currency='₹')
        from expenses.models import Income
        Income.objects.create(user=user, date=timezone.localdate(), amount=100, source='Salary', source_type='Salary')
        UserProfile.objects.filter(user=user).update(salary_date=5)
        return User.objects.get(pk=user.pk)

    def start(self, view, phone):
        page = self.new_page(self.new_person(view), phone=phone)
        self.open(page, reverse('home'))
        page.locator('#setup-card .btn-action-primary').click()
        # the first step left: log an expense, over the page they are on
        page.wait_for_selector('#tmr-day-drawer.show:not(.showing) #tmr-quick-input')
        self.assertIn(reverse('home'), page.url)
        page.fill('#tmr-quick-input', 'petrol 500 cash')
        page.press('#tmr-quick-input', 'Enter')
        page.wait_for_selector('#tmr-add', state='visible')
        if page.locator('[data-row="category"] .is-unsure').count():
            page.locator('[data-field="category"] [data-pills] button').first.click()
        page.click('#tmr-add')
        # the card has moved on to the next step
        page.wait_for_selector('#setup-card .btn-action-primary:not([data-day-drawer])')

    def test_a_client_payment_opens_the_income_sheet(self):
        from expenses.models import Expense, UserProfile
        user = self.new_person('SIMPLE')
        UserProfile.objects.filter(user=user).update(persona='FREELANCER')
        Expense.objects.create(user=user, date=timezone.localdate(), amount=10, description='Tea', category='Food')
        page = self.new_page(User.objects.get(pk=user.pk))
        self.open(page, reverse('home'))
        page.locator('#setup-card .btn-action-primary').click()
        page.wait_for_selector('#tmr-money-sheet.show:not(.showing) [data-kind="income"]:not([hidden])')
        self.assertIn(reverse('home'), page.url)

    def test_start_opens_the_step_from_the_simple_dashboard_on_a_phone(self):
        self.start('SIMPLE', True)

    def test_start_opens_the_step_from_the_detailed_dashboard_on_a_computer(self):
        self.start('DETAILED', False)

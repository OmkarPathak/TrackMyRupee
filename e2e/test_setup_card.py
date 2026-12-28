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
        page.wait_for_url('**/expenses/add/**')                        # the first step left: log an expense
        page.wait_for_selector('input[placeholder*="swiggy"] >> visible=true')   # the quick entry box

    def test_start_opens_the_step_from_the_simple_dashboard_on_a_phone(self):
        self.start('SIMPLE', True)

    def test_start_opens_the_step_from_the_detailed_dashboard_on_a_computer(self):
        self.start('DETAILED', False)

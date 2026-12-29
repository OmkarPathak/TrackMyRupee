"""Phase 9: the second audit's findings (copy, translations, one look for form errors, small targets, onboarding)."""
from datetime import timedelta

from django.template import Context, Template
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone, translation

from expenses.models import Notification, UserProfile
from expenses.tests.family_base import make_user


def _login(client, name='p9', **profile):
    user = make_user(name)
    UserProfile.objects.filter(user=user).update(has_seen_tutorial=True, consent_granted=True, **profile)
    client.force_login(user)
    return user


class NotificationTimeTests(TestCase):
    def test_a_notification_under_a_minute_old_says_just_now(self):
        user = _login(self.client)
        Notification.objects.create(user=user, title='Rent is due', message='Soon', notification_type='RECURRING')
        self.assertContains(self.client.get(reverse('notification-list')), 'Just now')

    def test_an_older_one_says_how_long_ago(self):
        user = _login(self.client)
        note = Notification.objects.create(user=user, title='Old', message='Old one')
        Notification.objects.filter(pk=note.pk).update(created_at=timezone.now() - timedelta(hours=3))
        response = self.client.get(reverse('notification-list'))
        self.assertRegex(response.content.decode(), r'3[\s\xa0]hours ago')
        self.assertNotContains(response, 'Just now')

    def test_just_now_filter(self):
        tpl = Template('{% load digit_filters %}{{ when|is_just_now }}')
        self.assertEqual(tpl.render(Context({'when': timezone.now()})), 'True')
        self.assertEqual(tpl.render(Context({'when': timezone.now() - timedelta(minutes=2)})), 'False')


class CopyAndTranslationTests(TestCase):
    def test_the_tour_says_home_not_dashboard(self):
        from pathlib import Path
        js = Path('static/js/tutorial.js').read_text()
        self.assertIn('Home is your summary', js)
        self.assertNotIn('Dashboard is your summary', js)

    def test_the_loan_setup_labels_are_translated(self):
        from expenses.flows.loan import NewLoanFlowForm
        form = NewLoanFlowForm()
        with translation.override('hi'):
            for name in ('loan_type', 'repayment_type', 'name', 'start_date'):
                label = str(form.fields[name].label)
                self.assertFalse(label.isascii(), f'{name} is still English in Hindi: {label}')
        with translation.override('mr'):
            self.assertFalse(str(form.fields['loan_type'].label).isascii())

    def test_the_category_icon_label_and_search_placeholders_are_translated(self):
        from expenses.forms import CategoryForm
        with translation.override('hi'):
            self.assertFalse(str(CategoryForm().fields['icon'].label).isascii())
            for text in ('Search description...', 'Search accounts...', 'Search subscriptions...'):
                self.assertFalse(translation.gettext(text).isascii(), text)

    def test_the_account_form_names_the_real_button(self):
        _login(self.client)
        html = self.client.get(reverse('account-create')).content.decode()
        self.assertRegex(html, r'(?s)id="submitBtn"[^>]*>\s*Add\s*</button>')
        self.assertNotIn('Click Save Account', html)

    def test_subscription_labels_are_sentence_case(self):
        _login(self.client)
        html = self.client.get(reverse('recurring-create')).content.decode()
        for text in ('Payment source method', 'Create historical records', 'Active subscription'):
            self.assertIn(text, html)
        self.assertNotIn('Account &amp; Details', html)


class FormPagesTests(TestCase):
    def test_every_page_loads_the_shared_form_error_script(self):
        _login(self.client)
        for url in ('goal-create', 'capital-event-create', 'income-create', 'category-create'):
            self.assertContains(self.client.get(reverse(url)), 'js/form_errors.js')

    def test_goal_and_big_purchase_forms_use_the_shared_errors_not_novalidate(self):
        _login(self.client)
        for url in ('goal-create', 'capital-event-create'):
            self.assertNotContains(self.client.get(reverse(url)), 'novalidate')

    def test_goal_page_heading_matches_its_title(self):
        _login(self.client)
        html = self.client.get(reverse('goal-create')).content.decode()
        self.assertIn('Add goal', html)
        self.assertNotIn('New Savings Goal', html)

    def test_big_purchase_has_one_heading_and_a_collapsed_explainer(self):
        _login(self.client)
        html = self.client.get(reverse('capital-event-create')).content.decode()
        self.assertEqual(html.count('<h1'), 1)
        self.assertIn('<details class="tmr-explainer', html)
        self.assertNotIn('<details class="tmr-explainer alert alert-info border-0 rounded-4 mb-4" open', html)

    def test_a_server_side_error_is_still_shown(self):
        _login(self.client)
        response = self.client.post(reverse('goal-create'), {'name': '', 'target_amount': ''})
        self.assertContains(response, 'This field is required.')


class OnboardingCurrencyTests(TestCase):
    def _page(self, currency):
        user = make_user('p9ob' + ('inr' if currency == '₹' else 'usd'))
        self.client.force_login(user)       # (signing in marks a set-up account as seen, so set the state after)
        UserProfile.objects.filter(user=user).update(has_seen_tutorial=False, onboarding_completed_at=None, currency=currency, consent_granted=True)
        response = self.client.get(reverse('onboarding'))
        self.assertEqual(response.status_code, 200, response.get('Location'))
        return response.content.decode()

    def test_indian_banks_and_examples_are_offered_for_rupees(self):
        html = self._page('₹')
        self.assertIn('data-bank="SBI"', html)
        self.assertIn('data-example="chai 20"', html)

    def test_other_currencies_get_no_indian_banks_and_their_own_examples(self):
        html = self._page('$')
        self.assertNotIn('data-bank="SBI"', html)
        self.assertNotIn('data-bank="HDFC"', html)
        self.assertIn('data-bank="Cash"', html)
        self.assertIn('data-bank="Other"', html)
        self.assertIn('data-example="lunch 12"', html)
        self.assertNotIn('data-example="chai 20"', html)

    def test_finishing_without_an_expense_is_offered(self):
        html = self._page('₹')
        self.assertIn('id="finishLaterNote"', html)
        self.assertIn('submitStep3(!parsedExpense)', html)

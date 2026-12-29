"""Pages that had fallen behind the rest of the app: sign-in pages with no template of their own, and small wording and layout faults."""
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from expenses.family.presenters import initials
from expenses.models import PaymentHistory


class SignInPageTests(TestCase):
    def login_without_password(self):
        user = User.objects.create_user('googler', password=None)
        user.profile.consent_granted = True
        user.profile.save()
        self.client.force_login(user, backend='django.contrib.auth.backends.ModelBackend')
        return user

    def test_an_account_with_no_password_sets_one_on_a_page_that_looks_like_the_app(self):
        user = self.login_without_password()
        page = self.client.get(reverse('account_change_password'), follow=True)
        self.assertEqual(page.request['PATH_INFO'], reverse('account_set_password'))
        self.assertTemplateUsed(page, 'base.html')
        self.assertContains(page, f'action="{reverse("account_set_password")}"')
        self.assertNotContains(page, 'Menu:')
        self.client.post(reverse('account_set_password'), {'password1': 'a-Long-one-77', 'password2': 'a-Long-one-77'})
        user.refresh_from_db()
        self.assertTrue(user.check_password('a-Long-one-77'))

    def test_changing_a_password_still_posts_to_its_own_address(self):
        user = User.objects.create_user('riya', password='old-Pass-77')
        self.client.force_login(user, backend='django.contrib.auth.backends.ModelBackend')
        self.assertContains(self.client.get(reverse('account_change_password')), f'action="{reverse("account_change_password")}"')

    def test_a_cancelled_google_sign_in_lands_on_a_page_that_looks_like_the_app(self):
        page = self.client.get(reverse('socialaccount_login_cancelled'))
        self.assertTemplateUsed(page, 'base.html')
        self.assertContains(page, reverse('account_login'))
        self.assertNotContains(page, 'Menu:')


class InitialsTests(SimpleTestCase):
    def test_a_member_with_one_name_gets_letters_from_that_name(self):
        self.assertEqual(initials(User(username='demo_2', first_name='Arjun')), 'AR')
        self.assertEqual(initials(User(username='demo_2', first_name='Arjun', last_name='Shah')), 'AS')
        self.assertEqual(initials(User(username='meera')), 'ME')


class PaymentHistoryTests(TestCase):
    def test_with_no_payments_there_is_a_message_and_no_empty_table(self):
        user = User.objects.create_user('riya', password='pw')
        self.client.force_login(user, backend='django.contrib.auth.backends.ModelBackend')
        page = self.client.get(reverse('payment-history'))
        self.assertContains(page, 'No transaction history found.')
        self.assertNotContains(page, '<table')
        PaymentHistory.objects.create(user=user, order_id='o1', amount=99, tier='PLUS', duration='MONTHLY', status='SUCCESS')
        page = self.client.get(reverse('payment-history'))
        self.assertContains(page, '<table')
        self.assertNotContains(page, 'No transaction history found.')

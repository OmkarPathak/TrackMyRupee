"""Which frame a phone puts round each page (expenses/phone_shell.py): the lit tab, the way back, full-screen forms."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import NoReverseMatch, get_resolver, reverse
from django.utils import timezone

from expenses.models import Account, UserProfile
from expenses.phone_shell import BARE, FORMS, PARENTS


class PhoneShellTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('phone', 'phone@example.com', 'pass12345!')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', has_seen_tutorial=True, consent_granted=True,
                                                                subscription_end_date=timezone.now() + timedelta(days=30))
        self.client.force_login(User.objects.get(pk=self.user.pk))
        self.account = Account.objects.create(user=self.user, name='Salary bank', account_type='SAVINGS_ACCOUNT', balance=100, currency='₹')

    def test_every_page_named_here_exists(self):
        names = {name for name in get_resolver().reverse_dict if isinstance(name, str)}
        self.assertEqual((FORMS | BARE | set(PARENTS)) - names, set())
        for view, _label in PARENTS.values():
            try:
                reverse(view)
            except NoReverseMatch:
                self.fail(f'{view} needs arguments, so it cannot be the page above another one')

    def test_no_page_is_two_kinds(self):
        self.assertEqual(FORMS & set(PARENTS), set())
        self.assertEqual(BARE & (FORMS | set(PARENTS)), set())

    def test_one_tab_is_always_lit(self):
        for name, label in (('home', 'Home'), ('all-transactions', 'Transactions'), ('account-list', 'Accounts'), ('transfer-list', 'Accounts'),
                            ('expense-list', 'More'), ('goal-list', 'More'), ('settings-home', 'More'), ('budget', 'More')):
            with self.subTest(page=name):
                html = self.client.get(reverse(name)).content.decode()
                capsule = html.split('class="mobile-nav-capsule"')[1].split('id="global-fab"')[0]
                lit = [item for item in capsule.split('class="mobile-nav-item')[1:] if item.split('"')[0].split()[-1:] == ['active']]
                self.assertEqual(len(lit), 1)
                self.assertIn(f'<span class="mobile-nav-label">{label}</span>', lit[0])

    def test_an_inner_page_names_the_page_above(self):
        response = self.client.get(reverse('account-detail', args=[self.account.uuid]))
        self.assertContains(response, 'data-phone-kind="sub"')
        self.assertContains(response, f'<a class="phone-bar__back" href="{reverse("account-list")}">')
        response = self.client.get(reverse('account-reconciliation-history', args=[self.account.uuid]))
        self.assertContains(response, f'<a class="phone-bar__back" href="{reverse("account-detail", args=[self.account.uuid])}">')

    def test_a_form_has_its_own_frame_and_no_bar(self):
        for name in ('income-create', 'transfer-create', 'account-create', 'recurring-create', 'goal-create', 'loan-create', 'category-create', 'capital-event-create'):
            with self.subTest(page=name):
                response = self.client.get(reverse(name) + '?quick=1')      # (a first loan otherwise goes to its guided setup)
                self.assertContains(response, 'is-phone-form')
                self.assertContains(response, 'phone-form-head')
                self.assertRegex(response.content.decode(), r'phone-form-(actions|close)')
                self.assertContains(response, 'id="phoneDiscardModal"')
                self.assertNotContains(response, 'data-phone-bar')

    def test_reconcile_and_import_are_full_screen_forms_too(self):
        for url in (reverse('account-reconcile', args=[self.account.uuid]), reverse('upload')):
            with self.subTest(page=url):
                response = self.client.get(url)
                self.assertContains(response, 'is-phone-form')
                self.assertContains(response, 'phone-form-close')
                self.assertNotContains(response, 'data-phone-bar')

    def test_signed_out_pages_are_untouched(self):
        self.client.logout()
        self.assertNotContains(self.client.get(reverse('landing')), 'phone_shell')

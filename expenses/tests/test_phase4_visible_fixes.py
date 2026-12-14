"""Mobile UX phase 4: the visible bugs (number formats, labels, wording that depends on touch, lists that offered the wrong things)."""
import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.template import Context, Template
from django.test import Client, TestCase
from django.urls import reverse

from expenses.account_types import physical_asset_codes
from expenses.forms import ExpenseForm
from expenses.models import Account, CapitalEvent, Expense


def render(source, **context):
    return Template('{% load digit_filters %}' + source).render(Context(context))


class NumberFormatTests(TestCase):
    def test_plain_decimal_drops_padding_zeros(self):
        self.assertEqual(render('{{ v|plain_decimal }}', v=Decimal('2890.500000')), '2890.5')
        self.assertEqual(render('{{ v|plain_decimal }}', v=Decimal('10000.00')), '10000')
        self.assertEqual(render('{{ v|plain_decimal }}', v=Decimal('0.125000')), '0.125')
        self.assertEqual(render('{{ v|plain_decimal }}', v=Decimal('100')), '100')

    def test_money_whole_rounds_to_rupees_with_indian_grouping(self):
        self.assertEqual(render('{{ v|money_whole:"₹" }}', v=Decimal('1234567.50')), '₹12,34,568')
        self.assertEqual(render('{{ v|money_whole:"₹" }}', v=Decimal('-450.20')), '-₹450')


class ExpenseFormTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='p4', password='pw12345!')
        self.user.profile.has_seen_tutorial = True
        self.user.profile.save()
        self.account = Account.objects.create(user=self.user, name='HDFC Bank Savings Account', account_type='BANK',
                                              balance=Decimal('144515.00'), currency='₹')
        self.expense = Expense.objects.create(user=self.user, account=self.account, amount=Decimal('18000'), description='rent',
                                              category='Rent', date=datetime.date(2026, 6, 5), payment_method='NetBanking', currency='₹')
        self.client = Client()
        self.client.login(username='p4', password='pw12345!')

    def test_account_options_carry_name_and_balance_apart(self):
        html = str(ExpenseForm(user=self.user)['account'])
        self.assertIn('data-short="HDFC Bank Savings Account"', html)
        self.assertIn('data-balance="₹1,26,515"', html)

    def test_edit_page_wording(self):
        html = self.client.get(reverse('expense-edit', args=[self.expense.pk])).content.decode()
        self.assertIn('<div class="label">Net banking</div>', html)
        self.assertNotIn('<div class="label">NetBanking</div>', html)
        self.assertIn('Save changes', html)
        self.assertIn('id="expenseDateEcho"', html)


class UploadAccountsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='p4up', password='pw12345!')
        self.user.profile.has_seen_tutorial = True
        self.user.profile.save()
        self.client = Client()
        self.client.login(username='p4up', password='pw12345!')

    def test_physical_assets_are_not_offered(self):
        self.assertIn('REAL_ESTATE', physical_asset_codes())
        Account.objects.create(user=self.user, name='Bank A', account_type='BANK', balance=Decimal('10'), currency='₹')
        Account.objects.create(user=self.user, name='Bank B', account_type='BANK', balance=Decimal('10'), currency='₹')
        Account.objects.create(user=self.user, name='My flat', account_type='REAL_ESTATE', balance=Decimal('5000000'), currency='₹')
        html = self.client.get(reverse('upload')).content.decode()
        self.assertIn('Bank A', html)
        self.assertNotIn('My flat', html)
        self.assertIn('Choose an account', html)


class CapitalEventListTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='p4ce', password='pw12345!')
        self.user.profile.has_seen_tutorial = True
        self.user.profile.save()
        self.account = Account.objects.create(user=self.user, name='Bank', account_type='BANK', balance=Decimal('100000'), currency='₹')
        self.client = Client()
        self.client.login(username='p4ce', password='pw12345!')

    def make(self, subtype, amount):
        return CapitalEvent.objects.create(user=self.user, account=self.account, amount=Decimal(amount), date=datetime.date.today(),
                                           subtype=subtype, currency='₹')

    def test_single_event_is_a_purchase_not_purchases(self):
        self.make('other', '5000')
        html = self.client.get(reverse('capital-event-list')).content.decode()
        self.assertRegex(html, r'</span>\s*purchase\s*&middot;')

    def test_gift_received_reads_as_money_in(self):
        self.make('gift_received', '25000')
        html = self.client.get(reverse('capital-event-list')).content.decode()
        self.assertIn('+₹25,000', html)


class SmallWordingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='p4w', password='pw12345!')
        self.user.profile.has_seen_tutorial = True
        self.user.profile.save()
        self.client = Client()
        self.client.login(username='p4w', password='pw12345!')

    def test_account_form_balance_label_and_hint(self):
        html = self.client.get(reverse('account-create')).content.decode()
        self.assertIn('Initial balance', html)
        self.assertIn('What is in this account today', html)
        self.assertNotIn('Current amount of money in this account.', html)


class Phase5RiskyActionsTests(TestCase):
    """Phase 5: delete and remove actions sit in a menu, behind the app's own confirmation."""

    def setUp(self):
        from expenses.models import SavingsGoal
        self.user = User.objects.create_user(username='p5', password='pw12345!')
        self.user.profile.has_seen_tutorial = True
        self.user.profile.tier = 'PLUS'
        self.user.profile.save()
        self.client = Client()
        self.client.login(username='p5', password='pw12345!')
        self.goal = SavingsGoal.objects.create(user=self.user, name='Emergency fund', target_amount=Decimal('100000'))

    def test_goal_card_has_menu_not_a_bare_trash_button(self):
        html = self.client.get(reverse('goal-list')).content.decode()
        self.assertIn('Delete goal', html)
        self.assertIn('data-bs-toggle="dropdown"', html)
        self.assertNotIn('aria-label="Delete Goal"', html)

    def test_goal_page_delete_is_in_a_menu(self):
        html = self.client.get(reverse('goal-detail', args=[self.goal.uuid])).content.decode()
        self.assertIn('Delete goal', html)
        self.assertNotIn('btn-action-danger d-inline-flex', html)

    def test_loan_card_menu(self):
        from expenses.models import Loan
        Loan.objects.create(user=self.user, name='Home loan', loan_type='HOME', initial_principal=Decimal('100000'), duration_months=12,
                            start_date=datetime.date.today(), currency='₹')
        html = self.client.get(reverse('loan-list')).content.decode()
        self.assertIn('Delete loan', html)
        self.assertIn('data-bs-toggle="dropdown"', html)

    def test_category_select_is_a_chip(self):
        from expenses.models import Category
        Category.objects.get_or_create(user=self.user, name='Travel')
        html = self.client.get(reverse('category-list')).content.decode()
        self.assertRegex(html, r'id="mobileSelectToggle" class="tmr-chip')

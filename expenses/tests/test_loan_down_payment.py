"""A down payment goes to the seller, so it never lowers the loan it is linked to: every place that works out what is owed
agrees, the forms and the loan page say so, and people whose loan it used to lower are told."""
import importlib
from datetime import timedelta
from decimal import Decimal

from django.apps import apps
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.ledger_read_service import LedgerReadService
from expenses.models import Account, CapitalEvent, Loan, LoanDisbursement, LoanRepayment, Notification, annotate_loan_principal_totals
from expenses.services import LoanService

D = Decimal
notice = importlib.import_module('expenses.migrations.0163_down_payment_notice')


class DownPaymentTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('buyer', password='pw')
        self.user.profile.has_seen_tutorial = True
        self.user.profile.tier = 'PRO'
        self.user.profile.subscription_end_date = timezone.now() + timedelta(days=30)
        self.user.profile.save()
        self.client.force_login(self.user)
        self.day = timezone.localdate() - timedelta(days=40)
        self.loan = self.make_loan('Home Loan', '1000000')

    def make_loan(self, name, principal, user=None):
        return Loan.objects.create(user=user or self.user, name=name, loan_type='HOME', initial_principal=D(principal), duration_months=120,
                                   start_date=self.day, currency='₹')

    def event(self, subtype, amount, loan=None):
        loan = loan or self.loan
        return CapitalEvent.objects.create(user=loan.user, amount=D(amount), date=self.day, subtype=subtype, linked_loan=loan, currency='₹')

    def owed(self):
        """What is owed, by every road the app takes to it."""
        Account.objects.get_or_create(user=self.user, name='Loan account', account_type='HOME_LOAN', linked_loan=self.loan, currency='₹')
        page = self.client.get(reverse('loan-detail', args=[self.loan.uuid]))
        listing = self.client.get(reverse('loan-list'))
        return {
            'model': Loan.objects.get(pk=self.loan.pk).remaining_principal,
            'annotated': annotate_loan_principal_totals(Loan.objects.filter(pk=self.loan.pk)).get().remaining_principal,
            'as of today': annotate_loan_principal_totals(Loan.objects.filter(pk=self.loan.pk), as_of=timezone.localdate()).get().remaining_principal,
            'summary': D(str(LoanService.get_loan_summary(Loan.objects.get(pk=self.loan.pk))['remaining_principal'])),
            'liabilities': D(str(LoanService.get_total_liabilities(self.user))),
            'page': D(str(page.context['summary']['remaining_principal'])),
            'chart': D(str(page.context['breakdown_chart_data']['values'][2])),
            'list': D(str(listing.context['loan_summaries'][0]['remaining_principal'])),
        }

    def test_every_figure_leaves_it_out_and_takes_a_prepayment_off(self):
        self.event('loan_down_payment', '200000')
        self.assertEqual(set(self.owed().values()), {D('1000000')}, self.owed())
        self.event('loan_prepayment', '50000')
        self.assertEqual(set(self.owed().values()), {D('950000')}, self.owed())

    def test_a_repayment_may_cover_the_whole_loan_amount(self):
        self.event('loan_down_payment', '200000')
        LoanRepayment(loan=self.loan, date=timezone.localdate(), amount=D('900000'), principal_portion=D('900000'), interest_portion=D('0')).full_clean()

    def test_the_loan_page_lists_it_but_not_as_money_paid_to_the_bank(self):
        self.event('loan_down_payment', '200000')
        self.event('loan_prepayment', '50000')
        context = self.client.get(reverse('loan-detail', args=[self.loan.uuid])).context
        self.assertEqual(context['linked_capital_total'], 250000.0)
        self.assertEqual(context['grand_total_paid'], 50000.0)
        self.assertEqual(context['principal_paid_all'], 50000.0)
        self.assertEqual(context['amortization_chart_data']['balance'][0], 950000.0)

    def test_the_forms_and_the_page_say_so(self):
        self.event('loan_down_payment', '200000')
        self.assertContains(self.client.get(reverse('loan-detail', args=[self.loan.uuid])), 'A down payment went to the seller, so it is only kept here')
        self.assertContains(self.client.get(reverse('capital-event-create')), 'A down payment goes to the seller, so it does not lower the loan.')
        self.assertContains(self.client.get(reverse('loan-create') + '?quick=1'), 'Leave out any down payment.')
        self.assertContains(self.client.get(reverse('loan-edit', args=[self.loan.uuid])), 'without any down payment')
        self.assertContains(self.client.get(reverse('flow-detail', args=['loan'])), 'It goes to the seller, so it does not lower the loan.')

    def test_people_whose_loan_it_lowered_are_told_once_on_the_loan_and_in_notifications(self):
        Notification.objects.all().delete()
        self.event('loan_down_payment', '150000')
        self.event('loan_down_payment', '50000')
        self.event('loan_down_payment', '70000', self.make_loan('Deleted one', '500000')).delete()
        self.event('loan_prepayment', '9000', self.make_loan('Only prepaid', '500000'))
        notice.tell(apps, None)
        note = Notification.objects.get()
        self.assertEqual((note.user, note.title, note.link), (self.user, 'Your down payment no longer lowers this loan: Home Loan',
                                                             reverse('loan-detail', args=[self.loan.uuid])))
        page = self.client.get(reverse('loan-detail', args=[self.loan.uuid]))
        self.assertContains(page, 'The ₹2,00,000 went to the seller, not the bank')
        self.assertContains(page, 'Your net worth is lower by the same amount.')
        self.assertIn('and your net worth lower', note.message)
        self.assertContains(page, reverse('loan-edit', args=[self.loan.uuid]))
        LoanDisbursement.objects.create(loan=self.loan, amount=D('1000000'), date=self.day,
                                        account=Account.objects.create(user=self.user, name='Bank', account_type='BANK', currency='₹'))
        page = self.client.get(reverse('loan-detail', args=[self.loan.uuid]))        # (the amount cannot be edited: say what to do)
        self.assertContains(page, 'The amount can be edited once the entries under Money received and Top-ups are deleted.')
        self.assertNotContains(page, 'Change the loan amount')
        notice.forget(apps, None)
        self.assertFalse(Notification.objects.exists())

    def test_the_notice_is_in_the_persons_language(self):
        Notification.objects.all().delete()
        self.user.profile.language = 'hi'
        self.user.profile.save()
        self.event('loan_down_payment', '150000')
        notice.tell(apps, None)
        self.assertNotIn('Your down payment', Notification.objects.get().title)

    def test_a_down_payment_added_now_brings_no_notice(self):
        self.event('loan_down_payment', '200000')
        self.assertNotContains(self.client.get(reverse('loan-detail', args=[self.loan.uuid])), 'no longer lowers this loan')

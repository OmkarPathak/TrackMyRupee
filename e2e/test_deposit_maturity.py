"""An FD that matures: the card on its page, adding the interest, and moving the money out."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user


class DepositMaturityTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('depositor')
        self.bank = make_account(self.user, 'ICICI Savings', 'SAVINGS_ACCOUNT', 20000)
        self.fd = make_account(self.user, 'ICICI FD', 'FD', 100000,
                               deposit_maturity_date=timezone.localdate() + timedelta(days=2))

    def test_the_card_is_open_and_add_interest_opens_income_for_that_account(self):
        from expenses.models import Income
        page = self.new_page(self.user)
        self.open(page, reverse('account-detail', kwargs={'pk': self.fd.uuid}))
        card = page.locator('#maturity-card')
        self.assertTrue(card.get_attribute('open') is not None)
        self.assertIn('Matures in 2 days', card.inner_text())
        card.locator('text=Add interest').click()
        page.wait_for_url('**/income/add/**')
        page.fill('input[name="amount"]', '10000')
        page.click('button[type="submit"]:visible')
        page.wait_for_url(lambda url: '/income/add' not in url)
        income = Income.objects.get(user=self.user)
        self.assertEqual((income.account_id, income.source_type, income.amount),
                         (self.fd.pk, 'Investment Returns', Decimal('10000.00')))

    def test_move_the_money_out_opens_move_money_from_the_deposit(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-detail', kwargs={'pk': self.fd.uuid}))
        page.locator('#maturity-card').locator('text=Move Money').click()
        page.wait_for_url('**/transfers/add/**')
        self.assertEqual(page.input_value('select[name="from_account"]'), str(self.fd.pk))

    def test_close_deposit_opens_the_form_on_the_closed_date_and_saving_it_closes_the_deposit(self):
        from expenses.models import Account
        today = timezone.localdate()
        # a deposit with its terms filled in, as the form needs them to save (the one in setUp has only a maturity date)
        fd = make_account(self.user, 'Closing FD', 'FD', 100000, deposit_principal=Decimal('100000'), deposit_rate=Decimal('7'),
                          deposit_start_date=today - timedelta(days=363), deposit_maturity_date=today + timedelta(days=2))
        page = self.new_page(self.user)
        self.open(page, reverse('account-detail', kwargs={'pk': fd.uuid}))
        card = page.locator('#maturity-card')
        self.assertTrue(card.locator('text=Close the deposit').is_visible())
        card.locator('#close-deposit-link').click()
        page.wait_for_url('**/edit/**')
        page.wait_for_selector('#id_deposit_closed_date', state='visible')              # the step with the field is open
        self.assertTrue(page.evaluate("document.activeElement && document.activeElement.id === 'id_deposit_closed_date'"))
        page.fill('#id_deposit_closed_date', today.isoformat())
        page.locator('form button[type="submit"]:visible, form input[type="submit"]:visible').first.click()
        page.wait_for_url(lambda url: '/edit' not in url)
        self.assertEqual(Account.objects.get(pk=fd.pk).deposit_closed_date, today)
        self.assertEqual(page.locator('#maturity-card').count(), 0)                      # nothing left to do at maturity

    def test_far_from_maturity_the_card_is_folded_away(self):
        far = make_account(self.user, 'HDFC FD', 'FD', 50000, deposit_maturity_date=timezone.localdate() + timedelta(days=90))
        page = self.new_page(self.user)
        self.open(page, reverse('account-detail', kwargs={'pk': far.uuid}))
        card = page.locator('#maturity-card')
        self.assertIsNone(card.get_attribute('open'))
        card.locator('summary').click()                          # one tap opens it
        self.assertIsNotNone(card.get_attribute('open'))
        self.assertTrue(card.locator('text=Move the money out').is_visible())

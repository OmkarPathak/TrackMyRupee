"""Days filled: the coins on the Calendar, the week on the Simple dashboard, "spent nothing", and adding on a blank day."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user


class DaysFilledTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.models import Expense, UserProfile
        self.today = timezone.localdate()
        self.user = make_user('day-filler')
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        # someone who joined the day before yesterday has one blank day: yesterday
        type(self.user).objects.filter(pk=self.user.pk).update(date_joined=timezone.now() - timedelta(days=2))
        bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 5000)
        self.blank = self.today - timedelta(days=1)
        for day in (self.today, self.today - timedelta(days=2)):
            Expense.objects.create(user=self.user, category='Food', amount=Decimal('275'), base_amount=Decimal('275'), currency='₹',
                                   date=day, account=bank, description='Filter coffee')

    def test_saying_nothing_was_spent_fills_the_day_on_both_pages(self):
        page = self.new_page(self.user)
        self.open(page, reverse('home'))
        page.wait_for_selector('#simple-calendar [data-ask]:not([hidden])')
        before = page.inner_text('#simple-calendar [data-filled]')
        page.click('#simple-calendar [data-ask-nothing]')
        page.wait_for_selector('#simple-calendar [data-ask]', state='hidden')
        if self.blank.month == self.today.month:
            self.assertNotEqual(page.inner_text('#simple-calendar [data-filled]'), before)

        self.open(page, reverse('calendar-month', args=[self.blank.year, self.blank.month]))
        cell = f'[data-date="{self.blank.isoformat()}"]'
        page.wait_for_selector(f'{cell} .cal-coin.is-nothing')
        page.click(cell)
        page.click('#cal-day-panel [data-ask-undo]')
        page.wait_for_selector(f'{cell} .cal-coin.is-blank')
        self.assertTrue(page.is_visible('#cal-day-panel [data-ask-nothing]'))

    def test_add_one_opens_new_expense_on_the_blank_day(self):
        page = self.new_page(self.user)
        self.open(page, reverse('home'))
        page.wait_for_selector('#simple-calendar [data-ask]:not([hidden])')
        page.click('#simple-calendar [data-ask-add]')
        page.wait_for_selector('#tmr-datenote:not([hidden])')
        self.assertIn(f'date={self.blank.isoformat()}', page.url)
        page.click('#tmr-datenote-reset')                       # and it can be put back to today
        page.wait_for_selector('#tmr-datenote', state='hidden')

"""Settings, Activity: what is done in the app is listed there, on a phone and on a computer."""
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Activity, Category, Expense


class ActivityTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('activity')
        self.bank = make_account(self.user, 'HDFC Bank', balance=90000)
        Category.objects.get_or_create(user=self.user, name='Food')
        self.dinner = Expense.objects.create(user=self.user, amount=Decimal(1800), currency='₹', account=self.bank, description='Dinner',
                                             category='Food', date=timezone.localdate())

    def test_an_edit_is_listed_found_and_opened(self):
        edit = reverse('expense-edit', args=[self.dinner.uuid])
        phone = self.new_page(self.user, phone=True)
        self.open(phone, edit)
        phone.fill('#id_amount', '1650')
        with phone.expect_navigation():
            phone.locator('#id_amount').evaluate('el => el.form.requestSubmit()')
        self.wait_until(lambda: Activity.objects.filter(user=self.user, action='CHANGE').exists())

        self.open(phone, reverse('settings-home'))
        phone.locator(f'a[href="{reverse("activity")}"]:visible').first.click()
        row = phone.locator('.tx-row:visible', has_text='Dinner changed')
        self.assertIn('₹1,800 → ₹1,650', row.inner_text())
        self.assertFalse(phone.evaluate('document.documentElement.scrollWidth > innerWidth'))
        phone.locator('.tx-period').click()
        phone.locator('.dropdown-item:visible', has_text='Loans').click()
        phone.wait_for_url('**about=loans')
        self.assertEqual(phone.locator('.tx-row:visible').count(), 0)
        phone.locator('.tx-period').click()
        phone.locator('.dropdown-item:visible', has_text='Everything').click()
        row.locator('a').click()
        phone.wait_for_url(f'**{edit}')

        computer = self.new_page(self.user)
        self.open(computer, reverse('activity'))
        rows = computer.locator('.tmr-table tbody tr', has_text='Dinner')
        self.assertIn('₹1,800 → ₹1,650', rows.first.inner_text())
        self.assertEqual(computer.evaluate("new Set([...document.querySelectorAll('.tmr-table tbody tr')].map(r => r.offsetHeight)).size"), 1)
        computer.click('.tmr-search-input')         # (as a person does: the box gives up a focus nobody asked for)
        computer.fill('.tmr-search-input', 'nothing like it')
        self.assert_shows(computer, 'Nothing found')
        computer.wait_for_function('window.__tmrPreserveSearchFocus === false')        # (the toolbar that came with it is ready)
        computer.fill('.tmr-search-input', 'dinn')
        rows.first.locator('button').click()
        computer.locator('.dropdown-item:visible', has_text='Open').click()
        computer.wait_for_url(f'**{edit}')

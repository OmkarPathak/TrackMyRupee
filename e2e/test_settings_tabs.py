"""Each tab of Settings does what it says (Profile, Dashboard, Insights, Import and Categories have files of their own)."""
import io
import zipfile
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from expenses.models import Expense

from .base import E2ETestCase, make_account, make_user

D = Decimal


class SettingsTabTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('settler')
        self.bank = make_account(self.user, 'HDFC Savings')
        self.lunch = Expense.objects.create(user=self.user, account=self.bank, amount=D('8300'), date=timezone.localdate(), category='Food', description='Lunch', currency='₹')

    def test_every_link_of_the_overview_opens(self):
        for phone in (False, True):
            page = self.new_page(self.user, phone=phone)
            self.open(page, reverse('settings-home'))
            links = page.locator('main a[href^="/"]:visible, .container a[href^="/"]:visible, .container-fluid a[href^="/"]:visible')
            paths = sorted(set(links.evaluate_all('all => all.map(a => a.getAttribute("href").split("#")[0])')) - {'/accounts/logout/'})
            self.assertGreater(len(paths), 8)
            for path in paths:
                with self.subTest(path=path, phone=phone):
                    self.open(page, path)

    def test_the_data_summary_opens(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('settings-home'))
        page.locator('[data-bs-target="#dataSummaryModal"]:visible').first.click()
        page.wait_for_selector('#dataSummaryModal.show')
        self.assertIn('1', page.inner_text('#dataSummaryModal'))

    def test_the_language_changes_the_pages_and_changes_back(self):
        page = self.new_page(self.user)
        for code, word in (('hi', 'खर्च'), ('mr', 'खर्च'), ('en', 'Expenses')):
            self.open(page, reverse('language-settings'))
            self.set_select(page, 'select[name="language"]', code)
            with page.expect_navigation():
                page.locator('form:has(select[name="language"]) button[type="submit"]').click()
            self.assertEqual(User.objects.get(pk=self.user.pk).profile.language, code)
            self.open(page, reverse('expense-list'))
            self.assertEqual(page.get_attribute('html', 'lang'), code)
            self.assertIn(word, page.inner_text('body'))

    def test_the_currency_asks_first_then_converts_what_is_recorded(self):
        page = self.new_page(self.user)
        self.open(page, reverse('currency-settings'))
        self.set_select(page, 'select[name="currency"]', '$')
        page.click('#submitBtn')
        page.wait_for_selector('#currencyConfirmModal.show')
        page.click('#currencyConfirmModal [data-bs-dismiss="modal"]:has-text("Cancel")')
        page.wait_for_selector('#currencyConfirmModal', state='hidden')
        self.assertEqual(User.objects.get(pk=self.user.pk).profile.currency, '₹')
        with mock.patch('expenses.views.settings.get_exchange_rate', side_effect=lambda a, b, *_: D('1') if a == b else D('0.0125')):
            page.click('#submitBtn')
            page.wait_for_selector('#currencyConfirmModal.show')
            with page.expect_navigation():
                page.click('#confirmSubmit')
            self.wait_until(lambda: Expense.objects.get(pk=self.lunch.pk).base_amount == D('103.75'), 'the expense was not converted')
        lunch = Expense.objects.get(pk=self.lunch.pk)
        self.assertEqual((lunch.amount, lunch.currency), (D('8300'), '₹'))        # what was typed stays as it was
        self.assertEqual(User.objects.get(pk=self.user.pk).profile.currency, '$')

    def test_the_export_holds_only_what_is_ticked(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('export-data'))
        for box in page.locator('input[name="entities"]').all():
            box.set_checked(box.get_attribute('value') in ('expenses', 'accounts'))
        with page.expect_download() as download:
            page.click('button:has-text("Export Now")')
        with zipfile.ZipFile(io.BytesIO(open(download.value.path(), 'rb').read())) as archive:
            names = archive.namelist()
            text = b''.join(archive.read(n) for n in names).decode('utf-8-sig', 'ignore')
        self.assertEqual(len([n for n in names if n.endswith('.csv')]), 2, names)
        self.assertIn('Lunch', text)
        self.assertIn('HDFC Savings', text)

    def test_the_password_is_changed_and_the_person_stays_signed_in(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account_change_password'))
        page.fill('input[name="oldpassword"]', 'wrong-one')
        page.fill('input[name="password1"]', 'Mango-river-2041!')
        page.fill('input[name="password2"]', 'Mango-river-2041!')
        submit = page.locator('form:has(input[name="oldpassword"]) button[type="submit"]')
        submit.click()
        page.wait_for_selector('.password-input-wrap .invalid-feedback')
        self.assertTrue(User.objects.get(pk=self.user.pk).check_password('pass12345!'))
        page.fill('input[name="oldpassword"]', 'pass12345!')
        page.fill('input[name="password1"]', 'Mango-river-2041!')
        page.fill('input[name="password2"]', 'Mango-river-2041!')
        submit.click()
        self.wait_until(lambda: User.objects.get(pk=self.user.pk).check_password('Mango-river-2041!'), 'the password was not changed')
        self.open(page, reverse('expense-list'))
        self.assertNotIn('/accounts/login', page.url)

    def test_deleting_the_account_asks_first_and_then_signs_out(self):
        page = self.new_page(self.user, phone=True)
        for name in ('withdraw-consent', 'user-delete'):
            self.open(page, reverse(name))
            page.locator('a:has-text("Cancel"):visible').first.click()
            page.wait_for_url(lambda url: reverse(name) not in url)
            self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        self.open(page, reverse('user-delete'))
        page.locator('main form button[type="submit"], .card form button[type="submit"]').last.click()
        self.wait_until(lambda: not User.objects.filter(pk=self.user.pk).exists(), 'the account was not deleted')
        page.goto(self.live_server_url + reverse('expense-list'))
        self.assertIn('/accounts/login', page.url)

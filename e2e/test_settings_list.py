"""Settings on a computer has one list beside every page: each line goes where it says and is marked when it is open. A tablet keeps its
row of tabs, and a phone goes through the Overview, as before."""
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from expenses.models import UserProfile

from .base import E2ETestCase, make_account, make_user


@override_settings(INSIGHTS_ENGINE_MODE='on')
class SettingsListTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('lister')
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')

    def lit(self, page):
        self.assertEqual(page.locator('.set-link.active').all_inner_texts(), page.locator('.set-link[aria-current=page]').all_inner_texts())
        return [text.strip() for text in page.locator('.set-link.active').all_inner_texts()]

    def test_every_line_opens_its_page_and_is_marked_there(self):
        page = self.new_page(self.user)
        self.open(page, reverse('settings-home'))
        self.assertEqual(self.lit(page), ['Overview'])
        names = [text.strip() for text in page.locator('.set-link').all_inner_texts()]
        for name in ('Profile', 'Appearance', 'Reminders and alerts', 'Dashboard (Simple)', 'Insights', 'Currency', 'Language', 'Categories', 'Import', 'Export', 'Activity', 'Payments'):
            self.assertIn(name, names)
        top = page.locator('.set-nav').bounding_box()
        for name in names[1:]:
            with self.subTest(line=name):
                page.click(f'.set-link:text-is("{name}")')
                page.wait_for_function("name => [...document.querySelectorAll('.set-link.active')].map(a => a.textContent.trim()).join() === name", arg=name)
                self.assertEqual(self.lit(page), [name])
                page.locator('.set-main :is(h1, h2, h3, h4):visible').first.wait_for()          # (the list is there before the page's own part)
                self.assertEqual(page.locator('.tmr-tabs.set-tabs:visible, .pf-tabs:visible').count(), 0)     # the two rows of tabs are gone
                now = page.locator('.set-nav').bounding_box()
                self.assertAlmostEqual(now['y'], top['y'], delta=2)                            # and the list does not jump about

    def test_moving_about_the_profile_keeps_what_is_not_saved_yet(self):
        page = self.new_page(self.user)
        self.open(page, reverse('profile-settings'))
        page.fill('[name=first_name]', 'Meera')
        for name, heading in (('appearance', 'Appearance'), ('alerts', 'Reminders and alerts'), ('home', 'Dashboard (Simple)'), ('insights', 'Insights'), ('profile', 'Profile')):
            page.click(f'[data-set-link={name}]')
            page.wait_for_timeout(300)                                                         # (the loading picture would be up by now)
            self.assertEqual(page.inner_text('#pf-heading'), heading)
            self.assertTrue(page.url.endswith(f'#{name}') or name == 'profile')
        self.assertEqual(page.input_value('[name=first_name]'), 'Meera')
        page.click('#pf-savebar button[type=submit]')
        self.wait_until(lambda: type(self.user).objects.get(pk=self.user.pk).first_name == 'Meera', 'the name was not saved')

    def test_a_part_of_the_profile_opens_from_another_page(self):
        page = self.new_page(self.user)
        self.open(page, reverse('export-data'))
        page.click('[data-set-link=alerts]')
        page.wait_for_selector('#id_alert_budgets', state='visible')
        self.assertEqual(self.lit(page), ['Reminders and alerts'])
        self.assertFalse(page.is_visible('[name=first_name]'))

    def test_its_lines_stand_as_far_apart_as_those_of_the_sidebar(self):
        page = self.new_page(self.user)
        self.open(page, reverse('profile-settings'))
        tops = page.evaluate("""() => { const top = s => document.querySelector(s).getBoundingClientRect().top, bar = name => top(`.sidebar .nav-link[href="${name}"]`);
            return {lines: [top('[data-set-link=appearance]') - top('[data-set-link=profile]'), bar('/calendar/') - bar('/recurring/')],
                    groups: [top('.set-link[href="/category/list/"]') - top('.set-link[href="/settings/language/"]'), bar('/analytics/') - bar('/goals/')]}; }""")
        for what, (here, there) in tops.items():
            self.assertAlmostEqual(here, there, delta=1, msg=what)

    def test_a_small_laptop_reaches_the_last_line(self):
        page = self.new_page(self.user)
        page.set_viewport_size({'width': 1024, 'height': 640})
        self.open(page, reverse('profile-settings'))
        page.click('.set-link:text-is("Payments")')
        page.wait_for_url(f"**{reverse('payment-history')}")
        self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'))

    def test_someone_on_the_detailed_dashboard_has_no_line_for_the_simple_one(self):
        UserProfile.objects.filter(user=self.user).update(dashboard_view='DETAILED')
        page = self.new_page(self.user)
        self.open(page, reverse('export-data'))
        self.assertEqual(page.locator('[data-set-link=home]').count(), 0)

    def test_a_tablet_keeps_its_tabs_and_a_phone_its_overview(self):
        page = self.new_page(self.user)
        page.set_viewport_size({'width': 820, 'height': 1000})
        self.open(page, reverse('export-data'))
        self.assertTrue(page.is_visible('.set-tabs'))
        self.assertFalse(page.is_visible('.set-nav'))
        phone = self.new_page(self.user, phone=True)
        self.open(phone, reverse('profile-settings'))
        self.assertEqual(phone.locator('.set-nav:visible, .set-tabs:visible').count(), 0)
        self.assertEqual(phone.inner_text('.pf-page h1, .phone-bar h1'), 'Profile')


class RoomTests(E2ETestCase):
    def test_no_column_of_a_table_is_squeezed_by_the_list(self):
        from expenses.models import Activity, Category, ImportBatch, PaymentHistory
        user = make_user('asha')
        today = timezone.localdate()
        Activity.objects.create(user=user, action='CLOSE', kind='account', title='SBI Savings', date=today, device='Chrome, Windows')
        Category.objects.create(user=user, name='Groceries and household things')
        ImportBatch.objects.create(user=user, status='IMPORTING', income_count=3, account=make_account(user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 5000), file_name='hdfc_statement_december_2026.csv', created_count=42, total_amount=18250, currency='₹')
        PaymentHistory.objects.create(user=user, order_id='order_RxK3mPq8LsT2vW', payment_id='pay_RxK4nQr9MtU3wX', duration='YEARLY', amount=499, tier='PRO', status='SUCCESS')
        page = self.new_page(user)
        for width in (1024, 1280, 1600):
            page.set_viewport_size({'width': width, 'height': 800})
            for name in ('activity', 'category-list', 'payment-history', 'import-history', 'export-data'):
                self.open(page, reverse(name))
                squeezed = page.evaluate("""() => [...document.querySelectorAll('.set-main th')].filter(th => th.offsetWidth && th.innerText.trim() && !th.querySelector('input')
                    && (th.offsetHeight > 70 || th.offsetWidth < 45)).map(th => th.innerText)""")
                self.assertEqual(squeezed, [], f'{name} at {width}')
                over = page.evaluate("[...document.querySelectorAll('.set-main .table-responsive')].filter(t => t.scrollWidth > t.clientWidth + 1).length")
                self.assertEqual(over, 0, f'{name} at {width} is wider than its frame')
            self.open(page, reverse('activity'))
            self.assertEqual(page.locator('tbody tr:visible').first.inner_text().count('Chrome, Windows'), 1, width)

    def test_the_tables_of_settings_are_framed_like_the_other_lists(self):
        from expenses.models import Activity, Category, ImportBatch, Income
        user = make_user('asha')
        today = timezone.localdate()
        bank = make_account(user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 5000)
        Income.objects.create(user=user, account=bank, amount=100, currency='₹', date=today, source='Salary')
        Activity.objects.create(user=user, action='ADD', kind='category', title='Rent', date=today)
        for n in range(12):
            Category.objects.create(user=user, name=f'Category {n}')
        page = self.new_page(user)

        def frame(name):
            self.open(page, reverse(name))
            return page.evaluate("""() => { const edges = [];
                for (let e = [...document.querySelectorAll('.tmr-table')].find(t => t.offsetWidth); e.id !== 'page-content' && e.tagName !== 'MAIN' && !e.classList.contains('set-main'); e = e.parentElement) {
                    const c = getComputedStyle(e); if (c.borderTopWidth !== '0px') edges.push([c.border, c.borderRadius].join(' ')); }
                return edges; }""")
        others = frame('income-list')
        self.assertEqual(len(others), 1)
        self.assertEqual(frame('category-list'), others)
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.card-footer:has(.pagination)')).borderTopWidth"), '0px')
        self.assertEqual(frame('activity'), others)
        ImportBatch.objects.create(user=user, account=bank, file_name='hdfc_statement_december_2026.csv', created_count=42, total_amount=18250, currency='₹')
        self.assertEqual(frame('import-history'), others)

"""What someone sees when their plan is smaller than what they have, or when they reach its limit."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from expenses.models import Category, Loan

from .base import E2ETestCase, make_user


class PlanLimitTests(E2ETestCase):
    def person(self, name, tier):
        user = make_user(name)
        profile = user.profile
        profile.tier, profile.is_lifetime = tier, False
        profile.subscription_end_date = None if tier == 'FREE' else timezone.now() + timedelta(days=30)
        profile.save()
        for loan in ('Home loan', 'Car loan'):
            Loan.objects.create(user=user, name=loan, initial_principal=500000, duration_months=60, loan_type='PERSONAL',
                                start_date=timezone.localdate() - timedelta(days=60))
        return user

    def test_a_locked_loan_on_a_phone_says_so_and_offers_the_plans(self):
        page = self.new_page(self.person('locked-phone', 'PLUS'), phone=True)
        self.open(page, reverse('loan-list'))
        rows = page.locator('#loans-phone .tx-row')
        rows.filter(has_text='Car loan').locator('.tx-row__hit').click()
        sheet = page.locator('#txSheet')
        sheet.get_by_text('Your records are kept').wait_for()
        sheet.get_by_role('link', name='Upgrade').click()
        page.wait_for_url('**' + reverse('pricing'))
        self.open(page, reverse('loan-list'))
        rows.filter(has_text='Home loan').locator('.tx-row__hit').click()
        page.wait_for_url('**/loans/*/')

    def test_a_locked_loan_can_be_deleted_from_its_sheet(self):
        user = self.person('locked-delete', 'PLUS')
        page = self.new_page(user, phone=True)
        self.open(page, reverse('loan-list'))
        page.locator('#loans-phone .tx-row', has_text='Car loan').locator('.tx-row__hit').click()
        page.locator('#txSheet').get_by_role('button', name='Delete').click()
        page.locator('#deleteModal.show').get_by_role('button', name='Delete').click()
        self.wait_until(lambda: not Loan.objects.filter(user=user, name='Car loan', is_active=True).exists(), 'the loan was not deleted')

    def test_a_locked_loan_on_a_desktop_has_upgrade_instead_of_its_page(self):
        page = self.new_page(self.person('locked-desk', 'PLUS'))
        self.open(page, reverse('loan-list'))
        locked = page.locator('.card', has=page.get_by_role('heading', name='Car loan'))
        self.assertIn('Locked', locked.inner_text())
        self.assertEqual(locked.locator('a[href*="/loans/"]').count(), 0)
        locked.get_by_role('link', name='Upgrade').click()
        page.wait_for_url('**' + reverse('pricing'))

    def test_the_pop_up_at_the_category_limit(self):
        for tier, n, words in (('FREE', 5, 'Plus starts at ₹49'), ('PLUS', 15, 'Pro starts at ₹99')):
            user = self.person(f'popup-{tier.lower()}', tier)
            Category.objects.filter(user=user).delete()
            for i in range(n):
                Category.objects.create(user=user, name=f'Category {i}')
            for phone in (True, False):
                with self.subTest(tier=tier, phone=phone):
                    page = self.new_page(user, phone=phone)
                    self.open(page, reverse('category-create'))
                    popup = page.locator('#comparePlansModal')
                    popup.get_by_text(words).wait_for()
                    button = popup.get_by_role('link', name='See the plans')
                    self.wait_until(lambda: 'show' in popup.get_attribute('class'), 'the pop-up did not open')
                    box = button.bounding_box()
                    self.assertLessEqual(box['y'] + box['height'], page.viewport_size['height'])
                    button.click()
                    page.wait_for_url('**' + reverse('pricing'))


GLOWING = """() => [...document.querySelectorAll('.btn, .badge, .badge-most-popular, .billing-pill-option, .tmr-chip')].filter(e => {
    const shadow = getComputedStyle(e).boxShadow;
    return e.offsetParent && shadow !== 'none' && !shadow.includes('inset');
}).map(e => e.className)"""


class CrispButtonTests(E2ETestCase):
    def test_no_button_or_badge_glows_in_either_theme(self):
        user = make_user('crisp')
        for theme in ('light', 'dark'):
            for who, names in ((None, ('landing', 'pricing', 'account_signup')), (user, ('home', 'pricing', 'loan-list', 'expense-create'))):
                page = self.new_page(who, phone=False)
                page.add_init_script(f"localStorage.setItem('theme', '{theme}')")
                for name in names:
                    with self.subTest(theme=theme, page=name, signed_in=bool(who)):
                        self.open(page, reverse(name))
                        page.evaluate('document.activeElement.blur()')
                        self.wait_until(lambda: page.evaluate(GLOWING) == [], f'glowing: {page.evaluate(GLOWING)}')

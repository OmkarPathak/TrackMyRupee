"""The welcome on a phone: every step is one screen with its button in sight, and the money step is two short screens. On a computer it is as it was."""
from django.contrib.auth.models import User
from django.urls import reverse

from expenses.models import Account, Income, OnboardingState, UserProfile

from .base import *

# What a person would have to scroll to see: the page, and the step inside it
SCROLLS = """() => { const step = document.querySelector('.step-panel.active'), root = document.documentElement;
    return {page: Math.max(0, root.scrollHeight - innerHeight), step: Math.max(0, step.scrollHeight - step.clientHeight), sideways: Math.max(0, root.scrollWidth - innerWidth, step.scrollWidth - step.clientWidth)}; }"""
# The space between one thing and the next, down the step
GAPS = """() => { const seen = [];
    (function into(box) { for (const el of box.children) { if (getComputedStyle(el).display === 'contents') into(el); else if (el.offsetHeight) seen.push(el.getBoundingClientRect()); } })(document.querySelector('.step-panel.active'));
    return seen.slice(1).map((r, n) => Math.round(r.top - seen[n].bottom)); }"""
NOTHING = {'page': 0, 'step': 0, 'sideways': 0}


class OnboardingOneScreenTests(E2ETestCase):
    def start(self, name='asha', *, language='en', theme='light', width=360, height=640, phone=True):
        user = make_user(name, language=language)
        UserProfile.objects.filter(user=user).update(has_seen_tutorial=False)
        self.user = User.objects.get(pk=user.pk)
        page = self.new_page(self.user, phone=phone)
        if phone:
            page.set_viewport_size({'width': width, 'height': height})
        page.add_init_script(f"localStorage.setItem('theme', '{theme}')")
        self.open(page, reverse('onboarding'))
        page.wait_for_selector('#step0Panel', state='visible')
        return page

    def fits(self, page, what, *, drawing=56):
        """Nothing to scroll, the buttons are on the screen at the app's own size, and the drawing is still a drawing."""
        page.wait_for_timeout(300)                   # (the step fades in)
        self.look(page, what)
        self.assertEqual(page.evaluate(SCROLLS), NOTHING, what)
        height = page.viewport_size['height']
        for button in page.locator('#onboardingFooter button:visible').all():
            box = button.bounding_box()
            self.assertLessEqual(box['y'] + box['height'], height, what)
        self.assertEqual(round(page.locator('#primaryBtn').bounding_box()['height']), 40, what)
        gaps = page.evaluate(GAPS)
        self.assertLess(max(gaps), 40, (what, gaps))
        for art in page.locator('.step-panel.active .tmr-ill:visible').all():
            self.assertGreaterEqual(art.bounding_box()['height'], drawing, what)

    def look(self, page, what):
        """(a place to take a picture from)"""

    def go_on(self, page, panel):
        page.click('#primaryBtn')
        page.wait_for_selector(panel, state='visible')

    def walk(self, page, name):
        self.fits(page, f'{name} welcome')
        page.click('#currencyMoreBtn')
        self.fits(page, f'{name} welcome, every currency')
        self.go_on(page, '#step1Panel')
        self.fits(page, f'{name} earn')
        self.go_on(page, '#step2Panel .money-when')
        self.fits(page, f'{name} when')
        page.fill('#salaryInput', '60000')
        self.fits(page, f'{name} when, with a salary')
        self.go_on(page, '#creditedToLabel')
        self.fits(page, f'{name} where')
        page.fill('#balanceInput', '35000')
        page.click('#primaryBtn')
        page.wait_for_selector('#bankError.show')
        self.fits(page, f'{name} where, no account picked')
        page.click('[data-bank="Other"]')
        self.fits(page, f'{name} where, another bank')
        page.click('[data-bank="HDFC"]')
        self.go_on(page, '#step3Panel')
        self.fits(page, f'{name} expense')
        page.fill('#quickAddInput', 'chai 20')
        page.click('#quickAddGoBtn')
        page.wait_for_selector('#understoodCard', state='visible')
        self.fits(page, f'{name} expense, read')
        self.go_on(page, '#finalPanel')
        page.wait_for_selector('#finalLeftCard', state='visible')
        self.fits(page, f'{name} done')

    def test_every_step_fits_a_small_phone_in_english(self):
        page = self.start()
        self.walk(page, 'en-small')
        self.assertRegex(page.inner_text('#finalPaydayDays'), r'^(1 day|\d+ days) to payday$')

    def test_every_step_fits_a_small_phone_in_hindi(self):
        page = self.start(language='hi', theme='dark')
        self.walk(page, 'hi-small')
        self.assertIn('वेतन आने में', page.inner_text('#finalPaydayDays'))

    def test_every_step_fits_a_small_phone_in_marathi(self):
        self.walk(self.start(language='mr'), 'mr-small')

    def test_every_step_fits_a_regular_phone(self):
        self.walk(self.start(theme='dark', width=390, height=844), 'en-regular')

    def test_the_money_step_is_two_screens_and_saves_what_was_typed(self):
        page = self.start()
        self.go_on(page, '#step1Panel')
        self.assertEqual(page.inner_text('#stepIndicator'), 'Step 1 of 4')
        self.go_on(page, '#paydayLabel')
        self.assertEqual(page.inner_text('#stepIndicator'), 'Step 2 of 4')
        self.assertFalse(page.locator('#balanceInput').is_visible())
        page.fill('#salaryInput', '60000')
        self.go_on(page, '#balanceInput')
        self.assertEqual(page.inner_text('#stepIndicator'), 'Step 3 of 4')
        self.assertFalse(page.locator('#salaryInput').is_visible())
        page.click('#backBtn')                                      # back one screen, with the salary still there
        page.wait_for_selector('#salaryInput', state='visible')
        self.assertEqual(page.input_value('#salaryInput'), '60,000')
        self.go_on(page, '#balanceInput')
        page.click('[data-bank="HDFC"]')
        page.fill('#balanceInput', '35000')
        self.go_on(page, '#step3Panel')
        self.assertEqual(page.inner_text('#stepIndicator'), 'Step 4 of 4')
        page.click('#backBtn')
        page.wait_for_selector('#balanceInput', state='visible')     # (the second money screen, the one before this)
        self.assertEqual(Income.objects.get(user=self.user).amount, Decimal('60000'))
        self.assertTrue(Account.objects.filter(user=self.user, name__icontains='HDFC').exists())

    def test_leaving_both_money_screens_empty_skips_them(self):
        page = self.start()
        self.go_on(page, '#step1Panel')
        self.go_on(page, '#paydayLabel')
        self.go_on(page, '#balanceInput')
        self.assertIn('Skip this step', page.inner_text('#primaryBtn'))
        self.go_on(page, '#step3Panel')
        self.assertFalse(Income.objects.filter(user=self.user).exists())
        self.assertTrue(OnboardingState.objects.get(user=self.user).step2_skipped)

    def test_another_payday_is_picked_from_a_sheet(self):
        page = self.start()
        self.go_on(page, '#step1Panel')
        self.go_on(page, '#paydayLabel')
        page.click('#otherPaydayChip')
        page.wait_for_selector('#otherPaydayGrid', state='visible')
        self.look(page, 'en-small other payday')
        box = page.locator('#otherPaydayGrid').bounding_box()
        self.assertEqual((round(box['x']), round(box['width']), round(box['y'] + box['height'])), (0, 360, 640))
        for day in range(1, 32):                                    # every day can be tapped: nothing lies over the sheet
            self.assertTrue(page.evaluate("d => { const b = document.querySelector(`.day-cell-btn[data-day='${d}']`), r = b.getBoundingClientRect(); return b.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); }", day), day)
        page.mouse.click(180, 60)                                   # outside: closed, and the 25th stays
        self.assertFalse(page.locator('#otherPaydayGrid').is_visible())
        self.assertIn('active', page.get_attribute('[data-payday="25"]', 'class'))
        page.click('#otherPaydayChip')
        page.click('.day-cell-btn[data-day="12"]')
        self.assertFalse(page.locator('#otherPaydayGrid').is_visible())
        self.assertEqual(page.inner_text('#otherPaydayChip'), 'Other · 12')
        self.fits(page, 'another payday')
        self.go_on(page, '#balanceInput')
        self.go_on(page, '#step3Panel')
        self.assertEqual(OnboardingState.objects.get(user=self.user).salary_day, 12)

    def test_the_button_stays_in_sight_above_a_keyboard(self):
        page = self.start()
        self.go_on(page, '#step1Panel')
        self.go_on(page, '#paydayLabel')
        page.set_viewport_size({'width': 360, 'height': 360})       # what a keyboard leaves
        page.focus('#salaryInput')
        page.wait_for_timeout(300)
        for part in ('#salaryInput', '#primaryBtn'):
            page.locator(part).scroll_into_view_if_needed()
            box = page.locator(part).bounding_box()
            self.assertTrue(0 <= box['y'] and box['y'] + box['height'] <= 360, (part, box))

    def test_a_computer_keeps_three_steps_and_one_money_screen(self):
        page = self.start(phone=False)
        self.look(page, 'desk welcome')
        self.go_on(page, '#step1Panel')
        self.assertEqual(page.inner_text('#stepIndicator'), 'Step 1 of 3')
        self.assertTrue(page.locator('.persona-card-desc').first.is_visible())
        self.look(page, 'desk earn')
        self.go_on(page, '#step2Panel')
        self.assertIn('Your money basics', page.inner_text('#step2Panel'))
        self.assertNotIn('Where does it land?', page.inner_text('#step2Panel'))
        self.look(page, 'desk money')
        page.fill('#salaryInput', '60000')
        page.click('[data-bank="HDFC"]')
        page.fill('#balanceInput', '35000')
        page.click('#otherPaydayChip')
        page.click('.day-cell-btn[data-day="12"]')
        self.assertTrue(page.locator('#otherPaydayGrid').is_visible())           # (in the page, as before)
        self.go_on(page, '#step3Panel')
        page.click('#backBtn')
        page.wait_for_selector('#salaryInput', state='visible')
        self.go_on(page, '#step3Panel')
        self.look(page, 'desk expense')
        self.go_on(page, '#finalPanel')
        self.look(page, 'desk done')

    def test_dark_uses_the_apps_own_colours(self):
        page = self.start(theme='dark', phone=False)
        self.go_on(page, '#step1Panel')
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.onboarding-card-container')).backgroundColor"), 'rgb(30, 30, 27)')
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('#stepIndicator')).color"), 'rgb(93, 202, 165)')

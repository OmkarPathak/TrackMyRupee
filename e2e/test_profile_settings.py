"""Settings → Profile, driven as a person would: every option is changed in the browser and checked to have been kept, the save bar
shows only on a change, Discard puts things back, the Insights tab saves its own form, and a phone has a usable page."""
from allauth.socialaccount.models import SocialAccount
from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse

from e2e.base import E2ETestCase, make_user

BAR = '#pf-savebar'
SAVE = f'{BAR} button[type=submit]'
TABS = {'appearance': ['Colours', 'Animations', 'Your dashboard'], 'alerts': ['Reminders', 'Alerts', 'On your phone’s lock screen'],
        'profile': ['About you', 'Your money month']}


class Base(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('profile-person')
        User.objects.filter(pk=self.user.pk).update(first_name='Asha', last_name='Rao')
        self.user.refresh_from_db()

    def profile(self):
        from expenses.models import UserProfile
        return UserProfile.objects.get(user=self.user)

    def open_page(self, phone=False):
        page = self.new_page(self.user, phone=phone)
        self.open(page, reverse('profile-settings'))
        page.wait_for_selector('#profile-form', state='attached')
        return page

    def bar_shown(self, page):
        return 'show' in (page.get_attribute(BAR, 'class') or '')

    def save(self, page):
        page.wait_for_function("document.querySelector('#pf-savebar').classList.contains('show')")
        page.click(SAVE)
        page.wait_for_load_state('load')


class PageTests(Base):
    def test_the_cards_and_their_options_are_all_there(self):
        page = self.open_page()
        for tab, titles in TABS.items():
            page.click(f'[data-set-link={tab}]')
            self.assertEqual(page.locator('#set-pane-profile .pf-title:visible').all_inner_texts(), titles)
        for selector in ('[name=first_name]', '[name=last_name]', '[name=auth_email]', '[name=salary_date]', '#loan-payments-setting input',
                         '#dashboard-view-simple', '#dashboard-view-detailed', '[name=daily_reminder]'):
            self.assertEqual(page.locator(selector).count(), 1, selector)
        self.assertEqual(page.locator('.dv-thumb').count(), 2)
        self.assertEqual(self.js_errors, [])

    def test_the_form_starts_with_the_saved_values(self):
        page = self.open_page()
        self.assertEqual(page.input_value('[name=first_name]'), 'Asha')
        self.assertEqual(page.input_value('[name=last_name]'), 'Rao')
        self.assertEqual(page.input_value('[name=auth_email]'), 'profile-person@example.com')
        self.assertEqual(page.input_value('[name=salary_date]'), '1')

    def test_on_a_computer_every_tab_uses_the_full_width_and_is_about_one_screen_tall(self):
        from expenses.models import UserProfile
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE', daily_reminder=True)
        with override_settings(INSIGHTS_ENGINE_MODE='on'):
            page = self.new_page(self.user)
            page.set_viewport_size({'width': 1600, 'height': 1000})
            self.open(page, reverse('profile-settings'))
            room = page.locator('.settings-content-wrapper').bounding_box()
            for tab in ('profile', 'appearance', 'alerts', 'home', 'insights'):
                page.click(f'[data-set-link={tab}]')
                boxes = page.evaluate("""() => [...document.querySelectorAll('.pf-card, .hp-pinned, #hp-list')].map(e => e.getBoundingClientRect())
                    .filter(r => r.width).map(r => [r.left, r.right, r.bottom + window.scrollY])""")
                self.assertAlmostEqual(min(b[0] for b in boxes), room['x'], delta=2, msg=tab)
                self.assertAlmostEqual(max(b[1] for b in boxes), room['x'] + room['width'], delta=2, msg=tab)
                self.assertLess(max(b[2] for b in boxes), 1100, tab)

    def test_nothing_runs_off_the_side_on_any_computer_width(self):
        from expenses.models import UserProfile
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE', daily_reminder=True)
        page = self.open_page()
        for width in (992, 1199, 1200, 1366, 1920):
            page.set_viewport_size({'width': width, 'height': 900})
            for tab in ('profile', 'appearance', 'alerts', 'home'):
                page.click(f'[data-set-link={tab}]')
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), f'{tab} at {width}')


class ComputerTabTests(Base):
    def test_a_change_on_one_tab_is_still_there_to_save_from_another(self):
        page = self.open_page()
        page.fill('[name=first_name]', 'Meera')
        page.click('[data-set-link=alerts]')
        page.click('#id_alert_budgets')
        page.click('[data-set-link=appearance]')
        self.assertTrue(self.bar_shown(page))
        self.save(page)
        self.wait_until(lambda: User.objects.get(pk=self.user.pk).first_name == 'Meera', 'the name was lost between the tabs')
        self.assertIs(self.profile().alert_prefs['budgets'], False)
        page.wait_for_selector('#dashboard-view-setting', state='visible')               # back on the tab it was saved from
        self.assertFalse(page.is_visible('[name=first_name]'))

    def test_the_bar_stays_while_the_simple_dashboard_tab_is_open(self):
        from expenses.models import UserProfile
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        page = self.open_page()
        page.fill('[name=first_name]', 'Meera')
        page.click('[data-set-link=home]')
        page.wait_for_timeout(300)
        self.assertTrue(page.locator(SAVE).is_visible())
        self.save(page)
        self.wait_until(lambda: User.objects.get(pk=self.user.pk).first_name == 'Meera', 'the name was not saved from the other tab')

    def test_an_address_that_needs_fixing_opens_its_own_tab(self):
        User.objects.create_user('someone', 'taken@example.com', 'pass12345!')
        page = self.open_page()
        page.fill('[name=auth_email]', 'not an address')                                  # stopped by the browser
        page.click('[data-set-link=alerts]')
        page.click(SAVE)
        page.wait_for_selector('[name=auth_email]', state='visible')
        page.fill('[name=auth_email]', 'taken@example.com')                               # refused by the app
        page.click('[data-set-link=alerts]')
        self.save(page)
        page.wait_for_selector('.pf-error', state='visible')

    def test_links_to_a_part_of_the_page_open_its_tab(self):
        for name, shown in (('#dashboard-view-setting', '#dashboard-view-setting'), ('#alerts-setting', '#id_alert_bills'), ('#alerts', '#id_alert_bills'),
                            ('#appearance', '#colours-setting'), ('#loan-payments-setting', '[name=first_name]'), ('#unknown', '[name=first_name]')):
            page = self.new_page(self.user)
            self.open(page, reverse('profile-settings') + name)
            page.wait_for_selector(shown, state='visible')
            page.close()
        page = self.open_page()                                                           # and while the page is already open
        page.evaluate("location.hash = '#dashboard-view-setting'")
        page.wait_for_selector('#dashboard-view-setting', state='visible')

    def test_a_window_made_narrow_shows_everything_again_and_wide_goes_back_to_the_tab(self):
        page = self.open_page()
        page.click('[data-set-link=alerts]')
        page.set_viewport_size({'width': 800, 'height': 900})
        page.wait_for_selector('[name=first_name]', state='visible')
        self.assertTrue(page.is_visible('#id_alert_bills'))
        page.set_viewport_size({'width': 1300, 'height': 900})
        page.wait_for_selector('[name=first_name]', state='hidden')
        self.assertTrue(page.is_visible('#id_alert_bills'))


class SaveBarTests(Base):
    def test_the_bar_shows_only_when_something_changes_and_discard_puts_it_back(self):
        page = self.open_page()
        self.assertFalse(self.bar_shown(page))
        page.fill('[name=first_name]', 'Meera')
        page.wait_for_function("document.querySelector('#pf-savebar').classList.contains('show')")
        page.click('#pf-discard')
        self.assertEqual(page.input_value('[name=first_name]'), 'Asha')
        self.assertFalse(self.bar_shown(page))
        self.assertEqual(User.objects.get(pk=self.user.pk).first_name, 'Asha')

    def test_changing_a_field_back_hides_the_bar(self):
        page = self.open_page()
        page.fill('[name=first_name]', 'Meera')
        page.wait_for_function("document.querySelector('#pf-savebar').classList.contains('show')")
        page.fill('[name=first_name]', 'Asha')
        page.wait_for_function("!document.querySelector('#pf-savebar').classList.contains('show')")


class SavingTests(Base):
    def test_the_names_are_saved(self):
        page = self.open_page()
        page.fill('[name=first_name]', 'Meera')
        page.fill('[name=last_name]', 'Nair')
        self.save(page)
        self.wait_until(lambda: User.objects.get(pk=self.user.pk).first_name == 'Meera', 'the first name was not saved')
        self.assertEqual(User.objects.get(pk=self.user.pk).last_name, 'Nair')
        self.assertEqual(page.input_value('[name=first_name]'), 'Meera')                # shown again after the save
        self.assertFalse(self.bar_shown(page))

    def test_the_payday_is_saved_and_shown_again(self):
        page = self.open_page()
        self.set_select(page, 'select[name="salary_date"]', '15')
        self.save(page)
        self.wait_until(lambda: self.profile().salary_date == 15, 'the payday was not saved')
        self.assertEqual(page.input_value('[name=salary_date]'), '15')

    def test_the_loan_switch_is_saved_and_details_opens_its_explanation(self):
        page = self.open_page()
        self.assertFalse(page.is_visible('#loan-details'))
        page.click('[data-pf-toggle=loan-details]')
        self.assertTrue(page.is_visible('#loan-details'))
        self.assertEqual(page.get_attribute('[data-pf-toggle=loan-details]', 'aria-expanded'), 'true')
        page.click('#loan-payments-setting .form-check-input')
        self.save(page)
        self.wait_until(lambda: self.profile().count_loan_payments_as_spending, 'the switch was not saved')
        page.click('#loan-payments-setting .form-check-input')
        self.save(page)
        self.wait_until(lambda: not self.profile().count_loan_payments_as_spending, 'the switch was not turned off')

    def test_the_dashboard_choice_is_saved_and_the_dashboard_follows_it(self):
        page = self.open_page()
        page.click('[data-set-link=appearance]')
        self.assertTrue(page.is_checked('#dashboard-view-detailed'))
        page.click('label[for=dashboard-view-simple]')
        self.assertTrue(page.is_checked('#dashboard-view-simple'))
        self.save(page)
        self.wait_until(lambda: self.profile().dashboard_view == 'SIMPLE', 'the dashboard choice was not saved')
        self.assertTrue(page.is_checked('#dashboard-view-simple'))
        self.open(page, reverse('home'))
        page.wait_for_selector('[class*="sdx-"]')                            # the Simple dashboard
        self.open(page, reverse('profile-settings'))
        page.click('[data-set-link=appearance]')
        page.click('label[for=dashboard-view-detailed]')
        self.save(page)
        self.wait_until(lambda: self.profile().dashboard_view == 'DETAILED', 'Detailed was not saved')

    def test_the_daily_reminder_switch_is_saved(self):
        from expenses.models import UserProfile
        UserProfile.objects.filter(user=self.user).update(daily_reminder=True)
        page = self.open_page()
        page.click('[data-set-link=alerts]')
        self.assertTrue(page.is_checked('[name=daily_reminder]'))
        page.click('[name=daily_reminder]')
        self.save(page)
        self.wait_until(lambda: not self.profile().daily_reminder, 'the reminder was not turned off')
        self.assertFalse(page.is_checked('[name=daily_reminder]'))

    def test_a_new_email_is_not_swapped_in_until_it_is_confirmed(self):
        page = self.open_page()
        page.fill('[name=auth_email]', 'new-address@example.com')
        self.save(page)
        page.wait_for_timeout(500)
        self.assertEqual(User.objects.get(pk=self.user.pk).email, 'profile-person@example.com')

    def test_an_address_that_belongs_to_someone_else_is_refused_with_a_message(self):
        User.objects.create_user('someone', 'taken@example.com', 'pass12345!')
        page = self.open_page()
        page.fill('[name=auth_email]', 'taken@example.com')
        self.save(page)
        page.wait_for_selector('.pf-error')
        self.assertIn('already assigned', page.inner_text('.pf-error'))
        self.assertEqual(User.objects.get(pk=self.user.pk).email, 'profile-person@example.com')

    def test_saving_clears_the_remembered_filters(self):
        page = self.open_page()
        page.evaluate("sessionStorage.setItem('tmr_filters:/expenses/', '{}')")
        page.fill('[name=first_name]', 'Meera')
        page.wait_for_function("document.querySelector('#pf-savebar').classList.contains('show')")
        page.evaluate("document.getElementById('profile-form').addEventListener('submit', e => { window.__submitted = "
                      "Object.keys(sessionStorage).filter(k => k.indexOf('tmr_filters:') === 0).length; })")
        page.click(SAVE)
        page.wait_for_load_state('load')
        self.assertEqual(page.evaluate("Object.keys(sessionStorage).filter(k => k.indexOf('tmr_filters:') === 0).length"), 0)


class SocialLoginTests(Base):
    def test_a_social_login_user_cannot_change_the_email_or_the_password(self):
        SocialAccount.objects.create(user=self.user, provider='google', uid='1')
        page = self.open_page()
        self.assertTrue(page.is_disabled('[name=auth_email]'))
        self.assertIn('Managed by social login', page.inner_text('.pf-page'))
        self.assertEqual(page.get_attribute('a.pf-link', 'aria-disabled'), 'true')


@override_settings(INSIGHTS_ENGINE_MODE='on')
class InsightsTabTests(Base):
    def test_the_tab_opens_and_the_address_names_it(self):
        page = self.open_page()
        self.assertTrue(page.is_visible('#set-pane-profile'))
        self.assertFalse(page.is_visible('#set-pane-insights'))
        page.click('[data-set-link=insights]')
        self.assertTrue(page.is_visible('#set-pane-insights'))
        self.assertFalse(page.is_visible('#set-pane-profile'))
        self.assertTrue(page.url.endswith('#insights'))
        page.click('[data-set-link=profile]')
        self.assertTrue(page.is_visible('#set-pane-profile'))

    def test_a_link_to_the_insights_address_lands_on_the_tab(self):
        page = self.new_page(self.user)
        self.open(page, reverse('profile-settings') + '#insights')
        page.wait_for_selector('#set-pane-insights', state='visible')
        self.assertFalse(page.is_visible('#set-pane-profile'))

    def test_the_insight_settings_are_saved_from_their_tab_and_it_stays_open(self):
        from expenses.insights import prefs
        page = self.open_page()
        page.click('[data-set-link=insights]')
        page.uncheck('#insights-module-budgets')
        self.set_select(page, '#insights-notify', 'quiet')
        self.set_select(page, '#insights-emergency', '9')
        page.uncheck('#insights-push')
        self.set_select(page, '#insights-digest', 'daily')
        page.click('text=Save insight settings')
        page.wait_for_load_state('load')
        self.wait_until(lambda: prefs.get(self.profile())['notify'] == 'quiet', 'the insight settings were not saved')
        saved = prefs.get(self.profile())
        self.assertEqual((saved['notify'], saved['push'], saved['digest']), ('quiet', False, 'daily'))
        self.assertIn('budgets', saved['modules_off'])
        page.wait_for_selector('#set-pane-insights', state='visible')                   # back on the Insights tab
        self.assertFalse(page.is_checked('#insights-module-budgets'))
        self.assertEqual(page.input_value('#insights-notify'), 'quiet')

    def test_turning_insights_off_is_saved(self):
        from expenses.insights import prefs
        page = self.open_page()
        page.click('[data-set-link=insights]')
        page.uncheck('#insights-enabled')
        page.click('text=Save insight settings')
        page.wait_for_load_state('load')
        self.wait_until(lambda: not prefs.get(self.profile())['enabled'], 'insights were not turned off')

    def test_the_insights_form_does_not_carry_the_profile_fields_and_the_profile_form_not_the_insights(self):
        page = self.open_page()
        self.assertEqual(page.evaluate("new FormData(document.getElementById('profile-form')).has('modules')"), False)
        self.assertEqual(page.evaluate("new FormData(document.querySelector('#insights form')).has('first_name')"), False)


class PhoneTests(Base):
    def test_a_phone_keeps_one_page_with_every_card_and_no_computer_tabs(self):
        page = self.open_page(phone=True)
        self.assertEqual(page.locator('.pf-title:visible').all_inner_texts(), TABS['profile'] + TABS['appearance'] + TABS['alerts'])
        self.assertEqual(page.locator('.pf-page [data-set-tab]:visible').count(), 0)

    def test_a_phone_can_change_and_save_with_the_bar_above_the_bottom_menu(self):
        page = self.open_page(phone=True)
        page.fill('[name=first_name]', 'Meera')
        page.wait_for_function("document.querySelector('#pf-savebar').classList.contains('show')")
        page.wait_for_timeout(400)                                                      # the bar fades in
        bar = page.locator(BAR).bounding_box()
        self.assertGreater(bar['y'], 0)
        self.assertLessEqual(bar['x'] + bar['width'], 391)                              # nothing sideways
        self.assertEqual(page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), True)
        page.click(SAVE)
        page.wait_for_load_state('load')
        self.wait_until(lambda: User.objects.get(pk=self.user.pk).first_name == 'Meera', 'the phone save did not work')

    def test_a_phone_shows_the_bar_only_beside_the_profile(self):
        from expenses.models import UserProfile
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        page = self.open_page(phone=True)
        page.fill('[name=first_name]', 'Meera')
        page.wait_for_function("document.querySelector('#pf-savebar').classList.contains('show')")
        page.click('#set-tab-home')
        self.assertFalse(page.locator(SAVE).is_visible())
        page.click('#set-tab-profile')
        self.assertTrue(page.locator(SAVE).is_visible())

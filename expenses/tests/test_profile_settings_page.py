"""The Profile settings page: short cards with one-line help, the Insights settings in a panel beside the reminder, a save bar that
appears only on a change, and a stylesheet that follows the theme and caps the width on a wide screen."""
import pathlib
import re

from allauth.socialaccount.models import SocialAccount
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from expenses.models import UserProfile

CSS = pathlib.Path('static/css/profile_page.css')
ENGINE_ON = override_settings(INSIGHTS_ENGINE_MODE='on')


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('pfuser', 'pf@example.com', 'pw', first_name='Asha', last_name='Rao')
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True, consent_granted=True, tier='PRO')
        self.client.force_login(User.objects.get(pk=self.user.pk))

    def page(self):
        return self.client.get(reverse('profile-settings')).content.decode()


class StructureTests(Base):
    def test_the_cards_are_in_the_planned_order(self):
        html = self.page()
        titles = ['About you', 'Your money month', 'Your dashboard', 'Reminders']
        positions = [html.index(f'class="pf-title">{title}</h2>') for title in titles]
        self.assertEqual(positions, sorted(positions))

    def test_the_title_and_intro(self):
        html = self.page()
        self.assertIn('>Profile</h1>', html)
        self.assertIn('Who you are and how TrackMyRupee works for you.', html)

    def test_the_fields_belong_to_one_form_by_id(self):
        html = self.page()
        self.assertEqual(html.count('id="profile-form"'), 1)
        for name in ('first_name', 'last_name', 'auth_email', 'daily_reminder', 'salary_date', 'count_loan_payments_as_spending', 'dashboard_view'):
            self.assertRegex(html, rf'<(input|select)[^>]*name="{name}"[^>]*form="profile-form"|<(input|select)[^>]*form="profile-form"[^>]*name="{name}"', name)

    def test_the_payday_reads_as_a_day(self):
        html = self.page()
        self.assertIn('>Day 1</option>', html)
        self.assertIn('>Day 31</option>', html)
        self.assertIn('Your month, budgets and dashboard run from this day.', html)

    def test_the_long_loan_explanation_is_behind_details(self):
        html = self.page()
        self.assertIn('id="loan-payments-setting"', html)
        self.assertIn('data-pf-toggle="loan-details"', html)
        self.assertRegex(html, r'id="loan-details" hidden>Off: only the interest part of an EMI')

    def test_the_dashboard_choice_is_compact_and_unchanged(self):
        html = self.page()
        self.assertIn('id="dashboard-view-setting"', html)
        self.assertEqual(html.count('class="dv-thumb"'), 2)
        self.assertRegex(html, r'id="dashboard-view-simple"[^>]*checked')

    def test_the_reminder_and_its_states_are_there(self):
        html = self.page()
        self.assertIn('data-reminder-optin data-variant="settings"', html)
        self.assertIn('9 pm', html)

    def test_a_sign_in_email_error_is_shown(self):
        other = User.objects.create_user('other', 'taken@example.com', 'pw')
        self.assertTrue(other.pk)
        response = self.client.post(reverse('profile-settings'), {'auth_email': 'taken@example.com', 'salary_date': '1'})
        self.assertContains(response, 'already assigned')
        self.assertContains(response, 'class="pf-error"')

    def test_year_in_review_is_a_slim_row_only_when_offered(self):
        self.assertNotIn('class="pf-title">Year in review', self.page())


class SocialLoginTests(Base):
    def test_a_social_user_sees_the_note_and_a_disabled_password_link(self):
        SocialAccount.objects.create(user=self.user, provider='google', uid='123')
        html = self.page()
        self.assertIn('Managed by social login. Email address cannot be changed.', html)
        self.assertRegex(html, r'<a href="[^"]*" class="pf-link" aria-disabled="true"')

    def test_other_users_can_change_their_password(self):
        html = self.page()
        self.assertIn('>Change password</a>', html)
        self.assertNotIn('aria-disabled="true" tabindex="-1">Change password', html)


class SavingTests(Base):
    def test_saving_still_works_from_the_new_form(self):
        response = self.client.post(reverse('profile-settings'), {'auth_email': 'pf@example.com', 'first_name': 'Meera', 'last_name': 'Rao',
                                                                  'salary_date': '12', 'dashboard_view': 'SIMPLE'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.get(pk=self.user.pk).first_name, 'Meera')
        profile = UserProfile.objects.get(user=self.user)
        self.assertEqual((profile.salary_date, profile.dashboard_view), (12, 'SIMPLE'))


class SaveBarTests(Base):
    def test_the_bar_is_in_the_page_with_a_primary_save_and_a_discard(self):
        html = self.page()
        self.assertIn('id="pf-savebar"', html)
        self.assertIn('You have unsaved changes', html)
        self.assertIn('id="pf-discard"', html)
        self.assertRegex(html, r'<button type="submit" class="btn-action-primary" form="profile-form">Save changes</button>')

    def test_the_script_tracks_changes_and_still_clears_saved_filters(self):
        html = self.page()
        for needle in ("new FormData(form)", "classList.toggle('show'", "form.reset()", "tmr_filters:", "location.hash.slice(1)"):
            self.assertIn(needle, html, needle)


class InsightsTabTests(Base):
    @ENGINE_ON
    def test_the_insights_are_their_own_tab_beside_the_profile_with_every_control(self):
        html = self.page()
        for needle in ('id="set-tab-profile"', 'id="set-tab-insights"', 'id="set-pane-profile"', 'id="set-pane-insights"'):
            self.assertIn(needle, html, needle)
        pane = html[html.index('id="set-pane-insights"'):]
        for needle in ('id="insights"', 'id="insights-enabled"', 'name="modules" value="budgets"', 'name="notify"', 'name="emergency_months"',
                       'id="insights-push"', 'name="digest"', 'Save insight settings', f'action="{reverse("insights-settings")}"'):
            self.assertIn(needle, pane, needle)
        self.assertIn('class="pf-topics"', pane)

    @ENGINE_ON
    def test_the_reminder_card_no_longer_holds_the_insights(self):
        html = self.page()
        self.assertNotIn('data-pf-toggle="insights-panel"', html)
        self.assertNotIn('Customise', html)

    @ENGINE_ON
    def test_the_save_bar_follows_every_tab_on_a_computer_and_only_the_profile_on_a_phone(self):
        html = self.page()
        self.assertGreater(html.index('id="pf-savebar"'), html.index('id="set-pane-insights"'))                # outside the tabs, so none hides it
        phone = CSS.read_text().split('@media (max-width: 991.98px) {\n    .pf-wide', 1)[1].split('\n}', 1)[0]
        self.assertIn('.pf-page[data-open="insights"] .pf-savebar { display: none; }', phone)

    def test_no_tabs_while_the_engine_is_off(self):
        html = self.page()
        self.assertNotIn('set-tab-insights', html)
        self.assertNotIn('set-pane-insights', html)

    @ENGINE_ON
    def test_saving_the_insight_settings_returns_to_the_insights_tab(self):
        response = self.client.post(reverse('insights-settings'), {'enabled': 'on', 'notify': 'normal'})
        self.assertEqual(response['Location'], reverse('profile-settings') + '#insights')


class StyleTests(TestCase):
    def css(self):
        return CSS.read_text()

    def test_only_theme_colours_and_the_apps_own_greens_are_used(self):
        css = self.css()
        self.assertTrue(set(re.findall(r'#[0-9a-fA-F]{3,8}', css)) <= {'#0F7657', '#4cc9a0', '#1e1e2d'})
        for rgba in re.findall(r'rgba\(([^)]*)\)', css):
            self.assertTrue(rgba.startswith(('var(--bs-', 'var(--brand', '0, 0, 0', '255, 255, 255')), rgba)

    def test_the_card_follows_the_theme_in_both_modes(self):
        css = self.css()
        self.assertIn('var(--color-surface', css)
        self.assertIn('[data-bs-theme="dark"] .pf-card', css)
        self.assertIn('[data-bs-theme="dark"] .pf-savebar', css)

    def test_a_computer_gets_the_full_width_in_two_columns_and_a_tablet_one_capped_column(self):
        css = self.css()
        self.assertRegex(css, r'@media \(min-width: 1200px\) \{\s+\.pf-cols \{ display: grid; grid-template-columns: repeat\(2, minmax\(0, 1fr\)\);')
        self.assertIn('@media (min-width: 768px) and (max-width: 991.98px) { .pf-page { max-width: 680px; } }', css)

    def test_the_insights_tab_is_one_capped_column_below_a_computer(self):
        self.assertIn('@media (max-width: 991.98px) { .pf-insights-pane { max-width: 640px; } }', self.css())

    def test_the_dashboard_cards_stay_small(self):
        self.assertIn('repeat(2, minmax(0, 240px))', self.css())

    def test_the_save_bar_is_hidden_until_shown_and_sits_above_the_phone_nav(self):
        css = self.css()
        bar = css.split('.pf-savebar {')[1].split('}')[0]
        self.assertIn('opacity: 0', bar)
        self.assertIn('pointer-events: none', bar)
        self.assertIn('.pf-savebar.show { opacity: 1;', css)
        self.assertIn('@media (max-width: 991.98px) { .pf-savebar { bottom: 6rem; } }', css)

    def test_motion_is_switched_off_for_people_who_ask_for_less(self):
        self.assertIn('@media (prefers-reduced-motion: reduce)', self.css())

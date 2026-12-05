"""The announcement pop-up: a picture (or a sparkle), a "New" pill, a headline in the app's own heading style, the text, one clear
button and a quiet way out, in a stylesheet that follows the theme and slides up as a sheet on a phone."""
import pathlib
import re
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from expenses.models import Announcement, UserProfile

ACCEPTED = {'cookie': {'choice': 'accepted', 'at': '2026-01-01T00:00:00+00:00', 'version': 'v1.0'}}
CSS = pathlib.Path('static/css/announcement_modal.css')


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('reader', 'reader@example.com', 'pw')
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True, consent_granted=True, prompt_state=dict(ACCEPTED))
        User.objects.filter(pk=self.user.pk).update(date_joined=timezone.now() - timedelta(days=30))
        self.client.force_login(User.objects.get(pk=self.user.pk))

    def modal(self, **fields):
        cache.clear()
        data = dict(title='Meet the thing', body='Short and **sweet**.\n\n- one\n- two', show_modal=True, audience='ALL',
                    cta_link='/settings/', cta_text='Take me there')
        data.update(fields)
        self.announcement = Announcement.objects.create(**data)
        html = self.client.get('/dashboard/').content.decode()
        start = html.index('class="modal fade announce-modal"')
        return html[start:html.index('<script>', start)]


class MarkupTests(Base):
    def test_the_button_closes_the_popup_as_well_as_following_its_link(self):
        html = self.modal()
        self.assertRegex(html, r'<a href="/settings/" onclick="followAnnouncement\(\'\d+\'\)" class="announce-cta">')
        page = self.client.get('/dashboard/').content.decode()
        self.assertIn('function followAnnouncement(id)', page)
        self.assertIn("modal.hide()", page)
        self.assertIn(".modal-backdrop", page)

    def test_the_parts_are_there_in_order(self):
        html = self.modal()
        for part in ('announce-modal', 'announce-card', 'announce-close', 'announce-scroll', 'announce-hero', 'announce-body',
                     'announce-pill', 'announce-title', 'announce-text', 'announce-actions', 'announce-cta', 'announce-later'):
            self.assertIn(part, html, part)

    def test_the_headline_is_a_heading_that_labels_the_dialog(self):
        html = self.modal()
        self.assertRegex(html, r'<h2 class="announce-title" id="announcementModalLabel">Meet the thing</h2>')
        self.assertIn('aria-labelledby="announcementModalLabel"', html)

    def test_it_says_that_it_is_new(self):
        self.assertIn('announce-pill"><i class="bi bi-stars" aria-hidden="true"></i>New</span>', self.modal())

    def test_the_text_is_rendered_as_markdown(self):
        html = self.modal()
        self.assertIn('<strong>sweet</strong>', html)
        self.assertIn('<li>one</li>', html)

    def test_the_button_leads_where_the_announcement_says_and_dismisses_it(self):
        html = self.modal()
        self.assertIn(f'href="/settings/" onclick="followAnnouncement(\'{self.announcement.id}\')" class="announce-cta"', html)
        self.assertIn('Take me there', html)
        self.assertIn('bi-arrow-right', html)

    def test_without_a_link_there_is_only_the_quiet_button(self):
        html = self.modal(cta_link='')
        self.assertNotIn('announce-cta', html)
        self.assertIn('announce-later', html)

    def test_the_quiet_button_and_the_cross_both_dismiss_it_for_good(self):
        html = self.modal()
        dismiss = f"dismissAnnouncement('{self.announcement.id}')"
        self.assertEqual(html.count(dismiss), 2)                      # the cross and the quiet button (the other button dismisses and closes)
        self.assertIn('Got it', html)
        self.assertIn('aria-label="Close"', html)

    def test_a_picture_goes_in_the_hero_and_is_decorative_for_screen_readers(self):
        with override_settings(MEDIA_ROOT='/tmp'):
            html = self.modal(image=SimpleUploadedFile('pic.png', b'\x89PNG\r\n\x1a\n', content_type='image/png'))
        self.assertRegex(html, r'<div class="announce-hero"><img src="[^"]+" alt="" loading="eager"></div>')

    def test_without_a_picture_there_is_a_sparkle(self):
        html = self.modal()
        self.assertIn('announce-hero-plain', html)
        self.assertIn('bi-stars', html)
        self.assertNotIn('<img', html)

    def test_the_old_look_is_gone(self):
        html = self.modal()
        for old in ('announcement-modal-header', 'announcement-modal-footer', 'btn btn-success', 'modal-lg', 'announcement-badge'):
            self.assertNotIn(old, html, old)

    def test_the_styles_come_from_the_stylesheet_not_from_the_page(self):
        cache.clear()
        Announcement.objects.create(title='x', body='y', show_modal=True, audience='ALL')
        page = self.client.get('/dashboard/').content.decode()
        self.assertIn('css/announcement_modal.css', page)
        self.assertNotIn('Feature Announcement Modal Styles', page)

    def test_the_show_once_per_session_script_is_unchanged(self):
        cache.clear()
        Announcement.objects.create(title='x', body='y', show_modal=True, audience='ALL')
        page = self.client.get('/dashboard/').content.decode()
        for needle in ("announcement_seen_' + announcementId", "dismissed_announcement_' + announcementId", 'cookie-consent-banner'):
            self.assertIn(needle, page)

    def test_a_page_without_an_announcement_loads_none_of_it(self):
        page = self.client.get('/dashboard/').content.decode()
        self.assertNotIn('announce-modal', page)
        self.assertNotIn('announcement_modal.css', page)


class StyleTests(TestCase):
    def css(self):
        return CSS.read_text()

    def test_only_the_apps_own_colours_are_used(self):
        css = self.css()
        self.assertEqual(set(re.findall(r'#[0-9a-fA-F]{3,8}', css)), {'#0F7657', '#0A5C42', '#4cc9a0', '#ffffff'})
        for rgba in re.findall(r'rgba\(([^)]*)\)', css):
            self.assertTrue(rgba.startswith(('var(--bs-', '0, 0, 0', '255, 255, 255')), rgba)

    def test_the_headline_uses_the_apps_heading_style_not_a_special_face(self):
        css = self.css()
        title = css.split('.announce-title {')[1].split('}')[0]
        self.assertIn('font-family: inherit', title)
        self.assertIn('font-weight: 700', title)
        self.assertNotIn('Instrument Serif', css)
        self.assertNotIn('serif', css)

    def test_dark_mode_is_handled(self):
        css = self.css()
        for selector in ('[data-bs-theme="dark"] .announce-card', '[data-bs-theme="dark"] .announce-pill',
                         '[data-bs-theme="dark"] .announce-text a', '[data-bs-theme="dark"] .announce-hero img'):
            self.assertIn(selector, css, selector)

    def test_on_a_phone_it_slides_up_as_a_sheet_with_the_button_in_view(self):
        css = self.css()
        phone = css.split('@media (max-width: 575.98px)')[1]
        self.assertIn('align-items: flex-end', phone)
        self.assertIn('translateY(100%)', phone)
        self.assertIn('border-radius: 1.5rem 1.5rem 0 0', phone)
        self.assertIn('env(safe-area-inset-bottom)', phone)
        self.assertIn('.announce-card::before', phone)                     # the grab handle

    def test_only_the_text_scrolls_so_the_button_stays_put(self):
        css = self.css()
        self.assertIn('.announce-scroll { flex: 1 1 auto; overflow-y: auto;', css)
        self.assertIn('.announce-actions { flex: 0 0 auto;', css)

    def test_motion_is_switched_off_for_people_who_ask_for_less(self):
        css = self.css()
        self.assertIn('@media (prefers-reduced-motion: reduce)', css)
        reduced = css.split('@media (prefers-reduced-motion: reduce)')[1].split('/* On a phone')[0]
        self.assertIn('animation: none', reduced)

    def test_keyboard_users_can_see_where_they_are(self):
        css = self.css()
        for control in ('.announce-close:focus-visible', '.announce-cta:focus-visible', '.announce-later:focus-visible'):
            self.assertIn(control, css, control)

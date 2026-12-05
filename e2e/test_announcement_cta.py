"""The announcement pop-up's button: it opens its page and the pop-up goes, with nothing left over the page."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_user


class AnnouncementButtonTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.models import Announcement, UserProfile
        from datetime import timedelta

        from django.contrib.auth.models import User
        from django.utils import timezone
        self.user = make_user('announced')
        User.objects.filter(pk=self.user.pk).update(date_joined=timezone.now() - timedelta(days=30))     # not a first-day visitor
        self.user = User.objects.get(pk=self.user.pk)
        UserProfile.objects.filter(user=self.user).update(
            prompt_state={'cookie': {'choice': 'accepted', 'at': '2026-01-01T00:00:00+00:00', 'version': 'v1.0'}})
        self.make = lambda link: Announcement.objects.create(
            title='Your dashboard, your way', body='Drag and drop.', show_modal=True, audience='ALL', cta_link=link, cta_text='Customise')

    def shown(self, page, path):
        self.open(page, path)
        page.wait_for_selector('#announcementModal.show')

    def gone(self, page):
        page.wait_for_function("document.body !== null")                  # (the button may be taking the page to another one)
        page.wait_for_selector('#announcementModal', state='hidden')
        page.wait_for_function("document.querySelectorAll('.modal-backdrop').length === 0")
        self.assertFalse(page.evaluate("document.body.classList.contains('modal-open')"))

    def test_the_button_opens_its_page_and_the_popup_is_gone(self):
        self.make(reverse('goal-list'))
        page = self.new_page(self.user)
        self.shown(page, reverse('home'))
        page.click('.announce-cta')
        page.wait_for_url('**' + reverse('goal-list'))
        self.gone(page)

    def test_a_link_to_the_page_already_open_closes_it_too(self):
        self.make(reverse('home') + '#top')
        page = self.new_page(self.user)
        self.shown(page, reverse('home'))
        page.click('.announce-cta')
        self.gone(page)
        page.wait_for_function("!document.body.style.paddingRight")                              # the page is as it was

    def test_it_is_not_shown_again_after_following_the_button(self):
        announcement = self.make(reverse('goal-list'))
        page = self.new_page(self.user)
        self.shown(page, reverse('home'))
        page.click('.announce-cta')
        self.gone(page)
        self.assertEqual(page.evaluate(f"localStorage.getItem('dismissed_announcement_{announcement.id}')"), '1')

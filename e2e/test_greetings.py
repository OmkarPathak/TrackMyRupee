"""The line after the greeting: on the simple dashboard of a phone, and in the top bar where there is room for it."""
import os
from unittest import mock

from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user

LONGEST = {'en': 'A quick note now saves guessing later.', 'hi': 'अभी लिख लें, बाद में याद नहीं करना पड़ेगा।', 'mr': 'आत्ता नोंद करा, नंतर आठवावे लागणार नाही.'}


class GreetingTests(E2ETestCase):
    def test_it_is_seen_and_fits(self):
        from expenses.models import UserProfile
        for language, text in LONGEST.items():
            user = make_user(f'greet{language}')                                    # (the app remembers a person's language)
            user.first_name = 'Aishwarya'
            user.save()
            make_account(user, 'Bank', 'SAVINGS_ACCOUNT', 9000)
            UserProfile.objects.filter(user=user).update(language=language, dashboard_view=UserProfile.SIMPLE_DASHBOARD)
            with mock.patch('expenses.greetings.line', return_value=text), mock.patch('expenses.greetings.opening', return_value=('Hope your day is going well, ', 'Aishwarya', '?')):
                for width, seen in ((320, True), (390, True), (1000, False), (1200, True), (1440, True)):
                    page = self.new_page(user, phone=width < 500)
                    page.set_viewport_size({'width': width, 'height': 800})
                    self.open(page, reverse('home'))
                    page.wait_for_timeout(300)
                    lines = page.locator('[data-greeting-line]:visible')
                    self.assertEqual(lines.all_inner_texts(), [text] if seen else [], f'{language} {width}')
                    self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth - innerWidth'), 0, f'{language} {width}')
                    if width >= 1200:
                        box, add = lines.bounding_box(), page.locator('#navbarContent .navbar-nav').bounding_box()
                        self.assertLess(box['x'] + box['width'], add['x'])
                        self.assertLess(box['height'], 30)                            # on one line
                    if os.environ.get('SHOTS'):
                        page.screenshot(path=f'{os.environ["SHOTS"]}/{language}{width}.png', clip={'x': 0, 'y': 0, 'width': width, 'height': 230})
                    page.close()

"""The "Remind me at 9 pm" button of the last welcome screen holds its words on a phone, in every language."""
from django.urls import reverse

from expenses.models import UserProfile

from .base import E2ETestCase, make_user


class ReminderButtonTests(E2ETestCase):
    def test_the_words_stay_inside_the_button(self):
        for language in ('en', 'hi', 'mr'):
            with self.subTest(language):
                user = make_user(f'welcome-{language}')
                UserProfile.objects.filter(user=user).update(has_seen_tutorial=False, language=language)
                page = self.new_page(user, phone=True)
                self.open(page, reverse('onboarding'))
                spill = page.evaluate("""() => {
                    const button = document.querySelector('[data-reminder-enable]');
                    for (let n = button; n && n !== document.body; n = n.parentElement) { n.hidden = false; n.classList.remove('d-none');
                        if (getComputedStyle(n).display === 'none') n.style.display = 'block'; }
                    return [button.scrollWidth - button.clientWidth, button.clientWidth];
                }""")
                self.assertLessEqual(spill[0], 0)
                self.assertGreater(spill[1], 80)

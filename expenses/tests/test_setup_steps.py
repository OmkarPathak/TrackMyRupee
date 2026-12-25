"""Every step of "Finish setting up" leads somewhere that can finish it, for every kind of account."""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses import onboarding_v2
from expenses.models import UserProfile

PERSONAS = ('SALARIED', 'FREELANCER', 'FAMILY', 'STUDENT')


class SetupStepLinkTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('brand-new', password='pw')
        UserProfile.objects.get_or_create(user=self.user)
        UserProfile.objects.filter(user=self.user).update(
            onboarding_completed_at=timezone.now(), has_seen_tutorial=True, app_tour_pending=False, consent_granted=True,
            prompt_state={'cookie': {'choice': 'declined'}})
        state = onboarding_v2.get_or_create_onboarding_state(self.user)
        state.step2_skipped = state.step3_skipped = True              # nothing filled in: every step is on the list
        state.save()

    def fresh(self):
        return User.objects.get(pk=self.user.pk)

    def test_each_link_opens_its_own_page(self):
        for tier in ('FREE', 'PRO'):
            for persona in PERSONAS:
                UserProfile.objects.filter(user=self.user).update(persona=persona, tier=tier)
                self.client.force_login(self.fresh())
                items, _done, _total = onboarding_v2.get_checklist_items(self.fresh())
                for item in items:
                    if item['done']:
                        continue
                    with self.subTest(tier=tier, persona=persona, step=item['id']):
                        url = str(item['flow_url'])
                        self.assertNotIn(url, ('', '/dashboard/', reverse('home')))
                        response = self.client.get(url, follow=True)
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.redirect_chain, [])

    def test_the_card_counts_the_same_steps_on_both_dashboards(self):
        self.client.force_login(self.fresh())
        _items, done, total = onboarding_v2.get_checklist_items(self.fresh())
        for view in ('simple', 'detailed'):
            response = self.client.get(reverse('home') + f'?view={view}')
            self.assertEqual((response.context['setup']['done'], response.context['setup']['total']), (done, total), view)
            self.assertContains(response, f'{done} of {total} done')
            self.assertNotContains(response, 'data-nudge="setup-done"')

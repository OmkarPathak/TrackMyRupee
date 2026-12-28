"""A list page's insight line comes with the page when it is stored already, so the list under it does not jump."""
from unittest import mock

from django.test import override_settings
from django.urls import reverse

from expenses.insights import engine
from expenses.models import InsightState, UserProfile

from .base import ENGINE_ON, InsightBase

LATER = 'hx-get="/insights/panel/?surface=module&modules=expenses,cashflow&strip=1"'


@ENGINE_ON
class StripInPageTests(InsightBase):
    def setUp(self):
        super().setUp()
        self.life()

    def page(self):
        return self.client.get(reverse('expense-list')).content.decode()

    def test_asked_for_later_until_something_is_stored(self):
        self.assertIn(LATER, self.page())

    def test_part_of_the_page_afterwards_and_the_same_as_the_panel_gives(self):
        engine.refresh(self.user, profile=self.profile)
        html = self.page()
        self.assertNotIn(LATER, html)
        panel = self.client.get(reverse('insights-panel') + '?surface=module&modules=expenses,cashflow&strip=1').content.decode()
        shown = [str(u) for u in InsightState.objects.values_list('uuid', flat=True) if f'insight-{u}' in html]
        self.assertTrue(shown)
        self.assertEqual(shown, [str(u) for u in InsightState.objects.values_list('uuid', flat=True) if f'insight-{u}' in panel])

    def test_after_a_change_the_stored_ones_show_and_fresh_ones_are_worked_out_behind_the_page(self):
        engine.refresh(self.user, profile=self.profile)
        UserProfile.objects.filter(user=self.user).update(insights_stale=True)
        with mock.patch('expenses.insights.engine.needs_refresh', return_value=True):
            self.assertIn(LATER, self.page())                                       # nowhere to run them but the request: as before
            with override_settings(INSIGHTS_REFRESH_IN_BACKGROUND=True), \
                    mock.patch('expenses.insights.engine.refresh_in_background') as behind:
                self.assertNotIn(LATER, self.page())
        behind.assert_called_once_with(self.user.pk)

    def test_trouble_with_it_never_breaks_the_page(self):
        engine.refresh(self.user, profile=self.profile)
        with mock.patch('expenses.insights.views.engine.generate', side_effect=RuntimeError('boom')):
            self.assertIn(LATER, self.page())

    @override_settings(INSIGHTS_ENGINE_MODE='off')
    def test_nothing_while_insights_are_off(self):
        self.assertNotIn('modules=expenses,cashflow', self.page())

"""Today's note (engine.daily_note, rules/daily.py) and what the check-in may ask about the reminder."""
import json
from datetime import timedelta
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone, translation

from expenses import prompts
from expenses.insights import engine, prefs, registry
from expenses.insights.types import Surface
from expenses.models import InsightState, NothingSpentDay, SavingsGoal, UserProfile

from .base import ENGINE_ON, NOW, TODAY, InsightBase


@ENGINE_ON
class DailyNoteTests(InsightBase):
    tier = 'FREE'

    def setUp(self):
        super().setUp()
        self.life()
        self.category('Dining', 30000)

    def note(self, days=0):
        return engine.daily_note(self.user, profile=UserProfile.objects.get(user=self.user), now=NOW + timedelta(days=days))

    def test_it_stays_the_same_all_day_and_does_not_come_back_for_two_weeks(self):
        seen = []
        for n in range(8):
            first = self.note(n)
            self.assertEqual(first, self.note(n))
            if first:
                seen.append(first['text'])
        self.assertGreaterEqual(len(seen), 4)
        self.assertEqual(len(seen), len(set(seen)))

    def test_the_same_subject_in_a_new_month_is_still_a_repeat(self):
        kinds = {engine._note_subject(InsightState(rule_id='r', dedupe_key=key)) for key in
                 ('timing:2026-10', 'timing:2026-11', 'timing')}
        self.assertEqual(kinds, {('r', 'timing')})
        self.assertEqual(engine._note_subject(InsightState(rule_id='r', dedupe_key='2026-W43')), ('r', ''))

    def test_one_sentence_with_somewhere_to_read_more(self):
        for n in range(6):
            note = self.note(n)
            if note:
                self.assertRegex(note['text'], r'^[^.]+(\.\d[^.]*)*\.?$')
                self.assertTrue(note['url'].startswith('/') and note['link'])

    def test_every_rule_that_can_be_a_note_reads_on_its_own_in_every_language(self):
        for rule in registry.all_rules():
            if rule.id in engine.NOTE_SKIP or not {Surface.DASHBOARD, Surface.NOTE} & rule.surfaces:
                continue
            for lang in ('en', 'hi', 'mr'):
                with translation.override(lang):
                    for insight in rule.evaluate(rule.sample(lang)):
                        note = engine._as_note(insight)
                        self.assertTrue(note['text'].strip(), rule.id)
                        self.assertNotRegex(note['text'], r'^(It|There) ', rule.id)      # says what it is about

    def test_nothing_locked_and_nothing_when_insights_are_off(self):
        for n in range(8):
            self.note(n)
        self.assertFalse(InsightState.objects.filter(note_on__isnull=False, locked=True).exists())
        prefs.save(self.profile, enabled=False, modules_off=[], notify='normal', push=False, emergency_months=6, digest='off')
        self.assertIsNone(self.note())

    def test_a_note_only_fact_is_shown_nowhere_else(self):
        engine.refresh(self.user, profile=self.profile)
        for surface in (Surface.DASHBOARD, Surface.MODULE, Surface.ANALYTICS, Surface.BELL):
            shown = {row.rule_id for _i, row in engine.candidates(self.user, surface)}
            self.assertFalse(shown & {'expenses.vs_last_time', 'expenses.top_category', 'budgets.room_left', 'calendar.quiet_days'})

    def test_it_counts_what_was_just_added(self):
        engine.refresh(self.user, profile=self.profile)
        NothingSpentDay.objects.create(user=self.user, date=TODAY)
        self.spend(9000, TODAY, 'Groceries')
        self.note()
        up = InsightState.objects.filter(user=self.user, rule_id='expenses.vs_last_time', dedupe_key__startswith='up:groceries')
        self.assertTrue(up.exists() or InsightState.objects.filter(dedupe_key__startswith='up:dining').exists())
        self.assertFalse(self.user.profile.insights_stale)

    def test_calendar_and_limit_facts(self):
        for day in (3, 4, 5):
            NothingSpentDay.objects.create(user=self.user, date=TODAY.replace(day=day))
        engine.refresh(self.user, profile=self.profile)
        said = [s.payload['message'] for s in InsightState.objects.filter(rule_id__in=('calendar.quiet_days', 'budgets.room_left'))]
        self.assertCountEqual(said, ['3 days this month had nothing spent.', 'Dining has ₹8k left for the next 9 days.'])

    def test_a_goal_is_named(self):
        SavingsGoal.objects.create(user=self.user, name='Goa trip', target_amount=1000, current_amount=500, currency='₹')
        rule = registry.get('goals.milestone')
        self.assertIn('Goa trip', engine._as_note(rule.evaluate(rule.sample())[0])['text'])

    def test_the_drawer_and_home_give_the_same_note_once_today_is_filled(self):
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE', consent_granted=True)
        panel = reverse('insights-panel') + '?surface=dashboard&strip=1&limit=1&note=1'
        self.assertNotIn('simple-note', self.client.get(panel).content.decode())
        status = reverse('day-check-status') + '?full=1'
        self.assertIsNone(self.client.get(status).json()['note'])
        told = self.client.post(reverse('day-check-mark'), json.dumps({'day': TODAY.isoformat(), 'on': True, 'full': True}),
                                content_type='application/json').json()['note']
        self.assertTrue(told['text'])
        self.assertEqual(self.client.get(status).json()['note'], told)
        self.assertContains(self.client.get(panel), told['text'])
        self.assertNotIn('note', self.client.get(reverse('day-check-status')).json())

    def test_with_no_new_note_the_insight_stays(self):
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE', consent_granted=True)
        self.client.post(reverse('day-check-mark'), json.dumps({'day': TODAY.isoformat(), 'on': True}),
                         content_type='application/json')
        panel = reverse('insights-panel') + '?surface=dashboard&strip=1&limit=1'
        with patch.object(engine, 'daily_note', return_value=None):
            self.assertEqual(self.client.get(panel + '&note=1').content, self.client.get(panel).content)
            with patch.object(engine, 'note_closed', return_value=True):
                self.assertEqual(self.client.get(panel + '&note=1').content, b'')

    def test_a_full_stop_in_a_name_does_not_end_the_sentence(self):
        for text, first in (('St. Mary fees are due. Pay them.', 'St. Mary fees are due.'),
                            ('A. R. Stores had the most. See it.', 'A. R. Stores had the most.'),
                            ('Misc. items came to 1.5 lakh. More.', 'Misc. items came to 1.5 lakh.'),
                            ('Food has ₹200 left. It resets soon.', 'Food has ₹200 left.'),
                            ('No full stop here', 'No full stop here')):
            self.assertEqual(engine._first_sentence(text), first)

    @override_settings(INSIGHTS_ENGINE_MODE='off')
    def test_no_note_while_the_engine_is_off(self):
        NothingSpentDay.objects.create(user=self.user, date=TODAY)
        self.assertIsNone(self.client.get(reverse('day-check-status') + '?full=1').json()['note'])


class DrawerQuestionTests(InsightBase):
    def ask(self, state=None, amount='₹500', **fields):
        UserProfile.objects.filter(user=self.user).update(prompt_state=state or {}, **fields)
        self.user = type(self.user).objects.get(pk=self.user.pk)
        return prompts.drawer_question(self.user, amount=amount)

    def test_when_it_asks(self):
        self.assertEqual(self.ask(), 'ask')
        later = {'reminder': {'n': 1, 'until': (timezone.now() + timedelta(days=2)).isoformat()}}
        self.assertEqual(self.ask(later), '')
        self.assertEqual(self.ask({'reminder': {'n': 4, 'until': '2020-01-01T00:00:00+00:00'}}), '')
        self.assertEqual(self.ask(daily_reminder=False), '')

    def test_amounts_are_asked_about_once_and_only_with_an_example(self):
        on = {'reminder': {'accepted': True}}
        self.assertEqual(self.ask(on, reminder_amounts=False), 'amounts')
        self.assertEqual(self.ask(on, amount=''), '')
        self.assertEqual(self.ask({**on, 'reminder_amounts': {'choice': 'off'}}), '')
        self.assertEqual(self.ask(on, reminder_amounts=True), '')

    def test_the_answer_is_the_setting(self):
        def send(value):
            return self.client.post(reverse('prompt-state'), json.dumps({'key': 'reminder_amounts', 'action': 'choice', 'value': value}),
                                    content_type='application/json').status_code
        UserProfile.objects.filter(user=self.user).update(reminder_amounts=False)
        self.assertEqual(send('on'), 200)
        self.assertTrue(UserProfile.objects.get(user=self.user).reminder_amounts)
        self.assertEqual(send('off'), 200)
        self.assertFalse(UserProfile.objects.get(user=self.user).reminder_amounts)
        self.assertEqual(send('maybe'), 400)

    def test_the_example_sentence_is_translated_and_keeps_its_placeholder(self):
        # {% trans %} looks up a "%s" msgid as "%%s", so the amount has a named placeholder instead
        for language in ('hi', 'mr'):
            with translation.override(language):
                html = render_to_string('components/day_drawer.html')
            example = html.split('data-word="example">')[1].split('</span>')[0]
            self.assertIn('{amount}', example)
            self.assertNotIn('It would say', example)


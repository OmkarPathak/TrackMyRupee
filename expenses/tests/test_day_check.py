"""The daily check-in (expenses/day_log.py): which days are filled, "spent nothing", and what the 9 pm reminder says."""
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation
from webpush.models import PushInformation, SubscriptionInfo

from expenses import day_log
from expenses.models import Expense, Income, NothingSpentDay, UserProfile

TODAY = date(2026, 12, 24)          # a Thursday


def at(day, hour=21):
    return timezone.make_aware(datetime(day.year, day.month, day.day, hour))


class DayCheckCase(TestCase):
    def setUp(self):
        self.user = self.make_user('riya')
        clock = patch('django.utils.timezone.now', return_value=at(TODAY))
        clock.start()
        self.addCleanup(clock.stop)

    def make_user(self, name, joined=date(2026, 12, 1)):
        user = User.objects.create_user(name, password='x')
        User.objects.filter(pk=user.pk).update(date_joined=at(joined))
        UserProfile.objects.filter(user=user).update(currency='₹', salary_date=1)
        return User.objects.get(pk=user.pk)

    def spend(self, *days, user=None, description='Chai', amount='100', typed=None):
        for day in days:
            expense = Expense.objects.create(user=user or self.user, date=day, amount=Decimal(amount), base_amount=Decimal(amount),
                                             category='Food', description=description)
            Expense.objects.filter(pk=expense.pk).update(created_at=at(typed or day))

    def nothing(self, *days, user=None):
        for day in days:
            mark = NothingSpentDay.objects.create(user=user or self.user, date=day)
            NothingSpentDay.objects.filter(pk=mark.pk).update(created_at=at(day))

    def fill_until(self, last):
        self.spend(*[date(2026, 12, d) for d in range(1, last + 1)])


class FilledDaysTests(DayCheckCase):
    def test_every_kind_of_day(self):
        self.spend(date(2026, 12, 22))
        Income.objects.create(user=self.user, date=date(2026, 12, 20), amount=Decimal('5'), base_amount=Decimal('5'), source='Salary')
        self.nothing(date(2026, 12, 23))
        days = day_log.month_days(self.user, TODAY, TODAY)
        self.assertEqual([days[date(2026, 12, d)] for d in (20, 21, 22, 23, 24, 25)],
                         ['logged', 'blank', 'logged', 'nothing', 'today', 'future'])
        self.assertEqual(day_log.counts(days, TODAY), {'filled': 3, 'total': 24, 'goal': 31})

    def test_days_before_joining_are_left_out_unless_something_was_added_there(self):
        late = self.make_user('late', joined=date(2026, 12, 20))
        self.assertEqual(day_log.counts(day_log.month_days(late, TODAY, TODAY), TODAY), {'filled': 0, 'total': 5, 'goal': 12})
        self.spend(date(2026, 12, 11), user=late)
        self.assertEqual(day_log.counts(day_log.month_days(late, TODAY, TODAY), TODAY), {'filled': 1, 'total': 14, 'goal': 21})

    def test_the_week_and_the_question_reach_back_into_last_month(self):
        self.spend(*[date(2026, 12, d) for d in range(1, 32)])
        today = date(2027, 1, 2)
        info = day_log.status(self.user, today)
        self.assertEqual([d['state'] for d in info['week']], ['logged'] * 4 + ['blank', 'today', 'future'])
        self.assertEqual(info['ask'], {'iso': '2027-01-01', 'text': 'Fri, 1 Jan is blank.'})

    def test_today_is_only_asked_about_in_the_evening(self):
        self.fill_until(23)
        self.assertIsNone(day_log.status(self.user, TODAY, hour=17)['ask'])
        self.assertEqual(day_log.status(self.user, TODAY, hour=18)['ask'], {'iso': '2026-12-24', 'text': 'Nothing logged today.'})

    def test_wording_once_filled(self):
        self.fill_until(20)
        self.nothing(TODAY)
        info = day_log.status(self.user, TODAY)
        self.assertEqual((info['done_title'], info['done_note']), ('Today is filled', '21 of 24 days this month'))
        self.assertEqual(info['blank'], {'iso': '2026-12-23', 'text': 'Wed, 23 Dec is still blank.'})
        self.nothing(date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23))
        info = day_log.status(self.user, TODAY, date(2026, 12, 23))
        self.assertEqual((info['done_title'], info['done_note'], info['blank']), ('Every day is filled', '24 of 24. 7 more days complete December.', None))


class SpendTomorrowTests(DayCheckCase):
    def figure(self, today=TODAY, **safe):
        safe = {'status': 'on_track', 'safe_today': Decimal('2922'), **safe}
        with patch('expenses.dashboard_simple.safe_to_spend', return_value=safe) as asked:
            text = day_log.spend_tomorrow(self.user, today)
        return text, asked

    def test_it_is_homes_figure_for_the_day_after(self):
        text, asked = self.figure()
        self.assertEqual(text, '₹2,922')
        self.assertEqual(asked.call_args.args[1], TODAY + timedelta(days=1))

    def test_no_figure_without_a_budget_or_with_one_used_up(self):
        self.assertEqual(day_log.spend_tomorrow(self.user, TODAY), '')
        self.assertEqual(self.figure(status='over')[0], '')
        self.assertEqual(self.figure(safe_today=Decimal('0'))[0], '')

    def test_no_figure_when_tomorrow_starts_a_new_budget_month(self):
        self.assertEqual(self.figure(today=date(2026, 12, 31))[0], '')


class MarkingTests(DayCheckCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def mark(self, client=None, **body):
        return (client or self.client).post(reverse('day-check-mark'), json.dumps(body), content_type='application/json')

    def test_marking_and_taking_back(self):
        reply = self.mark(day='2026-12-23').json()
        self.assertEqual(reply['done_state'], 'nothing')
        self.mark(day='2026-12-23')                                             # twice is once
        self.assertEqual(NothingSpentDay.objects.filter(user=self.user).count(), 1)
        self.assertTrue(self.mark(day='2026-12-23', on=False).json()['is_open'])
        self.assertFalse(NothingSpentDay.objects.exists())

    def test_a_day_ahead_or_nonsense_is_refused(self):
        for day in ('2026-12-25', 'soon', None):
            self.assertEqual(self.mark(day=day).status_code, 400)
        self.assertEqual(self.client.post(reverse('day-check-mark'), '[1]', content_type='application/json').status_code, 400)
        self.assertFalse(NothingSpentDay.objects.exists())

    def test_days_kept_in_the_browser_move_to_the_account(self):
        self.nothing(date(2026, 12, 2))
        self.mark(**{'import': ['2026-12-02', '2026-12-05', '2027-01-01', 'x', None]})
        self.assertEqual(list(NothingSpentDay.objects.order_by('date').values_list('date', flat=True)), [date(2026, 12, 2), date(2026, 12, 5)])

    def test_the_demo_sees_the_answer_but_nothing_is_saved(self):
        demo = self.make_user('demo')
        client = Client()
        client.force_login(demo)
        self.assertEqual(self.mark(client, day='2026-12-23').json()['done_state'], 'nothing')
        self.mark(client, **{'import': ['2026-12-05']})
        self.assertFalse(NothingSpentDay.objects.exists())

    def test_it_is_private_to_the_person(self):
        self.nothing(TODAY, user=self.make_user('other'))
        self.assertTrue(self.client.get(reverse('day-check-status')).json()['is_open'])
        for name in ('day-check-status', 'day-check-drawer', 'day-check'):
            self.assertEqual(Client().get(reverse(name)).status_code, 302)

    def test_the_calendar_shows_the_marked_days_of_its_month(self):
        self.nothing(date(2026, 12, 5), date(2026, 12, 9))
        self.assertContains(self.client.get(reverse('calendar-month', args=[2026, 12])), 'data-nothing="2026-12-05,2026-12-09"')
        self.assertContains(self.client.get(reverse('calendar-month', args=[2026, 11])), 'data-nothing=""')

    def test_the_drawer_has_the_whole_expense_form_and_no_page_carries_it(self):
        html = self.client.get(reverse('day-check-drawer')).content.decode()
        for piece in ('id="tmr-composer"', 'data-drawer', 'id="tmr-amount"', 'id="tmr-currency"', 'id="tmr-date-group"', 'id="tmr-description"',
                      'id="tmr-category"', 'id="tmr-account"', 'id="tmr-pay-group"', 'js/expense_composer.js', 'css/expense_composer.css'):
            self.assertIn(piece, html)
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE', has_seen_tutorial=True)
        home = self.client.get(reverse('home')).content.decode()
        self.assertNotIn('id="tmr-composer"', home)
        self.assertIn('data-day-drawer="add" data-entry="mobile_sheet"', home)

    def test_the_drawer_and_the_page_load_the_same_versions_of_the_form(self):
        import re
        find = re.compile(r'(?:js|css)/expense_composer[^"\s]*\?v=[\d.]+')
        page = self.client.get(reverse('expense-create')).content.decode()
        self.assertEqual(sorted(find.findall(page)), sorted(find.findall(self.client.get(reverse('day-check-drawer')).content.decode())))

    def test_the_reminders_link_opens_the_check_in_on_simple_home(self):
        self.assertRedirects(self.client.get(reverse('day-check') + '?day=2026-12-23&add=1'), reverse('home') + '?checkin=2026-12-23&add=1',
                             fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse('day-check') + '?day=//evil.example'), reverse('home') + '?checkin=2026-12-24', fetch_redirect_response=False)
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        self.spend(TODAY)
        self.assertContains(self.client.get(reverse('home') + '?checkin=2026-12-23&add=1'), 'id="simple-calendar"')


class ReminderWordsTests(DayCheckCase):
    def reminder(self, today=TODAY):
        return day_log.reminder(self.user, today)

    def test_most_nights(self):
        self.fill_until(23)
        with patch('expenses.day_log.spend_tomorrow', return_value='₹2,922'):
            note = self.reminder()
            self.assertEqual((note['head'], note['body']), ('How was today?', 'Nothing logged yet. If you spent nothing, you can spend ₹2,922 tomorrow.'))
            self.user.profile.reminder_amounts = False
            self.assertEqual(self.reminder()['body'], 'Nothing logged yet. A day with nothing spent counts too.')
        self.assertEqual([a['action'] for a in note['actions']], ['nothing', 'add'])
        self.assertEqual(note['url'], '/day-check/?day=2026-12-24')

    def test_nothing_on_a_filled_day(self):
        self.fill_until(23)
        self.nothing(TODAY)
        self.assertIsNone(self.reminder())

    def test_blank_days_in_a_row(self):
        self.fill_until(22)
        note = self.reminder()
        self.assertEqual((note['head'], note['body']), ('Two quick days to fill', 'Wednesday and Thursday are blank. It takes a few seconds.'))
        self.assertNotIn('actions', note)
        note = self.reminder(TODAY + timedelta(days=1))
        self.assertEqual((note['head'], note['body']), ('3 quick days to fill', 'The last 3 days are blank. It takes a few seconds.'))

    def test_last_night_of_the_month(self):
        self.fill_until(30)
        note = self.reminder(date(2026, 12, 31))
        self.assertEqual((note['head'], note['body']), ('One day left to complete December', '30 of 31 days are filled. How was today?'))

    def test_once_a_week_after_seven_nights_without_an_answer(self):
        self.fill_until(10)
        sent = [n for n in range(1, 22) if self.reminder(date(2026, 12, 10) + timedelta(days=n))]
        self.assertEqual(sent, [1, 2, 3, 4, 5, 6, 7, 14, 21])
        self.assertEqual(self.reminder(date(2026, 12, 17))['head'], 'December is still here')

    def test_what_a_schedule_posts_is_not_an_answer_but_filling_in_an_old_day_is(self):
        self.fill_until(10)
        self.spend(date(2026, 12, 20), description='Rent (Recurring)')
        self.assertEqual(day_log.nights_unanswered(self.user, TODAY), 14)
        self.spend(date(2026, 12, 11), typed=date(2026, 12, 23))
        self.assertEqual(day_log.nights_unanswered(self.user, TODAY), 1)

    def test_in_the_persons_language(self):
        self.fill_until(21)
        with translation.override('hi'):
            note = self.reminder()
        self.assertEqual((note['head'], note['body']), ('भरने के लिए 3 दिन', 'पिछले 3 दिन खाली हैं। बस कुछ सेकंड लगेंगे।'))


class ReminderCommandTests(DayCheckCase):
    def run_command(self):
        with patch('expenses.management.commands.send_daily_reminders.send_user_notification') as send:
            call_command('send_daily_reminders', stdout=StringIO())
        return {c.kwargs['user'].username: c.kwargs['payload'] for c in send.call_args_list}

    def subscribe(self, user):
        info = SubscriptionInfo.objects.create(browser='chrome', endpoint=f'https://push.example/{user.pk}', auth='a', p256dh='b')
        PushInformation.objects.create(user=user, subscription=info)

    def test_who_hears_from_it(self):
        people = {name: self.make_user(name) for name in ('blank', 'spent', 'nothing', 'off', 'demo', 'unsubscribed')}
        for name, user in people.items():
            self.spend(date(2026, 12, 23), user=user)
            if name != 'unsubscribed':
                self.subscribe(user)
        self.spend(TODAY, user=people['spent'])
        self.nothing(TODAY, user=people['nothing'])
        UserProfile.objects.filter(user=people['off']).update(daily_reminder=False)
        sent = self.run_command()
        self.assertEqual(set(sent), {'blank'})
        self.assertIn('pwa-icon-512', sent['blank']['icon'])

    def test_one_persons_trouble_does_not_stop_the_rest(self):
        for name in ('first', 'second'):
            self.subscribe(self.make_user(name))
        real = day_log.reminder
        with patch('expenses.day_log.reminder', side_effect=lambda u, d: 1 / 0 if u.username == 'first' else real(u, d) or {'head': 'x'}):
            self.assertEqual(set(self.run_command()), {'second'})


class AnswerFromTheNotificationTests(DayCheckCase):
    def answer(self, token, on=True):
        # no session and no CSRF token, as the service worker of someone signed out
        return Client(enforce_csrf_checks=True).post(reverse('day-check-answer'), json.dumps({'token': token, 'on': on}), content_type='application/json')

    def test_spent_nothing_then_undo(self):
        self.fill_until(23)
        token = day_log.answer_token(self.user, TODAY)
        with patch('expenses.day_log.spend_tomorrow', return_value='₹2,922'):
            note = self.answer(token).json()['notification']
            self.assertEqual((note['head'], note['body']), ('Thursday is filled', '24 of 24 days this month. You can spend ₹2,922 tomorrow.'))
            self.assertEqual([a['action'] for a in note['actions']], ['undo'])
            self.assertTrue(NothingSpentDay.objects.filter(user=self.user, date=TODAY).exists())
            back = self.answer(token, on=False).json()['notification']
        self.assertEqual((back['head'], back['tag']), ('How was today?', note['tag']))
        self.assertFalse(NothingSpentDay.objects.exists())

    def test_amounts_stay_off_when_they_are_turned_off(self):
        UserProfile.objects.filter(user=self.user).update(reminder_amounts=False)
        with patch('expenses.day_log.spend_tomorrow', return_value='₹2,922'):
            self.assertNotIn('₹', self.answer(day_log.answer_token(self.user, TODAY)).json()['notification']['body'])

    def test_a_bad_an_old_or_a_demo_token_is_refused(self):
        token = day_log.answer_token(self.user, TODAY)
        self.assertEqual(self.answer(token + 'x').status_code, 403)
        self.assertEqual(self.answer('').status_code, 403)
        with override_settings(SECRET_KEY='another'):
            self.assertEqual(self.answer(token).status_code, 403)
        with patch('expenses.day_log.ANSWER_MAX_AGE', -1):
            self.assertEqual(self.answer(token).status_code, 403)
        self.assertEqual(self.answer(day_log.answer_token(self.make_user('demo'), TODAY)).status_code, 403)
        self.assertFalse(NothingSpentDay.objects.exists())


class ReminderSettingsTests(DayCheckCase):
    def test_show_amounts_can_be_turned_off_and_on(self):
        self.client.force_login(self.user)
        page = self.client.get(reverse('profile-settings'))
        self.assertContains(page, 'name="reminder_amounts"')
        self.assertContains(page, 'id="reminder-preview"')
        data = {'first_name': '', 'last_name': '', 'auth_email': 'riya@example.com', 'salary_date': '1', 'daily_reminder': 'on'}
        User.objects.filter(pk=self.user.pk).update(email='riya@example.com')
        for extra, wanted in (({}, False), ({'reminder_amounts': 'on'}, True)):
            self.client.post(reverse('profile-settings'), {**data, **extra})
            self.assertEqual(UserProfile.objects.get(user=self.user).reminder_amounts, wanted)


class AuditFixTests(DayCheckCase):
    def test_something_else_on_the_day_counts_as_filling_it(self):
        self.assertEqual(day_log.status(self.user, TODAY)['entries'], 0)
        Income.objects.create(user=self.user, date=TODAY, amount=Decimal('5'), base_amount=Decimal('5'), source='Salary')
        self.spend(TODAY)
        self.assertEqual(day_log.status(self.user, TODAY)['entries'], 2)      # so one new expense did not fill it

    def test_a_day_of_last_month_is_counted_against_last_month(self):
        user = self.make_user('old', joined=date(2026, 11, 1))
        today = date(2026, 12, 2)
        self.nothing(date(2026, 11, 30), user=user)
        info = day_log.status(user, today, date(2026, 11, 30))
        self.assertEqual(info['done_note'], '1 of 30 days in November')
        self.assertFalse(info['done_whole'])
        self.assertIn('1 of 30 days in November.', day_log.answered(user, date(2026, 11, 30), today)['body'])

    def test_answering_does_not_make_the_token_last_longer(self):
        with patch('time.time', return_value=1_000_000):
            first = day_log.answer_token(self.user, TODAY)
            issued = day_log.read_answer_token(first)[2]
        with patch('time.time', return_value=1_000_000 + day_log.ANSWER_MAX_AGE - 60):
            reply = day_log.answered(self.user, TODAY, TODAY, issued)['day_check']['token']
            self.assertEqual(day_log.read_answer_token(reply)[2], issued)
        with patch('time.time', return_value=1_000_000 + day_log.ANSWER_MAX_AGE + 60):
            self.assertIsNone(day_log.read_answer_token(reply))


class CheckInEventTests(DayCheckCase):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.user)

    def post(self, name, body):
        return self.client.post(reverse(name), json.dumps(body), content_type='application/json')

    def test_the_reminder_and_its_answers_are_counted(self):
        with patch('expenses.views.day_check.ph_capture') as sent:
            self.client.get(reverse('day-check'), {'day': TODAY.isoformat()})
            token = day_log.answer_token(self.user, TODAY)
            self.post('day-check-answer', {'token': token, 'on': True})
            self.post('day-check-answer', {'token': token, 'on': False})
            self.post('day-check-mark', {'day': TODAY.isoformat()})
        self.assertEqual([c.args[1:] for c in sent.call_args_list], [
            ('day_reminder_opened', {'add': False}),
            ('day_filled', {'how': 'nothing', 'via': 'notification', 'today': True}),
            ('day_fill_undone', {'via': 'notification'}),
            ('day_filled', {'how': 'nothing', 'via': 'app', 'today': True}),
        ])

    def test_the_drawer_events_keep_only_what_is_allowed(self):
        with patch('expenses.views.composer.ph_capture') as sent:
            self.post('expense-composer-event', {'event': 'day_drawer_opened', 'props': {'view': 'x', 'entry': 'y', 'day': '2026-12-24'}})
            self.post('expense-composer-event', {'event': 'day_filled', 'props': {'today': 1, 'how': 'z', 'amount': '50'}})
        self.assertEqual([c.args[1:] for c in sent.call_args_list], [
            ('day_drawer_opened', {'view': 'ask', 'entry': 'other'}),
            ('day_filled', {'how': 'expense', 'via': 'app', 'today': True}),
        ])

"""Admin: where people stop using the app. The page is worked out from stored dates, in the same few queries however many people there are."""
from datetime import datetime, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from expenses.admin_journey import where_people_stop
from expenses.models import Account, Expense, OnboardingEvent, SavingsGoal

NOW = timezone.make_aware(datetime(2026, 12, 30, 12, 0))


def ago(days):
    return NOW - timedelta(days=days)


class Base(TestCase):
    def setUp(self):
        cache.clear()

    def person(self, name, joined, opened=None, entries=(), **extra):
        user = User.objects.create_user(name, password='x')
        User.objects.filter(pk=user.pk).update(date_joined=ago(joined), last_login=None if opened is None else ago(opened))
        Account.objects.filter(user=user).update(created_at=ago(joined))       # (the app makes the first one on signing up)
        for days in entries:
            expense = Expense.objects.create(user=user, category='Food', amount=Decimal('10'), date=ago(days).date(), **{'description': 'Lunch', **extra})
            Expense.objects.filter(pk=expense.pk).update(created_at=ago(days))
        return user


class NumbersTests(Base):
    def stages(self, found=None):
        return {s['key']: s['n'] for s in (found or where_people_stop(NOW))['all']['stages'] if s['n']}

    def test_nobody_yet(self):
        found = where_people_stop(NOW)
        self.assertEqual((found['all']['total'], self.stages(found), found['years']), (0, {}, [2026]))

    def test_each_person_is_in_one_place(self):
        self.person('a', 60)                                    # never signed in
        self.person('b', 60, opened=59)                         # looked, added nothing
        self.person('c', 60, opened=59.9, entries=[59.9])       # the first day only
        self.person('d', 60, opened=56, entries=[59.9, 56])     # within the week
        self.person('e', 60, opened=40, entries=[59, 40])       # within 30 days
        self.person('f', 90, opened=20, entries=[89, 20])       # longer, then stopped
        self.person('g', 90, opened=1, entries=[89, 1])         # still here
        self.person('h', 3, opened=2)                           # too new to say
        User.objects.create_user('demo')
        found = where_people_stop(NOW)
        self.assertEqual(self.stages(found), dict.fromkeys(
            ('never_opened', 'never_added', 'first_day', 'first_week', 'first_month', 'later', 'active', 'too_new'), 1))
        self.assertEqual(found['all']['total'], 8)

    def test_what_a_schedule_posts_is_not_a_person_adding(self):
        self.person('a', 60, opened=59, entries=[1], description='Netflix (Recurring)')
        self.assertEqual(self.stages(), {'never_added': 1})

    def test_the_questions_leave_out_those_who_joined_too_recently(self):
        self.person('old', 40, opened=5, entries=[39, 5])
        self.person('looks', 40, opened=20)
        self.person('gone', 40, opened=39)
        self.person('new', 3, opened=1, entries=[1])
        row = where_people_stop(NOW)['all']['everyone']
        self.assertEqual([(row[k]['n'], row[k]['of']) for k in ('added', 'back', 'month')], [(2, 4), (2, 3), (1, 3)])

    def test_a_year_is_january_to_december_by_the_day_people_signed_up(self):
        def joined(name, *when):
            User.objects.filter(pk=self.person(name, 1).pk).update(date_joined=timezone.make_aware(datetime(*when)))
        joined('first', 2026, 1, 1, 0, 5)       # (still 31 December in London)
        joined('last', 2025, 12, 31, 23, 55)
        joined('may', 2026, 5, 10, 9)
        found = where_people_stop(NOW)
        self.assertEqual(found['years'], [2026, 2025])
        months = {y: [m['joined'] for m in found['by_year'][y]['months']] for y in (2025, 2026)}
        self.assertEqual(months, {2025: [0] * 11 + [1], 2026: [1, 0, 0, 0, 1] + [0] * 7})
        self.assertEqual([found['by_year'][y]['total'] for y in (2025, 2026)], [1, 2])

    def test_the_last_thing_someone_did(self):
        setup = self.person('setup', 60, opened=59)
        event = OnboardingEvent.objects.create(user=setup, event='onboarding_step_viewed_2')
        OnboardingEvent.objects.filter(pk=event.pk).update(created_at=ago(59))
        self.person('nothing', 60, opened=59)
        goal = SavingsGoal.objects.create(user=self.person('goal', 60, opened=50, entries=[59]), name='Trip', target_amount=100)
        SavingsGoal.objects.filter(pk=goal.pk).update(created_at=ago(50))
        self.person('typed', 60, opened=59, entries=[59])
        found = where_people_stop(NOW)['all']
        self.assertEqual(dict(found['before_adding']), {'Looked at step 2 of the first setup': 1, 'Nothing after signing up': 1})
        self.assertEqual(dict(found['after_adding']), {'Added a goal': 1, 'Added an expense': 1})

    def test_the_same_queries_for_two_people_and_for_twenty(self):
        def queries():
            with CaptureQueriesContext(connection, ) as seen:
                where_people_stop(NOW)
            return len(seen)
        for n in range(2):
            self.person(f'a{n}', 60, opened=1, entries=[50])
        few = queries()
        for n in range(18):
            self.person(f'b{n}', 60, opened=1, entries=[50, 2])
        self.assertEqual(queries(), few)
        self.assertLessEqual(few, 12)


class PageTests(Base):
    url = property(lambda self: reverse('admin:auth_user_journey'))

    def test_only_staff_can_open_it(self):
        self.client.force_login(self.person('someone', 5))
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_the_page_and_its_years(self):
        self.client.force_login(User.objects.create_superuser('boss', password='x'))
        page = self.client.get(self.url)
        year = timezone.localdate().year
        self.assertContains(page, f'1 January to 31 December {year}')
        for month in ('January', 'December'):
            self.assertContains(page, f'<th scope="row">{month}</th>', html=True)
        self.assertNotContains(self.client.get(self.url + '?year=all'), 'December')
        self.assertEqual(self.client.get(self.url + '?year=nonsense').context['year'], year)
        self.assertContains(self.client.get(reverse('admin:auth_user_changelist')), self.url)

    def test_it_is_kept_for_an_hour_unless_asked_again(self):
        self.client.force_login(User.objects.create_superuser('boss', password='x'))
        self.client.get(self.url)
        User.objects.create_user('late')
        self.assertEqual(self.client.get(self.url).context['stats']['total'], 1)
        self.assertEqual(self.client.get(self.url + '?refresh=1').context['stats']['total'], 2)

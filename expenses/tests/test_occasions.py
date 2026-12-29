"""Greetings, seasonal reminders and the monthly looks (expenses/occasions.py)."""

import json
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core import mail
from django.urls import reverse

from expenses import occasions
from expenses.models import Expense, Notification, UserProfile

from .test_alerts import AlertBase


class OccasionTests(AlertBase):
    day = date(2027, 1, 1)

    def setUp(self):
        super().setUp()
        User.objects.filter(pk=self.user.pk).update(first_name='Asha')

    def said(self, day):
        Notification.objects.filter(user=self.user).delete()
        self.at(day)
        self.client.force_login(self.user)      # (a jump of months ends the session)
        return self.run_alerts()

    def spend(self, day):
        Expense.objects.create(user=self.user, account=self.bank, amount=D('100'), category='Food', date=day, currency='₹', description='x')

    def test_the_new_year_is_for_everyone_once(self):
        UserProfile.objects.filter(user=self.user).update(currency='$')
        note = self.said(date(2027, 1, 1))[0]
        self.assertEqual((note.kind, note.title), ('newyear', 'Happy New Year, Asha'))
        self.assertTrue(note.message.startswith('A clean page for 2027. Add every expense as it happens'))
        for day in (2, 3):
            self.at(date(2027, 1, day))
            self.assertEqual(len([n for n in self.run_alerts() if n.kind == 'newyear']), 1)
        self.assertEqual(self.said(date(2027, 1, 4)), [])
        self.assertEqual(self.said(date(2026, 12, 31)), [])

    def test_someone_without_a_name_is_greeted_too(self):
        User.objects.filter(pk=self.user.pk).update(first_name='')
        self.assertEqual(self.said(date(2027, 1, 1))[0].title, 'Happy New Year')

    def test_festivals_come_a_few_days_ahead(self):
        for day, title in ((date(2027, 3, 19), 'Holi is on Monday'), (date(2027, 3, 7), 'Eid is almost here'),
                           (date(2027, 8, 14), 'Raksha Bandhan is on Tuesday'), (date(2027, 10, 26), 'Diwali is on Friday'),
                           (date(2027, 12, 22), 'Christmas is on Saturday')):
            with self.subTest(title):
                self.assertEqual([n.title for n in self.said(day)], [title])
                self.at(day + timedelta(days=1))
                self.assertEqual(len(self.run_alerts()), 1)
                self.assertNotIn('festival', [n.kind for n in self.said(day - timedelta(days=1))])
                self.assertNotIn('festival', [n.kind for n in self.said(day + timedelta(days=3))])      # on the day itself there is nothing left to plan

    def test_festivals_and_tax_dates_are_for_people_who_use_rupees(self):
        UserProfile.objects.filter(user=self.user).update(currency='$')
        for day in (date(2027, 10, 26), date(2027, 4, 1), date(2027, 7, 15)):
            self.assertEqual(self.said(day), [])

    def test_a_monthly_look_waits_for_a_festival(self):
        self.assertEqual([n.kind for n in self.said(date(2027, 3, 20))], ['festival'])
        self.assertEqual([n.kind for n in self.said(date(2027, 3, 22))], ['networthlook'])

    def test_the_financial_year(self):
        for day, title in ((date(2027, 3, 15), 'The financial year ends on 31 March'), (date(2027, 4, 1), 'The new financial year is here'),
                           (date(2027, 7, 15), 'Tax returns are usually due by 31 July')):
            self.assertEqual([n.title for n in self.said(day)], [title])

    def test_the_month_before_is_ready_to_look_at(self):
        self.assertEqual(self.said(date(2027, 2, 3)), [])                     # nothing was entered in January
        self.spend(date(2027, 1, 20))
        note = self.said(date(2027, 2, 3))[0]
        self.assertEqual((note.kind, note.title), ('spendlook', 'Your January is ready to look at'))
        self.assertEqual(note.link, '/analytics/?time_period=custom&start_date=2027-01-01&end_date=2027-01-31')

    def test_the_calendar_says_how_many_are_left(self):
        self.assertEqual(self.said(date(2027, 2, 11)), [])
        for name, day in (('Rent', 20), ('Netflix', 25)):
            self.scheduled(name, '10', date(2027, 2, day))
        self.assertEqual([(n.kind, n.title) for n in self.said(date(2027, 2, 11))],
                         [('calendarlook', '2 scheduled entries are still to come this month')])

    def test_net_worth_has_two_wordings(self):
        self.assertEqual([n.title for n in self.said(date(2027, 1, 20))], ['How is your net worth doing?'])
        self.assertEqual([n.title for n in self.said(date(2027, 2, 20))], ['Are your balances up to date?'])

    def test_every_button_opens_a_page_on_every_plan(self):
        self.spend(date(2027, 1, 20))
        self.scheduled('Rent', '10', date(2027, 2, 25))
        days = [(2027, 1, 1), (2027, 2, 3), (2027, 2, 11), (2027, 2, 20), (2027, 3, 15), (2027, 3, 19), (2027, 4, 1), (2027, 7, 15), (2027, 10, 26)]
        for tier in ('FREE', 'PRO'):
            UserProfile.objects.filter(user=self.user).update(tier=tier, is_lifetime=tier == 'PRO')
            seen = set()
            for day in days:
                for note in self.said(date(*day)):
                    if note.kind not in ('newyear', 'festival', 'season', 'spendlook', 'calendarlook', 'networthlook'):
                        continue
                    seen.add(note.kind)
                    with self.subTest(tier=tier, title=note.title):
                        sheet = self.client.get(reverse('notification-sheet')).content.decode()
                        self.assertIn('class="tmr-alert__do"', sheet)
                        go = self.client.get(reverse('notification-redirect', args=[note.uuid]))
                        self.assertEqual(go.url, note.link)
                        self.assertEqual(self.client.get(note.link).status_code, 200)
            self.assertEqual(len(seen), 6)

    def test_one_switch_turns_it_all_off(self):
        self.prefer(tips=False)
        for day in (date(2027, 1, 1), date(2027, 10, 26), date(2027, 1, 20)):
            self.assertEqual(self.said(day), [])

    def test_they_are_not_emailed(self):
        mail.outbox.clear()
        self.said(date(2027, 1, 1))
        self.assertEqual([m.subject for m in mail.outbox], [])

    def test_the_greeting_reaches_the_phone_unless_something_needs_the_person(self):
        self.subscribe()
        self.scheduled('Netflix', '649', date(2027, 1, 2))
        self.said(date(2027, 1, 1))
        self.assertEqual([p['head'] for p in self.pushes], ['Happy New Year, Asha'])
        self.account('Regalia', 'CREDIT_CARD', '-100', credit_card_due_day=2)
        self.said(date(2027, 1, 1))
        self.assertEqual([p['head'] for p in self.pushes], ['A card bill is due tomorrow'])
        self.assertNotIn('₹', json.dumps(self.pushes, ensure_ascii=False))

    def test_the_table_warns_before_it_runs_out(self):
        self.assertFalse(occasions.festivals_missing(date(2026, 12, 29)))
        last = max(occasions.FESTIVALS)
        self.assertFalse(occasions.festivals_missing(date(last, 9, 1)))
        self.assertTrue(occasions.festivals_missing(date(last, 11, 1)))
        self.assertEqual({len(row) for row in occasions.FESTIVALS.values()}, {4})
        self.assertTrue(all(day.year == year for year, row in occasions.FESTIVALS.items() for day in row.values()))

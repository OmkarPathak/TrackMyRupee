"""The line after "Good morning, Name": which one is said, when, and that it is true."""
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation

from expenses import greetings
from expenses.budget_writes import set_limit
from expenses.greetings import Facts
from expenses.models import Account, Category, Expense, Income

TUESDAY = date(2026, 1, 13)
PARTS = ('morning', 'afternoon', 'evening', 'night')


def said(facts, today=TUESDAY, part='morning'):
    return {greetings.choose(str(i), part, today, lambda: facts) for i in range(400)}


class ChoosingTests(SimpleTestCase):
    def test_everyone_hears_all_the_tones(self):
        lines = said(Facts(limit=D(1000), spent=D(200), salary=True))
        self.assertTrue(set(greetings.warm('morning')) <= lines)
        self.assertTrue(set(greetings.quirky('morning')) <= lines)
        self.assertIn("Salary's in. Act natural.", lines)

    def test_only_warm_words_over_budget_or_when_it_is_not_known(self):
        for facts in (Facts(limit=D(1000), spent=D(1001), salary=True), None):
            for part in PARTS:
                self.assertEqual(said(facts, part=part), set(greetings.warm(part)))

    def test_the_days(self):
        for day, line in ((date(2026, 2, 1), 'New month, clean page.'), (date(2026, 1, 31), 'Last day of the month. You made it.'),
                          (date(2026, 1, 30), 'Almost month end. Hang in there.'), (date(2026, 1, 28), 'Almost month end. Hang in there.'),
                          (date(2026, 1, 12), 'New week, clean slate.')):
            self.assertEqual(greetings.about_the_day(day), [line])
        self.assertEqual(greetings.about_the_day(TUESDAY), [])

    def test_every_line_is_short_translated_and_without_a_number(self):
        def every():
            days = [d for i in range(31) for d in greetings.about_the_day(date(2026, 1, 1) + timedelta(days=i))]
            return [x for p in PARTS for x in greetings.openings(p) + greetings.warm(p) + greetings.quirky(p)] + days + greetings.about_the_money(Facts(salary=True))
        english = every()
        self.assertLessEqual(max(map(len, english)), 42)
        self.assertEqual([x for x in english if any(c.isdigit() or c == '₹' or ord(c) > 0x2000 for c in x)], [])
        for language in ('hi', 'mr'):
            with translation.override(language):
                self.assertFalse(set(every()) & set(english), language)


@override_settings(PAGE_CACHE_IN_TESTS=True)
class TrueTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.now = timezone.make_aware(datetime(2026, 1, 13, 9))
        patcher = mock.patch('django.utils.timezone.now', return_value=self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = User.objects.create_user('greeted', password='pw', first_name='Asha')
        profile = self.user.profile
        profile.has_seen_tutorial = profile.consent_granted = True
        profile.save()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D(90000))

    def spend(self, category, amount, day):
        return Expense.objects.create(user=self.user, account=self.bank, category=category, amount=D(amount), description='x', date=day, currency='₹')

    def test_the_facts_are_what_the_budget_page_says(self):
        food = Category.objects.get_or_create(user=self.user, name='Food')[0]
        set_limit(self.user, food, date(2026, 1, 1), D(5000), 'every_month')
        self.spend('Food', 1200, date(2026, 1, 9))
        self.spend('Gifts', 700, date(2026, 1, 8))                                   # (has no limit)
        self.spend('Food', 900, date(2025, 12, 30))
        facts = greetings.read_facts(self.user, TUESDAY)
        self.assertEqual(facts, Facts(limit=D(5000), spent=D(1200), salary=False))
        Income.objects.create(user=self.user, account=self.bank, amount=D(100), source='Pay', source_type='Salary', date=date(2026, 1, 12))
        self.assertTrue(greetings.read_facts(self.user, TUESDAY).salary)

    def test_it_stays_put_and_the_jokes_stop_once_the_budget_is_gone(self):
        food = Category.objects.get_or_create(user=self.user, name='Food')[0]
        set_limit(self.user, food, date(2026, 1, 1), D(5000), 'every_month')
        with mock.patch('expenses.greetings.hashlib.md5') as md5:
            md5.return_value.hexdigest.return_value = '4'                            # the turn of the jokes
            first = greetings.line(self.user, self.now)
            self.assertIn(first, greetings.quirky('morning'))
            with self.assertNumQueries(0):
                self.assertEqual(greetings.line(self.user, self.now), first)
            with self.captureOnCommitCallbacks(execute=True):
                self.spend('Food', 5001, TUESDAY)
            self.assertIn(greetings.line(self.user, self.now), greetings.warm('morning'))

    def test_it_is_on_the_page(self):
        self.client.force_login(self.user)
        page = self.client.get(reverse('all-transactions'))
        self.assertContains(page, 'data-greeting-line')
        self.assertContains(page, 'Asha')

    def test_the_opening_goes_with_the_time_and_has_the_name_in_it(self):
        self.client.force_login(self.user)
        for hour, part in ((5, 'morning'), (12, 'afternoon'), (17, 'evening'), (22, 'evening'), (23, 'night'), (4, 'night')):
            with mock.patch('django.utils.timezone.now', return_value=timezone.make_aware(datetime(2026, 1, 13, hour, 30))):
                context = self.client.get(reverse('all-transactions')).context
                again = self.client.get(reverse('all-transactions')).context
            self.assertIn(context['greeting_before'] + '%(name)s' + context['greeting_after'], greetings.openings(part), hour)
            self.assertEqual(context['greeting_before'], again['greeting_before'])

    def test_every_opening_gets_its_turn(self):
        for hour in (9, 14, 19, 2):
            found = {''.join(greetings.opening(mock.Mock(pk=i, first_name='%(name)s'), datetime(2026, 1, 13, hour))) for i in range(200)}
            self.assertEqual(found, set(greetings.openings(greetings.part_of_day(hour))))

    def test_without_a_first_name_the_username_is_not_shown(self):
        for language in ('en', 'hi', 'mr'):
            with translation.override(language):
                for hour in (9, 14, 19, 2):
                    for i in range(40):
                        words = greetings.opening(mock.Mock(pk=i, first_name=' ', username='asha123'), datetime(2026, 1, 13, hour))
                        self.assertEqual(words[1:], ('', ''))
                        self.assertNotRegex(words[0], r'asha|,|%|\s$')
        User.objects.filter(pk=self.user.pk).update(first_name='')
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('all-transactions')).context['greeting_user_name'], '')

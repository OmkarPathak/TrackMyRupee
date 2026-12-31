"""Every page opens, with its figures, for the people whose accounts are least like a new one: another language, another currency,
an old account whose records were made before today's rules."""
import re
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import get_resolver, reverse
from django.utils import timezone, translation

from expenses.models import (Account, CapitalEvent, Category, Expense, Holding, Income, Loan, RecurringTransaction, SavingsGoal, Transfer,
                             UserProfile)

# What a page shows when a figure or a text went wrong
BROKEN = re.compile(r'\bNaN\b|\bNone\b(?! yet)|\bundefined\b|%\((\w+)\)s|\{\{|\{%|Decimal\(|<__|datetime\.|&amp;(amp|lt|gt|quot|#)')
OUT = ('logout', 'export', 'download', 'admin', 'api', 'webhook', 'oauth', 'mcp', 'delete', 'sitemap', 'robots', '.js', '.json', '.xml', '.txt',
       'demo', 'confirm-email', 'social', 'google', 'health', 'blog', 'media', 'static', 'i18n', 'feed')


def addresses():
    """Every address that needs nothing in it."""
    found = []

    def walk(patterns, prefix=''):
        for item in patterns:
            route = prefix + str(item.pattern)
            if hasattr(item, 'url_patterns'):
                if getattr(item, 'app_name', '') not in ('admin',):
                    walk(item.url_patterns, route)
            elif not re.search(r'[<(\\]', route):
                found.append('/' + route.replace('^', '').replace('$', '').lstrip('/'))
    walk(get_resolver().url_patterns)
    return sorted({url for url in found if not any(part in url for part in OUT)})


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('setup_demo_user', verbosity=0)
        cls.user = User.objects.get(username='demo')
        User.objects.filter(pk=cls.user.pk).update(username='someone')
        cls.user.refresh_from_db()
        UserProfile.objects.filter(user=cls.user).update(tier='PRO', is_lifetime=True, has_seen_tutorial=True)

    def setUp(self):
        cache.clear()
        self.client.force_login(self.user)
        self.addCleanup(translation.activate, 'en')

    def visit(self, urls):
        opened = 0
        for url in urls:
            with self.subTest(url):
                page = self.client.get(url)
                self.assertLess(page.status_code, 500)
                if page.status_code != 200 or 'html' not in page['Content-Type']:
                    continue
                opened += 1
                body = re.sub(r'(?s)<(script|style|code|pre|template)\b.*?</\1>|<!--.*?-->', '', page.content.decode())
                words = re.sub(r'(?s)<[^>]+>', ' ', body)
                wrong = BROKEN.search(words)
                self.assertFalse(wrong, wrong and words[max(0, wrong.start() - 80):wrong.end() + 60])
        return opened

    def every_page(self):
        u = {'user': self.user}
        one = [reverse(name, args=[row.pk if name == 'holding-detail' else row.uuid]) for name, rows in (
            ('account-detail', Account.objects.filter(**u)), ('account-edit', Account.objects.filter(**u)),
            ('account-reconcile', Account.objects.filter(**u)[:3]),
            ('expense-edit', Expense.objects.filter(**u)[:2]), ('income-edit', Income.objects.filter(**u)[:2]),
            ('transfer-edit', Transfer.objects.filter(**u)[:2]), ('recurring-edit', RecurringTransaction.objects.filter(**u)[:3]),
            ('loan-detail', Loan.objects.filter(**u)), ('goal-detail', SavingsGoal.objects.filter(**u)),
            ('capital-event-edit', CapitalEvent.objects.filter(**u)[:2]), ('holding-detail', Holding.objects.filter(account__user=self.user)[:3]),
        ) for row in rows]
        opened = self.visit(addresses() + one)
        self.assertGreater(opened, 60)


class LanguageTests(Base):
    def speak(self, language):
        UserProfile.objects.filter(user=self.user).update(language=language)
        self.client.cookies['django_language'] = language
        self.every_page()

    def test_in_hindi(self):
        self.speak('hi')

    def test_in_marathi(self):
        self.speak('mr')


class CurrencyTests(Base):
    def test_everything_in_another_currency(self):
        UserProfile.objects.filter(user=self.user).update(currency='CHF')
        for model in (Account, Expense, Income, RecurringTransaction, Loan, SavingsGoal, CapitalEvent):
            model.objects.filter(user=self.user).update(currency='CHF')
        self.every_page()

    def test_accounts_in_several_currencies(self):
        for n, (account, sign) in enumerate(zip(Account.objects.filter(user=self.user), ('$', '€', '¥', 'A$', '₩', '元', '£') * 3)):
            Account.objects.filter(pk=account.pk).update(currency=sign)
        self.every_page()


class OldAccountTests(Base):
    """Rows as earlier versions of the app left them (written past today's checks, as they are in the real database)."""

    def test_records_from_before_todays_rules(self):
        u, today = self.user, timezone.localdate()
        kinds = [kind for kind, _name in Account._meta.get_field('account_type').flatchoices]
        kinds = list(dict.fromkeys(kinds))
        for kind in kinds:                                           # every type, with nothing filled in
            account = Account(user=u, name=f'From before {kind}', account_type=kind, balance=D('-12.5') if kind == 'CREDIT_CARD' else D(0), currency='₹')
            Account.objects.bulk_create([account])
        old = today - timedelta(days=2500)
        Expense.objects.bulk_create([
            Expense(user=u, amount=D('99.99'), currency='₹', base_amount=D('99.99'), date=day, category=category, description=words, account=None)
            for day, category, words in ((old, 'Gone category', ''), (today, '', 'x' * 200), (today, 'Food & <b>drink</b>', '"quoted" & more'), (today - timedelta(days=1), '🍕', '🍕🍕'))])
        Income.objects.bulk_create([Income(user=u, amount=D('5'), currency='₹', base_amount=D('5'), date=old, source='Old job', account=None)])
        RecurringTransaction.objects.bulk_create([
            RecurringTransaction(user=u, transaction_type='EXPENSE', amount=D('10'), currency='₹', base_amount=D('10'), category='Gone', description='Old bill',
                                 frequency='MONTHLY', start_date=old, account=None, is_active=active) for active in (True, False)])
        Loan.objects.bulk_create([Loan(user=u, name='Old loan', loan_type='OTHER', initial_principal=D('1000'), currency='₹', duration_months=12, start_date=old)])
        SavingsGoal.objects.bulk_create([SavingsGoal(user=u, name='Old goal', target_amount=D('0'), currency='₹')])
        Category.objects.bulk_create([Category(user=u, name='   ', limit=None), Category(user=u, name='L' * 90, limit=D('0'))])
        self.every_page()

    def test_a_profile_with_nothing_filled_in(self):
        for model in (Expense, Income, Transfer, RecurringTransaction, CapitalEvent, Loan, SavingsGoal, Account, Category):
            model.objects.filter(user=self.user).delete()
        self.assertGreater(self.visit(addresses()), 45)

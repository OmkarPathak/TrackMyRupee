"""The Credit cards card on the Simple dashboard, and the payment due day it can show."""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from expenses import dashboard_simple
from expenses.dashboard_simple import _next_day, credit_cards
from expenses.forms import AccountForm
from expenses.models import Account, UserProfile
from expenses.tests.test_simple_dashboard import Base

TODAY = date(2026, 12, 10)


class NextDayTests(Base):
    def test_this_month_when_the_day_has_not_passed_else_next(self):
        self.assertEqual(_next_day(15, TODAY), date(2026, 12, 15))
        self.assertEqual(_next_day(10, TODAY), TODAY)
        self.assertEqual(_next_day(5, TODAY), date(2027, 1, 5))

    def test_short_months_use_their_last_day_and_nothing_set_is_none(self):
        self.assertEqual(_next_day(31, date(2027, 2, 10)), date(2027, 2, 28))
        self.assertIsNone(_next_day(None, TODAY))


class CardMaker(Base):
    def card(self, name, owed, limit=None, billing=None, due=None, **kw):
        return Account.objects.create(user=self.user, name=name, account_type='CREDIT_CARD', balance=-D(owed), currency='₹',
                                      credit_limit=limit, credit_card_billing_day=billing, credit_card_due_day=due, **kw)

    def names(self, **kw):
        return [r['card'].name for r in credit_cards(self.user, TODAY, **kw)]


class CreditCardsTests(CardMaker):
    def test_owed_the_share_of_the_limit_and_the_dates(self):
        self.card('Visa', 25000, limit=100000, billing=20, due=5)
        row = credit_cards(self.user, TODAY)[0]
        self.assertEqual((row['owed'], row['pct'], row['statement'], row['due'], row['next']),
                         (D('25000'), 25, date(2026, 12, 20), date(2027, 1, 5), date(2026, 12, 20)))

    def test_no_limit_means_no_percentage(self):
        self.card('Visa', 100)
        self.assertIsNone(credit_cards(self.user, TODAY)[0]['pct'])

    def test_cards_owing_nothing_are_left_out_unless_asked_for(self):
        self.card('Paid', 0)
        self.card('Owes', 10)
        self.assertEqual(self.names(), ['Owes'])
        self.assertEqual(sorted(self.names(owing=False)), ['Owes', 'Paid'])

    def test_a_card_in_credit_owes_nothing(self):
        self.card('Refunded', -50)
        self.assertEqual(self.names(), [])

    def test_the_orders(self):
        self.card('B', 500, billing=25)
        self.card('A', 900, billing=None)
        self.card('C', 100, billing=12)
        self.assertEqual(self.names(sort='owed'), ['A', 'B', 'C'])
        self.assertEqual(self.names(sort='name'), ['A', 'B', 'C'])
        self.assertEqual(self.names(sort='soonest'), ['C', 'B', 'A'])         # no date goes last

    def test_the_limit_and_other_peoples_and_closed_cards(self):
        for n in range(5):
            self.card(f'K{n}', 10 + n)
        self.card('Closed', 99, is_active=False)
        self.assertEqual(len(credit_cards(self.user, TODAY, 3)), 3)
        self.assertNotIn('Closed', self.names(limit=10))


class CardOnThePageTests(CardMaker):
    def set_layout(self, on=True, **opts):
        UserProfile.objects.filter(user=self.user).update(simple_layout={'blocks': [{'id': 'cards', 'on': on, 'opts': opts}]})

    def test_it_is_not_there_until_switched_on(self):
        self.card('Visa', 500)
        self.assertNotIn('id="simple-cards"', self.page().content.decode())

    def test_a_card_shows_its_name_amount_and_due_date(self):
        self.card('Visa', 25000, limit=100000, due=5)
        self.set_layout()
        html = self.page().content.decode()
        self.assertIn('id="simple-cards"', html)
        for needle in ('Visa', '25,000', '25%', 'pay by'):
            self.assertIn(needle, html, needle)

    def test_the_percentage_can_be_hidden(self):
        self.card('Visa', 25000, limit=100000)
        self.set_layout(limit_pct=False)
        self.assertNotIn('25%', self.page().content.decode())

    def test_it_is_not_worked_out_while_off(self):
        from unittest.mock import patch
        self.set_layout(on=False)
        with patch.object(dashboard_simple, 'credit_cards') as fn:
            self.page()
        fn.assert_not_called()

    def test_hiding_empty_cards_takes_it_away_when_nothing_is_owed(self):
        self.set_layout()
        UserProfile.objects.filter(user=self.user).update(
            simple_layout={'blocks': [{'id': 'cards', 'on': True}], 'hide_empty': True})
        self.assertNotIn('id="simple-cards"', self.page().content.decode())


class DueDayFieldTests(Base):
    def data(self, **more):
        return dict(name='Visa', account_type='CREDIT_CARD', balance='0', currency='₹', credit_limit='1000', **more)

    def test_the_due_day_is_saved_and_is_optional(self):
        form = AccountForm(self.data(credit_card_billing_day='8', credit_card_due_day='25'), user=self.user)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['credit_card_due_day'], 25)
        self.assertTrue(AccountForm(self.data(), user=self.user).is_valid())

    def test_it_must_be_a_day_of_the_month(self):
        form = AccountForm(self.data(credit_card_due_day='32'), user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn('credit_card_due_day', form.errors)

    def test_the_form_page_asks_for_it(self):
        html = self.client.get(reverse('account-create')).content.decode()
        self.assertIn('id_credit_card_due_day', html)

    def test_a_type_that_is_not_a_card_does_not_keep_it(self):
        form = AccountForm(dict(name='Savings 2', account_type='SAVINGS_ACCOUNT', balance='0', currency='₹', credit_card_due_day='9'), user=self.user)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data.get('credit_card_due_day'))

"""The Accounts page on a phone: everyday accounts in full, a row for every other kind, and a kind's own page."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, Loan, SavingsGoal, UserProfile


class AccountsPhoneTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('phone', password='x')
        UserProfile.objects.filter(user=self.user).update(has_seen_tutorial=True, tier='PRO', subscription_end_date=timezone.now() + timedelta(days=99))
        self.client.force_login(self.user)
        self.make('Everyday Bank', 'SAVINGS_ACCOUNT', 5000)

    def make(self, name, kind, balance, **extra):
        return Account.objects.create(user=self.user, name=name, account_type=kind, balance=Decimal(balance), currency='₹', **extra)

    def loan(self, name, amount):
        return Loan.objects.create(user=self.user, name=name, loan_type='PERSONAL', initial_principal=Decimal(amount), duration_months=12,
                                   start_date=timezone.localdate(), currency='₹')

    def phone(self, qs=''):
        self.response = self.client.get(reverse('account-list') + qs)
        self.assertEqual(self.response.status_code, 200)
        return self.response.context['phone']

    def row(self, label):
        return next(o for o in self.phone()['others'] if str(o['label']) == label)

    def test_everyday_accounts_are_listed_and_other_kinds_are_one_row_each(self):
        self.make('My FD', 'FD', 2000)
        self.make('My PPF', 'PPF', 3000)
        phone = self.phone()
        self.assertEqual([a.name for g in phone['everyday'] for a in g['rows']], ['Everyday Bank'])
        self.assertEqual([(str(o['label']), o['note'], o['total']) for o in phone['others']], [('Fixed-Income', '2 accounts', Decimal('5000'))])

    def test_a_pinned_account_comes_first_and_another_kind_keeps_its_place_at_the_top(self):
        self.make('Small', 'SAVINGS_ACCOUNT', 10, is_pinned=True)
        self.make('Pinned FD', 'FD', 10, is_pinned=True)
        phone = self.phone()
        self.assertEqual([a.name for a in phone['everyday'][0]['rows']], ['Small', 'Everyday Bank'])
        self.assertEqual([a.name for a in phone['pinned']], ['Pinned FD'])

    def test_cards_say_owed_or_in_credit(self):
        card = self.make('Card', 'CREDIT_CARD', -700, credit_limit=Decimal('10000'))
        self.assertEqual(self.phone()['everyday'][1]['state'], 'owed')
        self.assertContains(self.response, '₹700 owed')
        self.assertContains(self.response, '<b>₹700</b> used of ₹10,000')
        card.delete()
        self.make('Paid ahead', 'CREDIT_CARD', 300, credit_limit=Decimal('10000'))
        self.assertEqual(self.phone()['everyday'][1]['state'], 'credit')
        self.assertContains(self.response, '<b>₹300</b> in credit')

    def phone_row(self, name, qs=''):
        self.phone(qs)
        html = self.response.content.decode().split('id="accounts-phone"')[1]
        return next(r for r in html.split('<div class="tx-row">') if f'aria-label="{name}' in r)

    def test_a_card_shows_how_much_of_its_limit_is_used_in_a_ring(self):
        for owed, said, tone in ((0, '0%', '--none'), (600, '6%', ''), (4000, '40%', ''), (4100, '41%', '--mid'), (7500, '75%', '--mid'),
                                 (8800, '88%', '--high'), (12000, '120%', '--high')):
            with self.subTest(owed):
                card = self.make('Card', 'CREDIT_CARD', -owed, credit_limit=Decimal('10000'), credit_card_billing_day=9)
                row = self.phone_row('Card')
                self.assertIn(f'aria-valuetext="{said} of the limit used"', row)
                self.assertIn(f'class="tx-row__ring{" tx-row__ring" + tone if tone else ""}"', row)
                self.assertEqual('tx-row__ring-used' in row, owed > 0)
                self.assertIn('Bill on ', row)
                self.assertNotIn('bi-credit-card', row)
                card.delete()

    def test_a_card_with_no_limit_or_in_credit_keeps_its_icon_and_says_only_its_bill_day(self):
        self.make('No limit', 'CREDIT_CARD', -700, credit_card_billing_day=9)
        self.make('Paid ahead', 'CREDIT_CARD', 300, credit_limit=Decimal('10000'), credit_card_billing_day=9)
        self.make('No bill day', 'CREDIT_CARD', -700)
        self.make('Overdraft', 'OVERDRAFT', -700, credit_card_billing_day=9)
        for name in ('No limit', 'Paid ahead'):
            row = self.phone_row(name)
            self.assertIn('bi-credit-card', row)
            self.assertNotIn('tx-row__ring', row)
            self.assertIn('Bill on ', row)
            self.assertNotIn('Credit Card', row)
            self.assertIn('Credit Card', self.phone_row(name, f'?search={name.split()[0]}'))        # (among other kinds it says what it is)
        self.assertIn('Credit Card', self.phone_row('No bill day'))                                 # (never an empty line)
        self.assertIn('Overdraft', self.phone_row('Overdraft').split('tx-row__meta--wrap')[1])

    def test_a_locked_card_keeps_its_lock_and_still_says_how_much_is_used(self):
        self.make('Second', 'SAVINGS_ACCOUNT', 10)
        self.make('Card', 'CREDIT_CARD', -600, credit_limit=Decimal('10000'), credit_card_billing_day=9)
        UserProfile.objects.filter(user=self.user).update(tier='FREE', subscription_end_date=None)
        row = self.phone_row('Card')
        self.assertIn('bi-lock', row)
        self.assertNotIn('tx-row__ring', row)
        self.assertIn('6% used', row)
        self.assertIn('bill on ', row)

    def test_a_ring_is_drawn_with_a_dot_for_its_decimals_in_every_language(self):
        self.make('Card', 'CREDIT_CARD', -625, credit_limit=Decimal('10000'), credit_card_billing_day=9)
        for language in ('hi', 'mr'):
            UserProfile.objects.filter(user=self.user).update(language=language)
            self.client.cookies['django_language'] = language
            row = self.phone_row('Card')
            self.assertRegex(row, r'stroke-dasharray="6\.[23]0* 200"')
            self.assertNotIn('Bill on', row)

    def test_loans_count_the_ones_no_account_stands_for(self):
        linked = self.loan('Car', 90000)
        self.make('Car account', 'VEHICLE_LOAN', 0, linked_loan=linked)
        self.loan('Trip', 60000)
        row = self.row('Loans')
        self.assertEqual((row['note'], row['total'], row['state'], row['url']), ('2 loans', Decimal('-150000.00'), 'owed', reverse('loan-list')))

    def test_a_loan_account_without_a_loan_can_still_be_reached(self):
        self.make('Old loan', 'PERSONAL_LOAN', -400)
        row = self.row('Loans')
        self.assertIn('kind=LONG_TERM_LOANS', row['url'])
        self.assertEqual([a.name for a in self.phone('?kind=LONG_TERM_LOANS')['rows']], ['Old loan'])

    def test_goals_open_the_goals_page(self):
        SavingsGoal.objects.create(user=self.user, name='Trip', target_amount=900, current_amount=250, currency='₹')
        row = self.row('Saved in goals')
        self.assertEqual((row['note'], row['total'], row['url']), ('1 goal', Decimal('250'), reverse('goal-list')))

    def test_a_kind_has_a_page_of_its_own_that_can_be_searched(self):
        self.make('My FD', 'FD', 2000)
        self.make('My PPF', 'PPF', 3000)
        phone = self.phone('?kind=FIXED_INCOME')
        self.assertEqual((phone['mode'], [a.name for a in phone['rows']]), ('kind', ['My PPF', 'My FD']))
        self.assertEqual([a.name for a in self.phone('?kind=FIXED_INCOME&search=ppf')['rows']], ['My PPF'])

    def test_search_looks_through_every_kind(self):
        self.make('Rainy day FD', 'FD', 2000)
        phone = self.phone('?search=rainy')
        self.assertEqual((phone['mode'], [a.name for a in phone['rows']]), ('list', ['Rainy day FD']))

    def test_an_unknown_kind_shows_the_usual_page(self):
        self.assertEqual(self.phone('?kind=NOPE')['mode'], 'home')

    def test_a_kind_does_not_stick_to_the_tabs_and_tiles_of_a_computer(self):
        self.make('My FD', 'FD', 2000)
        self.phone('?kind=FIXED_INCOME')
        self.assertFalse(any('kind=' in t['url'] for t in self.response.context['tiles']))

    def tile(self, kind):
        self.phone()
        return next(t for t in self.response.context['tiles'] if t['type'] == kind)

    def test_a_computers_card_tile_says_in_credit_or_owed(self):
        card = self.make('Card', 'CREDIT_CARD', 300)
        self.assertEqual((str(self.tile('SHORT_TERM_CREDIT')['label']), self.tile('SHORT_TERM_CREDIT')['note']), ('Cards in credit', '1 account'))
        card.delete()
        self.make('Other card', 'CREDIT_CARD', -300)
        self.assertEqual((str(self.tile('SHORT_TERM_CREDIT')['label']), self.tile('SHORT_TERM_CREDIT')['note']), ('Owed on cards', '1 of 1 cards'))

    def test_a_computers_loan_tile_counts_every_loan(self):
        self.make('Car account', 'VEHICLE_LOAN', 0, linked_loan=self.loan('Car', 90000))
        self.assertEqual((self.tile('LONG_TERM_LOANS')['total'], self.tile('LONG_TERM_LOANS')['note']), (Decimal('-90000.00'), '1 account'))
        self.loan('Trip', 60000)
        self.assertEqual((self.tile('LONG_TERM_LOANS')['total'], self.tile('LONG_TERM_LOANS')['note']), (Decimal('-150000.00'), '2 loans'))

    def test_an_account_of_an_unknown_type_is_still_listed(self):
        self.make('Very old', 'SOMETHING_ELSE', 40)
        self.assertEqual([(str(g['label']), [a.name for a in g['rows']]) for g in self.phone()['everyday']][-1], ('Other', ['Very old']))

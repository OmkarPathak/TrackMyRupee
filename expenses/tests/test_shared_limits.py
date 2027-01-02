"""Cards of one bank that use one limit: joined only when the person says so, counted once, and each still owes its own."""
import re
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation

from expenses import account_closing, shared_limits
from expenses.dashboard_simple import credit_cards
from expenses.models import Account, Activity, FamilyShare, UserProfile

LIMIT = D('940000')


class Cards:
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('asha', password='x')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True, has_seen_tutorial=True, consent_granted=True)
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_login(self.user)

    def card(self, name, owed=0, limit=LIMIT, **more):
        return Account.objects.create(**{'user': self.user, 'name': name, 'account_type': 'CREDIT_CARD', 'balance': -D(owed), 'currency': '₹',
                                         'credit_limit': limit, **more})

    def three(self):
        self.pay, self.coral, self.trip = self.card('ICICI Amazon Pay', 400000), self.card('ICICI Coral', 100000), self.card('ICICI MakeMyTrip')
        return self.pay, self.coral, self.trip

    def joined(self):
        pay, coral, trip = self.three()
        shared_limits.share(pay, [coral, trip])
        return [self.fresh(c) for c in (pay, coral, trip)]

    def fresh(self, account):
        return Account.objects.get(pk=account.pk)

    def groups(self):
        return [set(names) for names in
                {c.limit_group: {o.name for o in Account.objects.filter(limit_group=c.limit_group)} for c in Account.objects.exclude(limit_group=None)}.values()]


class Base(Cards, TestCase):
    pass


class SumTests(Base):
    def test_all_of_them_use_the_one_limit_and_each_owes_its_own(self):
        for card, own in zip(self.joined(), (400000, 100000, 0)):
            self.assertEqual((card.used_credit, card.limit_used, card.available_credit), (D(own), D(500000), D(440000)), card.name)
            self.assertEqual(round(card.credit_utilization_pct, 1), D('53.2'))

    def test_a_card_in_credit_does_not_make_room_for_the_others(self):
        self.joined()
        Account.objects.filter(pk=self.trip.pk).update(balance=D('50000'))
        self.assertEqual(self.fresh(self.pay).limit_used, D(500000))

    def test_more_than_the_limit_leaves_nothing(self):
        self.joined()
        Account.objects.filter(pk=self.trip.pk).update(balance=D('-600000'))
        card = self.fresh(self.coral)
        self.assertEqual(card.available_credit, D(0))
        self.assertGreater(card.credit_utilization_pct, 100)

    def test_equal_limits_alone_change_nothing(self):
        pay, coral, trip = self.three()
        self.assertEqual([self.fresh(c).available_credit for c in (pay, coral, trip)], [D(540000), D(840000), D(940000)])

    def test_the_sums_of_a_list_take_the_same_few_questions_however_many_cards(self):
        self.joined()
        cards = list(Account.objects.filter(user=self.user))
        with CaptureQueriesContext(connection, ) as few:
            shared_limits.attach(cards, complete=True)
            self.assertEqual({c.limit_used for c in cards}, {D(500000)})
        self.assertEqual(len(few), 0)

    def test_the_name_is_what_their_names_start_with_or_how_many(self):
        name = lambda *names: shared_limits.group_name([Account(name=n) for n in names])
        self.assertEqual(name('ICICI Coral', 'icici Amazon Pay'), 'ICICI')
        self.assertEqual(name('HDFC Bank Regalia', 'HDFC Bank Swiggy'), 'HDFC Bank')
        self.assertEqual(name('Amazon Pay', 'Coral', 'Sapphiro'), '3 cards')


class LeavingTests(Base):
    def test_a_closed_card_leaves_and_the_others_keep_the_limit(self):
        pay, coral, trip = self.joined()
        account_closing.close(trip, timezone.localdate())
        self.assertIsNone(self.fresh(trip).limit_group)
        self.assertEqual(self.fresh(pay).credit_limit, LIMIT)
        self.assertEqual([m.name for m in self.fresh(pay).limit_mates], ['ICICI Coral'])
        self.fresh(coral).delete()
        self.assertIsNone(self.fresh(pay).limit_group)
        self.assertEqual(self.fresh(pay).available_credit, D(540000))

    def test_a_card_that_becomes_another_kind_of_account_leaves(self):
        pay, coral, trip = self.joined()
        trip.account_type = 'OVERDRAFT'
        trip.save()
        self.assertEqual(self.groups(), [{'ICICI Amazon Pay', 'ICICI Coral'}])

    def test_one_card_left_is_a_card_like_any_other(self):
        pay, coral, trip = self.joined()
        trip.delete()
        coral.delete()
        self.assertEqual(self.groups(), [])


class ShareTests(Base):
    def test_taking_one_out_leaves_the_rest_and_taking_all_out_leaves_this_one(self):
        pay, coral, trip = self.joined()
        shared_limits.share(pay, [coral])
        self.assertEqual(self.groups(), [{'ICICI Amazon Pay', 'ICICI Coral'}])
        self.assertTrue(self.fresh(trip).own_limit)
        shared_limits.share(pay, [coral, trip])
        shared_limits.share(pay, [])
        self.assertEqual(self.groups(), [{'ICICI Coral', 'ICICI MakeMyTrip'}])

    def test_a_card_taken_from_another_group_does_not_leave_one_card_alone_in_it(self):
        pay, coral, trip = self.three()
        other = self.card('ICICI Other')
        shared_limits.share(pay, [coral])
        shared_limits.share(trip, [other])
        shared_limits.share(self.fresh(pay), [coral, trip])
        self.assertEqual(self.groups(), [{'ICICI Amazon Pay', 'ICICI Coral', 'ICICI MakeMyTrip'}])
        self.assertIsNone(self.fresh(other).limit_group)

    def test_only_open_cards_of_this_person_in_this_currency(self):
        pay, coral, _trip = self.three()
        stranger = User.objects.create_user('someone')
        theirs = self.card('ICICI Theirs', user=stranger)
        bank, dollars = self.card('ICICI Bank', account_type='SAVINGS_ACCOUNT'), self.card('ICICI Dollar', currency='$')
        shared_limits.share(pay, [coral, theirs, bank, dollars])
        self.assertEqual(self.groups(), [{'ICICI Amazon Pay', 'ICICI Coral'}])


class QuestionTests(Base):
    def asked(self):
        return [[c.name for c in some] for some in shared_limits.waiting(list(Account.objects.filter(user=self.user)))]

    def say(self, card, answer):
        return self.client.post(reverse('account-shared-limit', args=[card.uuid]), {'answer': answer}, follow=True)

    def test_asked_about_one_bank_and_one_limit_only(self):
        self.three()
        self.card('HDFC Regalia')                                # another bank
        self.card('ICICI Sapphiro', limit=D('100000'))           # another limit
        self.card('ICICI No limit', limit=None)
        self.card('ICICI Dollar', currency='$')
        self.card('ICICI Later', account_type='BNPL')
        self.assertEqual(self.asked(), [['ICICI Amazon Pay', 'ICICI Coral', 'ICICI MakeMyTrip']])

    def test_names_that_say_no_bank_are_not_asked_about(self):
        for name in ('Credit Card 1', 'Credit Card 2', 'My Visa', 'My Gold'):
            self.card(name)
        self.assertEqual(self.asked(), [])

    def test_yes_joins_them_and_no_is_never_asked_again(self):
        pay, _coral, _trip = self.three()
        page = self.client.get(reverse('account-detail', args=[pay.uuid]))
        self.assertContains(page, 'id="shared-limit-question"')
        self.assertContains(self.say(pay, 'yes'), 'id="shared-limit"')
        self.assertEqual(len(self.groups()[0]), 3)
        self.assertEqual(self.asked(), [])
        a, _b = self.card('HDFC One', 5), self.card('HDFC Two')
        self.assertNotContains(self.say(a, 'no'), 'shared-limit-question')
        self.assertEqual((len(self.groups()), self.asked()), (1, []))

    def test_a_new_card_of_the_bank_is_asked_about_and_joins_the_others(self):
        self.joined()
        new = self.card('ICICI New')
        self.assertEqual(len(self.asked()[0]), 4)
        self.say(new, 'yes')
        self.assertEqual(len(self.groups()[0]), 4)
        later = self.card('ICICI Later')
        self.say(later, 'no')
        self.assertEqual((len(self.groups()[0]), self.asked()), (4, []))

    def test_someone_elses_card_and_nonsense_are_refused(self):
        pay, *_rest = self.three()
        self.say(pay, 'maybe')
        self.assertEqual(self.groups(), [])
        self.client.force_login(User.objects.create_user('someone', password='x'))
        self.assertEqual(self.say(pay, 'yes').status_code, 404)
        self.assertEqual(self.client.get(reverse('account-shared-limit', args=[pay.uuid])).status_code, 405)
        self.assertEqual(self.groups(), [])

    def test_the_list_asks_once_on_a_computer_and_on_a_phone(self):
        self.three()
        page = self.client.get(reverse('account-list'))
        self.assertContains(page, 'ICICI: do these cards share one limit of ₹9,40,000?')
        words = re.sub(r'<[^>]+>', '', page.content.decode().split('data-limit-row')[1])      # (a short amount carries its exact one)
        self.assertIn('Do these 3 cards share one limit of ₹9.4L?', words)


class FormTests(Base):
    def send(self, card, **more):
        data = {'name': card.name, 'account_type': 'CREDIT_CARD', 'balance': '%.2f' % card.used_credit, 'currency': card.currency,
                'credit_limit': str(card.credit_limit or ''), 'limit_asked': '1', 'balance_owed': '1', **more}
        return self.client.post(reverse('account-edit', args=[card.uuid]), data)

    def test_cards_are_joined_and_the_limit_is_changed_for_all(self):
        pay, coral, trip = self.three()
        self.assertEqual(self.send(pay, shares_limit='on', limit_cards=[coral.pk, trip.pk], credit_limit='1000000').status_code, 302)
        self.assertEqual({c.credit_limit for c in Account.objects.filter(user=self.user)}, {D('1000000')})
        self.assertEqual(len(self.groups()[0]), 3)
        self.assertEqual((self.fresh(coral).balance, self.fresh(pay).balance), (D('-100000'), D('-400000')))

    def test_switched_off_it_leaves(self):
        pay, *_rest = self.joined()
        self.send(pay, limit_cards=[self.coral.pk])
        self.assertEqual(self.groups(), [{'ICICI Coral', 'ICICI MakeMyTrip'}])

    def test_a_page_left_open_from_before_changes_nothing(self):
        pay, *_rest = self.joined()
        self.assertEqual(self.send(pay, limit_asked='').status_code, 302)
        self.assertEqual(len(self.groups()[0]), 3)

    def test_a_limit_or_a_currency_changed_on_such_a_page(self):
        pay, *_rest = self.joined()
        self.send(pay, limit_asked='', credit_limit='700000')
        self.assertEqual({c.credit_limit for c in Account.objects.filter(user=self.user)}, {D('700000')})
        self.send(pay, limit_asked='', currency='$')
        self.assertEqual(self.groups(), [{'ICICI Coral', 'ICICI MakeMyTrip'}])

    def test_what_cannot_be_is_refused_with_a_reason(self):
        pay, coral, _trip = self.three()
        dollars = self.card('ICICI Dollar', currency='$')
        theirs = self.card('Theirs', user=User.objects.create_user('someone'))
        self.assertContains(self.send(pay, shares_limit='on'), 'Choose the cards it shares its limit with.')
        self.assertContains(self.send(pay, shares_limit='on', limit_cards=[dollars.pk]), 'Cards that share a limit are in the same currency.')
        self.assertContains(self.send(pay, shares_limit='on', limit_cards=[coral.pk], credit_limit=''), 'Enter the limit they share.')
        self.assertEqual(self.send(pay, shares_limit='on', limit_cards=[theirs.pk]).status_code, 200)
        self.assertEqual(self.send(pay, shares_limit='on', limit_cards=['x', '²']).status_code, 200)
        self.assertEqual(self.groups(), [])

    def test_a_new_card_joins_as_it_is_added(self):
        pay, *_rest = self.three()
        self.client.post(reverse('account-create'), {'name': 'ICICI New', 'account_type': 'CREDIT_CARD', 'balance': '10', 'balance_owed': '1', 'currency': '₹',
                                                     'credit_limit': '940000', 'limit_asked': '1', 'shares_limit': 'on', 'limit_cards': [pay.pk]})
        self.assertEqual(self.groups(), [{'ICICI New', 'ICICI Amazon Pay'}])

    def test_a_new_card_that_changes_the_currency_cannot_stay(self):
        pay, coral, trip = self.joined()
        self.assertContains(self.send(pay, currency='$', shares_limit='on', limit_cards=[coral.pk, trip.pk]), 'in the same currency')


class PageTests(Base):
    def test_the_cards_page(self):
        pay, coral, trip = self.joined()
        page = self.client.get(reverse('account-detail', args=[coral.uuid]))
        for words in ('Shared limit:', '4,40,000', 'This card ₹1,00,000', 'Other cards ₹4,00,000', '53.2%', 'ICICI Amazon Pay', 'ICICI MakeMyTrip'):
            self.assertContains(page, words)
        split = page.context['limit_split']
        self.assertEqual((round(split['own_pct'], 1), round(split['others_pct'], 1)), (D('10.6'), D('42.6')))

    def test_the_bar_never_runs_over(self):
        self.joined()
        Account.objects.filter(pk=self.trip.pk).update(balance=D('-900000'))
        for card in (self.coral, self.trip):
            split = self.client.get(reverse('account-detail', args=[card.uuid])).context['limit_split']
            self.assertLessEqual(split['own_pct'] + split['others_pct'], 100)

    def phone(self, **q):
        return self.client.get(reverse('account-list'), q).context['phone']

    def test_on_a_phone_they_stand_together_under_one_row(self):
        self.joined()
        self.card('SBI Cashback', 200000, limit=D('746000'))
        Account.objects.filter(pk=self.trip.pk).update(is_pinned=True)
        rows = next(g for g in self.phone()['everyday'] if any(r.name == 'SBI Cashback' for r in g['rows']))['rows']
        self.assertEqual([r.name for r in rows], ['ICICI MakeMyTrip', 'ICICI Amazon Pay', 'ICICI Coral', 'SBI Cashback'])      # (the pinned one leads)
        self.assertEqual([bool(getattr(r, 'phone_shared', None)) for r in rows], [True, False, False, False])
        self.assertEqual(rows[0].phone_shared, {'name': 'ICICI', 'count': 3})
        self.assertContains(self.client.get(reverse('account-list')), '3 cards share one limit')

    def test_all_the_cards_together_count_a_shared_limit_once(self):
        self.joined()
        self.card('SBI Cashback', 200000, limit=D('746000'))
        limits = lambda: next(g for g in self.phone()['everyday'] if g['limits'])['limits']
        self.assertEqual(limits(), {'used': D(700000), 'limit': D('1686000'), 'whole': True})
        page = self.client.get(reverse('account-list'))
        self.assertContains(page, '<b>₹7,00,000</b> used of ₹16,86,000', count=1)       # (the phone's heading)
        self.assertContains(page, 'Total limit: ₹16,86,000', count=1)            # (the box on a computer, under what is owed)
        self.card('No limit', 5000, limit=None)
        self.assertEqual(limits(), {'used': D(700000), 'limit': D('1686000'), 'whole': False})
        page = self.client.get(reverse('account-list'))
        self.assertContains(page, '<b>₹7,05,000</b> owed')
        self.assertContains(page, '₹7,00,000 used of ₹16,86,000', count=2)

    def test_while_the_question_waits_no_total_limit_is_said(self):
        pay, *_rest = self.three()
        page = self.client.get(reverse('account-list'))
        self.assertContains(page, '<b>₹5,00,000</b> owed')
        self.assertNotContains(page, 'Total limit:')
        self.assertNotContains(page, 'used of')
        self.client.post(reverse('account-shared-limit', args=[pay.uuid]), {'answer': 'no'})
        self.assertContains(self.client.get(reverse('account-list')), 'Total limit: ₹28,20,000')

    def test_the_card_that_owes_most_leads_its_group_unless_another_order_is_asked_for(self):
        self.joined()
        names = lambda **q: [r.name for r in self.phone(**q)['everyday'][0]['rows']]
        self.assertEqual(names(), ['ICICI Amazon Pay', 'ICICI Coral', 'ICICI MakeMyTrip'])
        self.assertEqual(names(sort='name_desc'), ['ICICI MakeMyTrip', 'ICICI Coral', 'ICICI Amazon Pay'])
        self.assertEqual(names(sort='balance_asc'), ['ICICI Amazon Pay', 'ICICI Coral', 'ICICI MakeMyTrip'])

    def test_the_page_of_one_kind_is_called_cards_too(self):
        self.three()
        phone = self.phone(kind='SHORT_TERM_CREDIT')        # (the address is the one it had)
        self.assertEqual((phone['label'], phone['note']), ('Cards', '3 cards'))

    def test_a_cards_page_says_owed_or_in_credit_and_no_minus(self):
        for name, owed, words in (('A', 1200, '₹1,200 owed'), ('B', 0, '₹0'), ('C', -300, '₹300 in credit')):
            page = self.client.get(reverse('account-detail', args=[self.card(name, owed, limit=None).uuid])).content.decode()
            figure = re.search(r'data-roll="balance"[^>]*>(.*?)</div>', page, re.S)[1]
            self.assertEqual(' '.join(re.sub(r'<[^>]+>', '', figure).split()), words)
        bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('-50'), currency='₹')
        self.assertContains(self.client.get(reverse('account-detail', args=[bank.uuid])), '₹-50')        # (an overdrawn account as before)

    def test_cards_with_no_limit_say_only_what_is_owed(self):
        self.card('No limit', 5000, limit=None)
        self.assertNotContains(self.client.get(reverse('account-list')), 'used of')

    def test_a_search_that_leaves_one_out_shows_plain_rows(self):
        self.joined()
        page = self.client.get(reverse('account-list'), {'search': 'Coral'})
        self.assertNotContains(page, 'data-shared-limit')

    def test_on_a_computer_every_line_says_it(self):
        self.joined()
        self.assertContains(self.client.get(reverse('account-list')), '53.2% used by 3 cards', count=3)

    def test_in_hindi_and_marathi(self):
        pay, *_rest = self.joined()
        for lang, words in (('hi', 'साझा सीमा:'), ('mr', 'सामायिक मर्यादा:')):
            UserProfile.objects.filter(user=self.user).update(language=lang)
            cache.clear()
            self.client.cookies['django_language'] = lang
            self.assertContains(self.client.get(reverse('account-detail', args=[pay.uuid])), words)
        translation.activate('en')


class OlderVersionTests(Base):
    def test_the_version_before_this_one_can_still_add_an_account(self):
        """While a new version is put live, or after going back to the old one, the database is ahead of the code."""
        card = self.card('ICICI Coral', 100)
        new = ('limit_group', 'own_limit')
        columns = [f.column for f in Account._meta.concrete_fields if f.name not in new and not f.primary_key]
        picked = ', '.join({'uuid': "'0123456789abcdef0123456789abcdef'", 'name': "'From before'"}.get(c, f'"{c}"') for c in columns)
        names = ', '.join(f'"{c}"' for c in columns)
        with connection.cursor() as cursor:
            cursor.execute(f'INSERT INTO expenses_account ({names}) SELECT {picked} FROM expenses_account WHERE id = %s', [card.pk])
        old = Account.objects.get(name='From before')
        self.assertEqual((old.own_limit, old.limit_group, old.limit_used), (False, None, D(100)))


class ElsewhereTests(Base):
    def test_the_simple_dashboard(self):
        self.joined()
        self.assertEqual({r['card'].name: (r['owed'], r['pct']) for r in credit_cards(self.user, timezone.localdate())},
                         {'ICICI Amazon Pay': (D(400000), 53), 'ICICI Coral': (D(100000), 53)})

    def test_guided_setup_changes_the_limit_of_all(self):
        pay, *_rest = self.joined()
        pay.credit_limit = D('500000')
        pay.save()
        shared_limits.limit_changed(pay)
        self.assertEqual({c.credit_limit for c in Account.objects.filter(user=self.user)}, {D('500000')})

    def test_insights_count_the_limit_over_all_the_cards(self):
        from expenses.insights.context import InsightContext
        from expenses.insights.rules.accounts import card_billing_soon, card_utilisation
        self.joined()
        soon = timezone.localdate() + timedelta(days=2)
        Account.objects.filter(pk=self.coral.pk).update(credit_card_billing_day=soon.day)     # (the others have no billing day)
        ctx = InsightContext(self.user)
        self.assertEqual([card.limit_used for card, _owed in ctx.cards], [D(500000)])
        [busy] = card_utilisation(ctx)
        self.assertIn('shares a limit with', str(busy.message))
        if card_billing_soon(ctx):
            self.assertIn('and the limit it shares', str(card_billing_soon(ctx)[0].message))


@override_settings(FAMILY_ENABLED=True)
class FamilyTests(Base):
    def setUp(self):
        super().setUp()
        from expenses.family import shares
        from expenses.tests.family_base import make_family
        self.reader = User.objects.create_user('partner', password='x')
        UserProfile.objects.filter(user=self.reader).update(tier='PRO', is_lifetime=True, has_seen_tutorial=True, consent_granted=True)
        self.household = make_family(self.user, User.objects.get(pk=self.reader.pk))
        self.share = lambda card: shares.set_share(self.user, card, FamilyShare.AMOUNTS)

    def items(self):
        from expenses.family import summary
        cache.clear()
        return [i for i in summary.shared_items(self.user, self.household)]

    def test_what_is_left_is_shown_only_when_every_card_of_the_limit_is_shared(self):
        pay, coral, trip = self.joined()
        self.share(coral)
        [item] = self.items()
        self.assertEqual((item.limit, item.available), (LIMIT, None))       # (it would tell what is owed on the others)
        self.share(pay)
        self.share(trip)
        self.assertEqual({(i.limit, i.available) for i in self.items()}, {(LIMIT, D(440000))})
        self.assertEqual(len({i.limit_key for i in self.items()}), 1)
        self.client.force_login(self.reader)
        cache.clear()
        page = self.client.get(reverse('family-inventory'))
        self.assertEqual({k: page.context['card_totals'][k] for k in ('used', 'limit', 'available', 'percent')},
                         {'used': D(500000), 'limit': LIMIT, 'available': D(440000), 'percent': 53})


class ActivityTests(Cards, TransactionTestCase):       # (a line is written once its save is committed)
    def test_activity_says_it_in_one_line_with_names(self):
        pay, coral, trip = self.three()
        Activity.objects.all().delete()
        FormTests.send(self, pay, shares_limit='on', limit_cards=[coral.pk, trip.pk])
        [line] = Activity.objects.filter(user=self.user)
        self.assertEqual(line.facts['set'], {'shares_limit_with': 'ICICI Coral, ICICI MakeMyTrip'})
        self.assertContains(self.client.get(reverse('activity')), 'Shares its limit with')

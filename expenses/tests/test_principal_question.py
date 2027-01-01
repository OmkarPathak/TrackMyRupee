"""Money moved into an NPS with a principal typed on it: is it that money, or new? The person is asked, and the answer decides."""
import json
from datetime import timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses import principal_question as dp
from expenses.account_valuation import get_current_deposit
from expenses.ledger_read_service import LedgerReadService
from expenses.models import Account, Transfer, UserProfile


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('saver', password='x')
        UserProfile.objects.filter(user=self.user).update(tier='PRO', is_lifetime=True, has_seen_tutorial=True, consent_granted=True)
        self.today = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('5000000'))
        self.client.force_login(self.user)

    def nps(self, principal='100000', days_ago=100, **more):
        account = Account.objects.create(**{'user': self.user, 'name': 'My NPS', 'account_type': 'NPS', 'balance': D('0'),
                                            'deposit_principal': D(principal), **more})
        Account.objects.filter(pk=account.pk).update(created_at=timezone.now() - timedelta(days=days_ago))
        account.refresh_from_db()
        return account

    def pay(self, account, amount, days_ago=0, **more):
        return Transfer.objects.create(user=self.user, from_account=self.bank, to_account=account, amount=D(amount),
                                       date=self.today - timedelta(days=days_ago), **more)

    def worth(self, account):
        return get_current_deposit(Account.objects.get(pk=account.pk))

    def asked(self, account, **more):
        found = dp.question(Account.objects.get(pk=account.pk), **more)
        return [p.amount for p in found.payments] if found else []

    def say(self, account, part=(), new=(), **more):
        return self.client.post(reverse('account-principal', args=[account.uuid]),
                                {'asked': [t.pk for t in (*part, *new)], 'part': [t.pk for t in part], **more})


class WorthTests(Base):
    def test_the_two_cases_no_guess_gets_right(self):
        apart = self.nps()
        a, b = self.pay(apart, '60000', 60), self.pay(apart, '50000', 5)
        self.assertEqual(self.worth(apart), D('210000'))
        self.say(apart, part=(a, b))
        self.assertEqual(self.worth(apart), D('110000'))

        larger = self.nps(name='Larger')
        c = self.pay(larger, '110000', 5)
        self.assertEqual(self.worth(larger), D('110000'))
        self.say(larger, new=(c,))
        self.assertEqual(self.worth(larger), D('210000'))

    def test_part_of_it_and_some_of_it_new(self):
        account = self.nps()
        a, b, c = self.pay(account, '60000', 60), self.pay(account, '7000', 40), self.pay(account, '40000', 5)
        self.say(account, part=(a, c), new=(b,))
        self.assertEqual(self.worth(account), D('107000'))
        self.assertEqual(LedgerReadService.get_net_worth(self.user)[0], D('5000000'))       # (what left the bank is in the NPS)

    def test_after_one_was_new_the_next_are_too_even_of_the_very_amount(self):
        account = self.nps('5000')
        self.say(account, new=(self.pay(account, '5000', 90),))
        for month in (60, 30, 0):
            self.pay(account, '5000', month)
        self.assertEqual(self.worth(account), D('25000'))
        self.assertEqual(self.asked(account), [])

    def test_a_payment_not_said_anything_of_is_guessed_at_from_what_is_still_to_come(self):
        account = self.nps()
        self.say(account, part=(self.pay(account, '60000', 60),))
        self.assertEqual(self.worth(account), D('100000'))
        self.pay(account, '40000', 2)
        self.assertEqual(self.worth(account), D('100000'))

    def test_with_a_rate_the_principal_is_not_added_again(self):
        account = self.nps(deposit_rate=D('10'), deposit_start_date=self.today - timedelta(days=50))
        a, b = self.pay(account, '60000', 40), self.pay(account, '50000', 0)
        alone = self.worth(self.nps(name='No payments', deposit_rate=D('10'), deposit_start_date=self.today - timedelta(days=50)))
        self.assertGreater(self.worth(account), alone + 110000 - 1)
        self.assertEqual(self.asked(account), [D('60000'), D('50000')])
        self.say(account, part=(a, b))
        self.assertEqual(self.worth(account), alone + 10000)                # what is more than the principal is new

    def test_money_taken_out_still_leaves_it(self):
        account = self.nps()
        self.say(account, part=(self.pay(account, '100000', 9),))
        Transfer.objects.create(user=self.user, from_account=Account.objects.get(pk=account.pk), to_account=self.bank, amount=D('30000'), date=self.today)
        self.assertEqual(self.worth(account), D('70000'))

    def test_days_gone_by_are_worth_what_was_so_then(self):
        account = self.nps()
        self.say(account, part=(self.pay(account, '60000', 60), self.pay(account, '50000', 5)))
        account.refresh_from_db()
        balance = lambda day: sum(t.amount for t in Transfer.objects.filter(to_account=account, date__lte=day))
        for days, worth in ((70, '100000'), (30, '100000'), (1, '110000')):
            day = self.today - timedelta(days=days)
            self.assertEqual(get_current_deposit(account, ledger_balance=D(balance(day)), today=day), D(worth), days)


class AskedTests(Base):
    def test_when_it_is_asked(self):
        account = self.nps()
        self.assertEqual(self.asked(account), [])                           # nothing was moved in
        a = self.pay(account, '60000', 60)
        self.assertEqual(self.asked(account), [D('60000')])
        self.say(account, part=(a,))
        self.assertEqual(self.asked(account), [])
        b = self.pay(account, '50000', 5)
        self.assertEqual(self.asked(account), [D('50000')])                 # the rest may still be coming
        self.say(account, part=(b,))
        self.pay(account, '9000', 1)
        self.assertEqual(self.asked(account), [])                           # all there: what follows is new

    def test_when_it_is_not(self):
        cases = {
            'by a schedule': (self.nps(name='A'), {'description': 'NPS (Recurring)'}),
            'before it was added here': (self.nps(name='B', days_ago=3), {'days_ago': 30}),
            'the opening balance has it': (self.nps(name='C', balance=D('100000')), {}),
            'no principal': (self.nps(name='D', deposit_principal=None), {}),
            'an FD': (self.nps(name='E', account_type='FD'), {}),
            'a PPF with a rate': (self.nps(name='F', account_type='PPF', deposit_rate=D('7.1'), deposit_start_date=self.today - timedelta(days=90)), {}),
            'closed': (self.nps(name='G', deposit_closed_date=self.today), {}),
            'deleted': (self.nps(name='H', is_active=False), {}),
        }
        for name, (account, how) in cases.items():
            with self.subTest(name):
                transfer = self.pay(account, '60000', **how)
                self.assertEqual(self.asked(account), [])
                self.assertIsNone(dp.after_transfer(transfer))
        self.assertEqual(self.asked_of_ppf_without_a_rate(), [D('60000')])

    def asked_of_ppf_without_a_rate(self):
        account = self.nps(name='P', account_type='PPF')
        self.pay(account, '60000')
        return self.asked(account)

    def test_what_each_answer_would_make_it_worth(self):
        account = self.nps()
        transfer = self.pay(account, '110000')
        found = dp.question(Account.objects.get(pk=account.pk))
        self.assertEqual((found.worth_if_part, found.worth_if_new), (D('110000'), D('210000')))
        for how, worth in (({'part': (transfer,)}, found.worth_if_part), ({'new': (transfer,)}, found.worth_if_new)):
            self.say(account, **how)
            self.assertEqual(self.worth(account), worth)


class PagesTests(Base):
    def page(self, account, query=''):
        return self.client.get(reverse('account-detail', args=[account.uuid]) + query)

    def test_the_account_asks_and_then_says_it_was_answered(self):
        account = self.nps()
        transfer = self.pay(account, '60000')
        self.assertContains(self.page(account), 'Is this ₹60,000 part of the ₹1,00,000 principal you entered?')
        self.assertContains(self.client.get(reverse('account-list')), 'Is the money you moved in part of its principal?')
        self.assertRedirects(self.say(account, part=(transfer,)), reverse('account-detail', args=[account.uuid]))
        page = self.page(account)
        self.assertNotContains(page, 'id="principal-question"')
        self.assertContains(page, '?principal=change')
        self.assertNotContains(self.client.get(reverse('account-list')), 'Is the money you moved in part of its principal?')
        self.assertContains(self.page(account, '?principal=change'), 'id="principal-question"')

    def test_several_are_a_list_and_it_can_be_changed(self):
        account = self.nps()
        a, b = self.pay(account, '60000', 60), self.pay(account, '50000', 5)
        self.assertContains(self.page(account), 'Which of these are part of the ₹1,00,000 principal')
        self.say(account, part=(a,), new=(b,))
        page = self.page(account, '?principal=change')
        self.assertContains(page, f'value="{a.pk}" checked')
        self.assertNotContains(page, f'value="{b.pk}" checked')
        self.say(account, part=(a, b))
        self.assertEqual(self.worth(account), D('110000'))

    def test_saving_a_transfer_leads_to_the_question_and_back(self):
        account = self.nps()
        here = reverse('account-detail', args=[account.uuid])
        send = lambda query='', to=account, amount='60000': self.client.post(reverse('transfer-create') + query, {
            'from_account': self.bank.pk, 'to_account': to.pk, 'amount': amount, 'date': self.today.isoformat(), 'description': ''})
        self.assertRedirects(send('?next=/accounts/'), f'{here}?next=%2Faccounts%2F#principal-question', fetch_redirect_response=False)
        self.assertContains(self.page(account, '?next=%2Faccounts%2F'), 'name="next" value="/accounts/"')
        transfer = Transfer.objects.get()
        self.assertRedirects(self.say(account, new=(transfer,), next='/accounts/'), '/accounts/', fetch_redirect_response=False)
        self.assertRedirects(self.say(account, new=(transfer,), next='https://evil.example/'), here, fetch_redirect_response=False)
        self.assertRedirects(send('?next=/accounts/', amount='500'), '/accounts/', fetch_redirect_response=False)     # not asked again
        wallet = Account.objects.create(user=self.user, name='Wallet', account_type='CASH_WALLET', balance=D('0'))
        self.assertRedirects(send(to=wallet), reverse('transfer-list'), fetch_redirect_response=False)

    def test_the_sheet_is_told_where_the_question_is(self):
        account = self.nps()
        save = lambda key, to: self.client.post(reverse('money-sheet-save', args=['move']), json.dumps({
            'key': key, 'amount': '60000', 'date': self.today.isoformat(), 'description': '', 'from': self.bank.pk, 'to': to.pk}),
            content_type='application/json').json()
        saved = save('11111111-1111-4111-8111-111111111111', account)
        self.assertTrue(saved['success'], saved)
        self.assertEqual(saved['ask_url'], reverse('account-detail', args=[account.uuid]) + '#principal-question')
        wallet = Account.objects.create(user=self.user, name='Wallet', account_type='CASH_WALLET', balance=D('0'))
        self.assertIsNone(save('22222222-2222-4222-8222-222222222222', wallet)['ask_url'])

    def test_only_ones_own_payments_into_this_account(self):
        account, other = self.nps(), self.nps(name='Other NPS')
        theirs = self.pay(other, '60000')
        self.say(account, part=(theirs,))
        theirs.refresh_from_db()
        self.assertIsNone(theirs.part_of_principal)
        self.client.post(reverse('account-principal', args=[account.uuid]), {'asked': ['x', '-1', '²', '9' * 40, ''], 'part': ['x']})
        self.client.force_login(User.objects.create_user('stranger', password='x'))
        self.assertEqual(self.say(other, part=(theirs,)).status_code, 404)
        self.assertEqual(self.client.get(reverse('account-principal', args=[other.uuid])).status_code, 405)

    def test_the_cached_figures_go(self):
        from expenses import signals
        account = self.nps()
        transfer = self.pay(account, '60000')
        with mock.patch.object(signals, 'invalidate_dashboard_cache') as dropped:
            self.say(account, part=(transfer,))
        dropped.assert_called_once_with(user_id=self.user.pk)


class EditedTests(Base):
    def test_an_edit_keeps_the_answer_and_another_account_forgets_it(self):
        account, other = self.nps(), self.nps(name='Other NPS')
        transfer = self.pay(account, '60000')
        stale = Transfer.objects.get(pk=transfer.pk)
        self.say(account, part=(transfer,))
        stale.amount = D('65000')                       # (read before the answer, saved after it)
        stale.save()
        self.assertIs(Transfer.objects.get(pk=transfer.pk).part_of_principal, True)
        self.assertEqual(self.worth(account), D('100000'))
        stale.to_account = other
        stale.save()
        self.assertIsNone(Transfer.objects.get(pk=transfer.pk).part_of_principal)

    def test_deleting_the_payment_leaves_the_principal(self):
        account = self.nps()
        transfer = self.pay(account, '60000')
        self.say(account, part=(transfer,))
        Transfer.objects.get(pk=transfer.pk).delete()
        self.assertEqual(self.worth(account), D('100000'))

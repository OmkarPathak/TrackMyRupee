"""The Add income and Move Money sheets: what they start with, saving by the full forms' rules, Undo, and whose accounts they touch."""
import json
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from expenses.models import Account, Income, RecurringTransaction, Transfer


class MoneySheetTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('sheet', password='x')
        Account.objects.filter(user=self.user).delete()
        self.bank = self.account('HDFC Bank', 'SAVINGS_ACCOUNT', 10000)
        self.cash = self.account('Cash', 'CASH_WALLET', 500)
        self.other = User.objects.create_user('someone', password='x')
        self.theirs = self.account('Theirs', 'SAVINGS_ACCOUNT', 900, self.other)
        self.client.force_login(self.user)
        self.today = timezone.localdate()

    def account(self, name, kind, balance, user=None):
        return Account.objects.create(user=user or self.user, name=name, account_type=kind, balance=balance)

    def post(self, name, kind, body, *args):
        return self.client.post(reverse(f'money-sheet-{name}', args=[kind, *args]), json.dumps(body), content_type='application/json')

    def income(self, **changes):
        return self.post('save', 'income', {'key': 'k1', 'amount': '5000', 'currency': '₹', 'date': str(self.today), 'description': 'Salary', 'source': 'Salary',
                                            'account': self.bank.pk, 'repeats': '', **changes})

    def move(self, **changes):
        return self.post('save', 'move', {'key': 'm1', 'amount': '200', 'date': str(self.today), 'from': self.bank.pk, 'to': self.cash.pk, 'description': '', **changes})

    def balance(self, account):
        account.refresh_from_db()
        return account.balance

    def test_income_is_added_and_taken_back(self):
        answer = self.income().json()
        income = Income.objects.get(user=self.user)
        self.assertEqual((income.amount, income.source_type, income.account, income.description), (Decimal('5000'), 'Salary', self.bank, 'Salary'))
        self.assertEqual(answer['message'], 'Added ₹5,000 · Salary · HDFC Bank')
        self.assertEqual(self.balance(self.bank), 15000)
        self.assertEqual(self.client.get(answer['edit_url']).status_code, 200)
        self.assertTrue(self.client.post(answer['undo_url']).json()['success'])
        self.assertFalse(Income.objects.exists())
        self.assertEqual(self.balance(self.bank), 10000)

    def test_money_is_moved_and_taken_back(self):
        answer = self.move().json()
        self.assertEqual(answer['message'], 'Moved ₹200 from HDFC Bank to Cash')
        self.assertEqual((self.balance(self.bank), self.balance(self.cash)), (9800, 700))
        self.assertTrue(self.client.post(answer['undo_url']).json()['success'])
        self.assertEqual((self.balance(self.bank), self.balance(self.cash)), (10000, 500))

    def test_the_same_request_twice_is_one_entry(self):
        for send, model in ((self.income, Income), (self.move, Transfer)):
            first, second = send().json(), send().json()
            self.assertEqual((first['duplicate'], second['duplicate']), (False, True))
            self.assertEqual(first['undo_url'], second['undo_url'])
            self.assertEqual(model.objects.count(), 1)

    def test_what_the_forms_refuse(self):
        later = str(self.today + timedelta(days=5))
        for changes, field in (({'amount': '0'}, 'amount'), ({'amount': ''}, 'amount'), ({'amount': '-5'}, 'amount'), ({'amount': 'abc'}, 'amount'), ({'date': later}, 'date'),
                               ({'date': 'x'}, 'date'), ({'source': ''}, 'source'), ({'source': 'Made up'}, 'source'), ({'account': ''}, 'account'),
                               ({'account': self.theirs.pk}, 'account'), ({'currency': 'zz'}, 'amount'), ({'repeats': 'HOURLY'}, 'repeats')):
            with self.subTest(changes):
                answer = self.income(**changes)
                self.assertEqual(answer.status_code, 400)
                self.assertIn(field, answer.json()['field_errors'])
        for changes, field in (({'amount': '10001'}, 'amount'), ({'amount': '0'}, ''), ({'date': 'x'}, 'date'), ({'to': ''}, 'to'), ({'from': None}, 'from'),
                               ({'to': self.theirs.pk}, 'to'), ({'from': self.theirs.pk}, 'from')):
            with self.subTest(changes):
                answer = self.move(**changes)
                self.assertEqual(answer.status_code, 400)
                self.assertIn(field, answer.json()['field_errors'])
        self.assertEqual(self.move(to=self.bank.pk).status_code, 400)          # into itself
        self.assertFalse(Income.objects.exists() or Transfer.objects.exists())
        self.assertEqual((self.balance(self.bank), self.balance(self.cash), self.balance(self.theirs)), (10000, 500, 900))

    def test_an_income_that_repeats(self):
        answer = self.income(repeats='MONTHLY').json()
        self.assertTrue(answer['success'])
        self.assertIsNone(answer['undo_url'])                                   # taking it back would leave the schedule
        schedule = RecurringTransaction.objects.get(user=self.user)
        self.assertEqual((schedule.transaction_type, schedule.frequency, schedule.amount), ('INCOME', 'MONTHLY', Decimal('5000')))

    def test_undo_is_only_for_my_own_and_only_for_a_while(self):
        theirs = Income.objects.create(user=self.other, date=self.today, amount=5, source_type='Salary', account=self.theirs)
        self.assertEqual(self.post('undo', 'income', {}, theirs.uuid).status_code, 404)
        self.income()
        mine = Income.objects.get(user=self.user)
        Income.objects.filter(pk=mine.pk).update(created_at=timezone.now() - timedelta(minutes=11))
        self.assertEqual(self.post('undo', 'income', {}, mine.uuid).status_code, 409)
        self.assertEqual(Income.objects.count(), 2)

    def test_what_a_sheet_starts_with(self):
        self.income(key='a', description='Rent', source='Rental Income', amount='950')
        self.income(key='b', description='Rent', source='Rental Income', amount='950', account=self.cash.pk)
        self.move()
        data = self.client.get(reverse('money-sheet-data', args=['income'])).json()['data']
        self.assertEqual([a['name'] for a in data['accounts'] if a['id'] == self.theirs.pk], [])
        self.assertEqual({k: data['usual'][0][k] for k in ('name', 'source', 'amount')}, {'name': 'Rent', 'source': 'Rental Income', 'amount': '950'})
        self.assertEqual(data['start'], {'account': self.cash.pk, 'last_used': True})
        self.assertEqual(data['sources'][0]['value'], 'Rental Income')
        data = self.client.get(reverse('money-sheet-data', args=['move'])).json()['data']
        self.assertEqual((data['usual'][0]['from'], data['usual'][0]['to'], data['start']), (self.bank.pk, self.cash.pk, {'from': self.bank.pk, 'last_used': True}))

    def test_an_only_account_is_chosen(self):
        self.cash.delete()
        self.assertEqual(self.client.get(reverse('money-sheet-data', args=['income'])).json()['data']['start']['account'], self.bank.pk)

    def test_reading_a_line(self):
        self.income(description='From amit', source='Business')
        read = self.post('parse', 'income', {'text': 'from amit 70 in cash'}).json()['data']
        self.assertEqual((read['source'], read['account_id'], Decimal(read['amount']), read['check']), ('Business', self.cash.pk, 70, []))
        read = self.post('parse', 'move', {'text': '2000 hdfc to cash'}).json()['data']
        self.assertEqual((read['from_id'], read['to_id']), (self.bank.pk, self.cash.pk))
        self.assertEqual(self.post('parse', 'move', {'text': ''}).status_code, 400)
        self.assertEqual(Income.objects.count(), 1)

    def test_who_and_what_is_let_in(self):
        self.assertEqual(self.client.get(reverse('money-sheet-data', args=['loan'])).status_code, 404)
        self.assertEqual(self.client.post(reverse('money-sheet-save', args=['income']), 'nonsense', content_type='application/json').status_code, 400)
        self.assertContains(self.client.get(reverse('money-sheet')), 'id="tmr-money-sheet"')
        demo = User.objects.create_user('demo', password='x')
        self.client.force_login(demo)
        self.assertEqual(self.client.get(reverse('money-sheet-data', args=['move'])).status_code, 403)
        self.assertEqual(self.post('parse', 'income', {'text': 'salary 5'}).status_code, 200)
        self.assertEqual(self.income().status_code, 302)          # the demo is read-only, and nothing was added
        self.assertFalse(Income.objects.exists())
        self.client.logout()
        self.assertEqual(self.income().status_code, 302)
        self.assertEqual(self.client.get(reverse('money-sheet')).status_code, 302)

    def test_opening_a_sheet_stays_cheap(self):
        """However many entries and accounts there are: who is asking (2), and what the sheet starts with."""
        for number in range(8):
            Account.objects.create(user=self.user, name=f'Extra {number}', account_type='SAVINGS_ACCOUNT', balance=10)
        for kind in ('income', 'move'):
            self.client.get(reverse('money-sheet-data', args=[kind]))
            with self.subTest(kind=kind), CaptureQueriesContext(connection) as seen:
                self.client.get(reverse('money-sheet-data', args=[kind]))
            self.assertLessEqual(len(seen), 9, [q['sql'][:90] for q in seen.captured_queries])

    def test_the_full_forms_carry_over_what_was_filled_in(self):
        form = self.client.get(reverse('income-create'), {'amount': '1250.5', 'date': '2026-01-05', 'description': 'Refund', 'source_type': 'Refund / Reimbursement',
                                                          'account': self.cash.pk, 'currency': '$'}).context['form']
        self.assertEqual({f: str(form[f].value()) for f in ('amount', 'date', 'description', 'source_type', 'account', 'currency')},
                         {'amount': '1250.50', 'date': '2026-01-05', 'description': 'Refund', 'source_type': 'Refund / Reimbursement', 'account': str(self.cash.pk), 'currency': '$'})
        form = self.client.get(reverse('transfer-create'), {'amount': '9', 'from_account': self.cash.pk, 'to_account': self.bank.pk}).context['form']
        self.assertEqual((str(form['amount'].value()), form['from_account'].value(), form['to_account'].value()), ('9.00', self.cash.pk, self.bank.pk))
        # nonsense, and someone else's account, are left out
        form = self.client.get(reverse('transfer-create'), {'amount': 'NaN', 'date': 'x', 'to_account': self.theirs.pk, 'from_account': 'x'}).context['form']
        self.assertNotIn('amount', form.initial)
        self.assertNotEqual(form['to_account'].value(), self.theirs.pk)
        self.assertEqual(self.client.get(reverse('income-create'), {'amount': '1e999999', 'account': '9' * 40, 'currency': 'x', 'source_type': 'x'}).status_code, 200)

    def test_links_to_a_sheet_do_not_bring_up_the_page_loader(self):
        """The loader's placeholder would cover the sheet for ten seconds."""
        import re
        from pathlib import Path
        links = [tag for f in Path('templates').rglob('*.html') for tag in re.findall(r'<a [^\n]*data-money-sheet="[^\n]*', f.read_text(encoding='utf-8'))]
        self.assertGreater(len(links), 10)
        for tag in links:
            self.assertIn('no-loader', tag)

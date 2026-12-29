"""The example in the empty box of the entry sheets: it names the person's own accounts, and typing it gives what it says."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone, translation

from expenses.entry_examples import expense_examples, income_examples, move_examples
from expenses.models import Account
from expenses.money_parser import parse_income, parse_move
from expenses.parser import parse_expense_nl

S, CASH, CARD = 'SAVINGS_ACCOUNT', 'CASH_WALLET', 'CREDIT_CARD'
LANGUAGES = {'en': 'e.g. ', 'hi': 'जैसे ', 'mr': 'उदा. '}
OWNED = {
    'bank and cash': [('ICICI Savings 2041', S), ('Pocket Cash', CASH), ('Visa Card', CARD)],
    'two of one bank': [('HDFC Savings', S), ('HDFC Regalia', CARD), ('Cash', CASH)],
    'only cash': [('Cash', CASH)],
    'none': [],
    'plain names': [('Savings Account', S), ('Bank', S)],
    'long name': [('Maharashtra Gramin Bank', S), ('Wallet', CASH)],
    'devanagari': [('एसबीआई बचत', S), ('नकद', CASH)],
    'a shop': [('Paytm', 'DIGITAL_WALLET'), ('Axis', S)],
    'words of the example': [('Salary', S), ('Yesterday', S)],
    'signs': [('100% Fund', S), ('A <b>& "Co"', S), ('Kotak/811', S)],
}


def accounts(rows):
    return [{'id': i, 'name': name, 'type': kind} for i, (name, kind) in enumerate(rows, 1)]


class ExampleTests(SimpleTestCase):
    def each(self):
        for language, start in LANGUAGES.items():
            for name, rows in OWNED.items():
                with self.subTest(language=language, accounts=name), translation.override(language):
                    yield accounts(rows), start

    def lines(self, texts, start):
        self.assertEqual(texts, sorted(texts, key=len, reverse=True))
        for text in texts:
            self.assertEqual(text.startswith(start), text is not texts[-1], text)       # (the last is for a very narrow phone)
            self.assertLessEqual(len(text), 34)
            yield text.removeprefix(start)

    def test_every_expense_example_reads_as_it_says(self):
        for own, start in self.each():
            for line in self.lines(expense_examples(own, 1), start):
                read = parse_expense_nl(line, account_info=own)
                self.assertEqual((float(read['amount']), read['description']), (500, 'Petrol' if start == 'e.g. ' else 'पेट्रोल'), line)

    def test_every_income_example_reads_as_it_says(self):
        for own, start in self.each():
            for line in self.lines(income_examples(own, 1), start):
                read = parse_income(line, own)
                self.assertEqual((float(read['amount']), read['source'], read['check']), (85000, 'Salary', []), line)

    def test_every_move_example_reads_as_it_says(self):
        for own, start in self.each():
            for line in self.lines(move_examples(own, 1, None), start):
                read = parse_move(line, own)
                self.assertEqual((float(read['amount']), read['description']), (2000, ''), line)

    def test_they_name_the_account_that_is_used(self):
        own = accounts(OWNED['bank and cash'])
        self.assertEqual(expense_examples(own, 1), ['e.g. petrol 500 icici', 'e.g. petrol 500', 'petrol 500'])
        self.assertEqual(expense_examples(own, 3)[0], 'e.g. petrol 500 visa')
        self.assertEqual(income_examples(own, 1)[0], 'e.g. salary 85000 icici')
        self.assertEqual(move_examples(own, 1, None), ['e.g. 2000 icici to cash', 'e.g. 2000 to cash', '2000 to cash'])
        self.assertEqual(move_examples(own, 1, 3)[0], 'e.g. 2000 icici to visa')

    def test_without_a_name_to_say_they_show_the_day(self):
        self.assertEqual(expense_examples([], None)[0], 'e.g. petrol 500 yesterday')
        self.assertEqual(income_examples(accounts(OWNED['plain names']), 1)[0], 'e.g. salary 85000 yesterday')
        yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
        for language, start in LANGUAGES.items():
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(parse_expense_nl(expense_examples([], None)[0][len(start):])['date'], yesterday)
                self.assertEqual(parse_income(income_examples([], None)[0][len(start):], [])['date'], yesterday)


class ExampleInTheSheetsTests(TestCase):
    def test_each_sheet_gets_its_examples(self):
        user = User.objects.create_user('examples', password='x')
        Account.objects.filter(user=user).delete()
        for name, kind in OWNED['bank and cash']:
            Account.objects.create(user=user, name=name, account_type=kind, balance=1000)
        self.client.force_login(user)
        for url, text in ((reverse('expense-composer-data'), 'petrol 500 icici'), (reverse('money-sheet-data', args=['income']), 'salary 85000 icici'),
                          (reverse('money-sheet-data', args=['move']), '2000 icici to cash')):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).json()['data']['examples'][0], 'e.g. ' + text)

"""Reading a line about money that came in or moved (expenses/money_parser.py), on phrases people type, say and paste."""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.test import SimpleTestCase

from expenses.money_parser import parse_income, parse_move

TODAY = date(2026, 12, 28)          # a Monday
ACCOUNTS = [
    dict(id=1,name='HDFC Bank (Main)',type='SALARY_ACCOUNT'),
    dict(id=2,name='HDFC Regalia Credit Card',type='CREDIT_CARD'),
    dict(id=3,name='SBI Savings',type='SAVINGS_ACCOUNT'),
    dict(id=4,name='Cash Wallet',type='CASH_WALLET'),
    dict(id=5,name='ICICI Amazon Pay Credit Card',type='CREDIT_CARD'),
    dict(id=6,name='Groww Mutual Funds',type='MUTUAL_FUND'),
    dict(id=7,name='Trip to Goa',type='SAVINGS_ACCOUNT')]
S, F, B, I, R, C, X, O = 'Salary','Freelance / Consulting','Business','Investment Returns','Rental Income','Cashback & Rewards','Refund / Reimbursement','Other'
INCOMES = [      # text, amount, description, source('?' ask), days ago, account('?' ask), repeats
    ('salary 85000','85000','Salary',S,0,None,None),
    ('salary 85k','85000','Salary',S,0,None,None),
    ('got salary 85000 in hdfc','85000','Salary',S,0,1,None),
    ('salary credited 85000','85000','Salary',S,0,None,None),
    ('salary 85000 every month','85000','Salary',S,0,None,'MONTHLY'),
    ('monthly salary 85000','85000','Monthly salary',S,0,None,None),
    ('logo design freelance 12000 yesterday','12000','Logo design freelance',F,1,None,None),
    ('from amit 5000','5000','From amit','?',0,None,None),
    ('received 5000 from amit','5000','From amit','?',0,None,None),
    ('amit paid me back 500','500','Amit paid me back',X,0,None,None),
    ('flipkart refund 1299','1299','Flipkart refund',X,0,None,None),
    ('refund from amazon 999','999','Refund from amazon',X,0,None,None),
    ('refund 999 hdfc','999','Refund',X,0,'?',None),
    ('refund 999 on regalia card','999','Refund',X,0,2,None),
    ('cashback 120','120','Cashback',C,0,None,None),
    ('amazon cashback 75 yesterday','75','Amazon cashback',C,1,None,None),
    ('dividend from hdfc 500','500','Dividend from hdfc',I,0,None,None),
    ('fd interest 1200 in sbi','1200','FD interest',I,0,3,None),
    ('bank interest 640','640','Bank interest',I,0,None,None),
    ('rent from tenant 18000','18000','Rent from tenant',R,0,None,None),
    ('rent received 18000 sbi','18000','Rent',R,0,3,None),
    ('kiraya 9000 cash','9000','Kiraya',R,0,4,None),
    ('shop sale 4500 cash','4500','Shop sale',B,0,4,None),
    ('birthday gift 2000 from mom','2000','Birthday gift from mom',O,0,None,None),
    ('sold old phone 7000 olx','7000','Sold old phone olx',O,0,None,None),
    ('bonus 1.5 lakh','150000','Bonus',S,0,None,None),
    ('salary 1.2L','120000','Salary',S,0,None,None),
    ('client payment $300','300','Client payment',F,0,None,None),
    ('tuition 3000 on friday','3000','Tuition',F,3,None,None),
    ('5000','5000','','?',0,None,None),
    ('salary','X','Salary',S,0,None,None),
    ('salary 80000 and bonus 20000','?','',S,0,None,None),
    ('pagar 40000','40000','Pagar',S,0,None,None),
    ('वेतन 45000','45000','वेतन',S,0,None,None),
    ('पगार 45000 काल','45000','पगार',S,1,None,None),
    ('ब्याज 500','500','ब्याज',I,0,None,None),
    ('salary aayi 50000','50000','Salary',S,0,None,None),
    ('amit se 500 mile','500','','?',0,None,None),
    ('stipend 15000 neft','15000','Stipend',S,0,None,None),
    ('i received 2000 as a gift','2000','Gift',O,0,None,None),
    ('salary 85000 hdfc regalia','85000','Salary',S,0,2,None),
    ('scholarship 10000 to sbi account','10000','Scholarship',O,0,3,None),
    ('pension 22000 1 dec','22000','Pension',S,27,None,None),
    ('Rs 85,000.00 credited to your A/c XX1234 on 27-12-26 by NEFT from ACME LTD. Avl Bal Rs 90,000','85000','Acme ltd','?',1,None,None),
    ('Rs 450.00 debited from a/c XX1234 on 27-12-26 to VPA swiggy@ybl','?','','?',1,None,None),
    ('INR 1,200.00 credited to SBI A/c XX5678 on 28-Dec-26 towards interest. Avl Bal INR 40,000.00','1200','Interest',I,0,3,None),
    ('july salary 90000','90000','July salary',S,0,None,None),
    ('zomato refund 240 credited','240','Zomato refund',X,0,None,None),
    ('phonepe cashback 21','21','Phonepe cashback',C,0,None,None),
    ('gpay reward 51','51','Gpay reward',C,0,None,None),
    ('freelance work for acme 25000 sbi','25000','Freelance work for acme',F,0,3,None),
    ('rent 15000 har mahine','15000','Rent',R,0,None,'MONTHLY'),
    ('interest credited 312 in sbi on 26 dec','312','Interest',I,2,3,None),
    ('mom sent 3000','3000','Mom sent','?',0,None,None),
    ('ria returned 750 cash','750','Ria returned',X,0,4,None),
    ('diwali bonus 20000','20000','Diwali bonus',S,0,None,None),
    ('consulting fee $1200 last friday','1200','Consulting fee',F,3,None,None),
    ('sold bike 45000 cash','45000','Sold bike',O,0,4,None),
    ('mutual fund redemption 30000 hdfc','30000','Mutual fund redemption',I,0,1,None),
    ('salary 85000 1 jan','85000','Salary',S,361,None,None),
    ('income 5000','5000','','?',0,None,None),
    ('house rent from tenant 12000 in cash','12000','House rent from tenant',R,0,4,None),
    ('दुकान बिक्री 3000 रोख','3000','दुकान बिक्री',B,0,4,None),
]
MOVES = [       # text, amount, from, to, note, ago
    ('2000 hdfc to cash','2000',1,4,'',0),
    ('move 10000 from hdfc','10000',1,None,'',0),
    ('from hdfc to sbi 5000','5000',1,3,'',0),
    ('hdfc to sbi 5000','5000',1,3,'',0),
    ('transfer 5000 to sbi from hdfc','5000',1,3,'',0),
    ('5000 to sbi','5000',None,3,'',0),
    ('hdfc sbi 5000','5000',1,3,'',0),
    ('hdfc -> sbi 5000','5000',1,3,'',0),
    ('hdfc → cash 2k','2000',1,4,'',0),
    ('withdraw 5000','5000',None,4,'',0),
    ('withdrew 5000 from hdfc','5000',1,4,'',0),
    ('atm 2000 yesterday','2000',None,4,'',1),
    ('atm withdrawal sbi 3000','3000',3,4,'',0),
    ('deposit 3000 in sbi','3000',4,3,'',0),
    ('deposited 3000 cash to hdfc','3000',4,1,'',0),
    ('credit card bill 12000','12000',None,'?','Credit card bill',0),
    ('regalia card bill 12000 from hdfc','12000',1,2,'Credit card bill',0),
    ('hdfc card bill 12000','12000',None,2,'Credit card bill',0),
    ('pay amazon pay card 4000 from sbi','4000',3,5,'',0),
    ('sip 5000','5000',None,6,'SIP',0),
    ('sip 5000 groww from hdfc','5000',1,6,'SIP',0),
    ('invest 10000 in groww','10000',None,6,'Invest',0),
    ('5000 groww','5000',None,6,'',0),
    ('hdfc se sbi me 5000','5000',1,3,'',0),
    ('hdfc se cash 2000 nikale','2000',1,4,'',0),
    ('sbi se 2000 nikala','2000',3,4,'',0),
    ('2000 cash sbi me jama','2000',4,3,'',0),
    ('2000 to trip to goa','2000',None,7,'',0),
    ('hdfc to trip to goa 2000 yesterday','2000',1,7,'',1),
    ('move 5000 to hdfc','5000',None,'?','',0),
    ('sbi to hdfc 5000','5000',3,'?','',0),
    ('5000 to ramesh','5000',None,None,'Ramesh',0),
    ('5000','5000',None,None,'',0),
    ('hdfc to cash','X',1,4,'',0),
    ('hdfc to sbi 5000 for rent share','5000',1,3,'Rent share',0),
    ('emergency fund 5000 hdfc to sbi','5000',1,3,'Emergency fund',0),
    ('hdfc to sbi 5000 upi on friday','5000',1,3,'',3),
    ('hdfc to hdfc 500','500',1,2,'',0),
    ('cash to sbi 1.5k','1500',4,3,'',0),
    ('एटीएम 2000','2000',None,4,'',0),
    ('hdfc से sbi में 5000','5000',1,3,'',0),
    ('sent 2000 hdfc savings to sbi','2000',1,3,'',0),
    ('from cash wallet to hdfc bank (main) 700','700',4,1,'',0),
    ('wallet to sbi 300','300',4,3,'',0),
    ('pay regalia 5000','5000',None,2,'',0),
    ('5000 hdfc to regalia','5000',1,2,'',0),
    ('took out 1000 from atm','1000',None,4,'',0),
    ('paid credit card bill from sbi 8000','8000',3,'?','Credit card bill',0),
    ('transferred 25k from sbi to groww for sip','25000',3,6,'SIP',0),
    ('sbi to cash 500 yesterday','500',3,4,'',1),
    ('hdfc to sbi 2,500.50','2500.50',1,3,'',0),
    ('10000 savings to groww','10000','?',6,'',0),
    ('goa trip saving 3000 hdfc to trip to goa','3000',1,7,'Goa trip saving',0),
    ('sbi ko 5000 bheje hdfc se','5000',1,3,'',0),
    ('hdfc से cash 1000','1000',1,4,'',0),
    ('sbi मध्ये 2000 जमा','2000',4,3,'',0),
    ('move money','X',None,None,'',0),
    ('hdfc to icici 900','900',1,5,'',0),
    ('sbi to sbi 100','100',3,'?','',0),
    ('2.68L hdfc to icici','268000',1,5,'',0),
    ('2.68l hdfc to icici','268000',1,5,'',0),
    ('hdfc to sbi 2 L','200000',1,3,'',0),
    ('₹1.5L hdfc to sbi','150000',1,3,'',0),

]


@mock.patch('django.utils.timezone.localdate', lambda: TODAY)
class MoneyParserTests(SimpleTestCase):
    def check_amount(self, result, wanted):
        if wanted == '?':
            self.assertIn('amount', result['check'])
        elif wanted == 'X':
            self.assertIsNone(result['amount'])
        else:
            self.assertEqual(Decimal(result['amount']), Decimal(wanted))
            self.assertNotIn('amount', result['check'])

    def check_account(self, result, field, wanted):
        self.assertEqual(field in result['check'], wanted == '?')
        if wanted != '?':
            self.assertEqual(result[f'{field}_id'], wanted)

    def test_incomes(self):
        for text, amount, description, source, ago, account, repeats in INCOMES:
            with self.subTest(text=text):
                result = parse_income(text, ACCOUNTS)
                self.check_amount(result, amount)
                self.check_account(result, 'account', account)
                if description:
                    self.assertEqual(result['description'], description)
                self.assertEqual(result['source'] or '?', source)
                self.assertEqual(result['date'], (TODAY - timedelta(days=ago)).isoformat())
                self.assertEqual(result['repeats'], repeats)

    def test_moves(self):
        for text, amount, source, target, note, ago in MOVES:
            with self.subTest(text=text):
                result = parse_move(text, ACCOUNTS)
                self.check_amount(result, amount)
                self.check_account(result, 'from', source)
                self.check_account(result, 'to', target)
                self.assertEqual(result['description'], note)
                self.assertEqual(result['date'], (TODAY - timedelta(days=ago)).isoformat())

    def test_the_source_chosen_before_for_the_same_words(self):
        self.assertEqual(parse_income('from amit 5000', ACCOUNTS, {'from amit': 'Business'})['source'], 'Business')
        self.assertEqual(parse_income('from amit 5000', ACCOUNTS)['check'], ['source'])

    def test_what_it_could_be_is_offered(self):
        self.assertEqual(parse_move('credit card bill 900', ACCOUNTS)['options'], {'to': [2, 5]})
        self.assertEqual(set(parse_income('refund 999 hdfc', ACCOUNTS)['options']['account']), {1, 2})

    def test_numbers_said_in_hindi_and_marathi(self):
        from expenses.parser import _HINDI, _MARATHI, parse_expense_nl
        for numbers in (_HINDI, _MARATHI):
            self.assertEqual(len(numbers.split()), 99)
        for text, amount in (('सैलरी पचासी हज़ार', 85000), ('सैलरी पचासी हजार', 85000), ('सैलरी पचासी ह\u095bार', 85000), ('पगार पंच्याऐंशी हजार', 85000),
                             ('किराया साढ़े तीन हजार', 3500), ('भाडे अडीच हजार', 2500), ('किराया डेढ़ लाख', 150000), ('भाडे बारा हजार पाचशे', 12500),
                             ('ब्याज सात सौ पचहत्तर रुपये', 775), ('व्याज सातशे पंच्याहत्तर रुपये', 775), ('सैलरी दो लाख पैंतीस हजार', 235000), ('salary sadhe teen hazar', 3500)):
            with self.subTest(text=text):
                self.assertEqual(Decimal(parse_income(text, ACCOUNTS)['amount']), amount)
                self.assertEqual(Decimal(parse_expense_nl(text)['amount']), amount)

    def test_as_a_phone_writes_down_speech(self):
        for text, amount, source, account in (('Salary 85,000.', 85000, 'Salary', None), ('received two thousand rupees from Amit', 2000, None, None),
                                              ('सैलरी 85000 एचडीएफसी में आई', 85000, 'Salary', 1), ('I got rent of ₹18,000 yesterday', 18000, 'Rental Income', None)):
            with self.subTest(text=text):
                result = parse_income(text, ACCOUNTS)
                self.assertEqual((Decimal(result['amount']), result['source'], result['account_id']), (amount, source, account))
        for text, amount, source, target in (('Move 2,000 from HDFC to cash.', 2000, 1, 4), ('transfer five thousand rupees from HDFC to SBI', 5000, 1, 3),
                                             ('दो हजार एचडीएफसी से कैश', 2000, 1, 4), ('एसबीआयला 5000 एचडीएफसीमधून', 5000, 1, 3)):
            with self.subTest(text=text):
                result = parse_move(text, ACCOUNTS)
                self.assertEqual((Decimal(result['amount']), result['from_id'], result['to_id']), (amount, source, target))

    def test_nothing_to_read(self):
        for read in (parse_income, parse_move):
            self.assertIsNone(read('  ', ACCOUNTS))
            self.assertIsNone(read('', []))
            self.assertIsNone(read('5000 hdfc to cash', [])['from_id'] if read is parse_move else read('5000 in cash', [])['account_id'])

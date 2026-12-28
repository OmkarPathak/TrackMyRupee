"""What a person would expect from the lines people really type, say or paste: one phrase a line."""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.test import SimpleTestCase

from expenses import parser
from expenses.composer import closest_category

TODAY = date(2026, 12, 28)                    # a Monday
CATEGORIES = ['Dining Out', 'Groceries', 'Transport', 'Shopping', 'Bills & Utilities', 'Entertainment', 'Health', 'Education', 'Rent',
              'Travel', 'Subscriptions', 'Personal Care', 'Gifts', 'Other']
ACCOUNTS = [
    {'id': 1, 'name': 'HDFC Bank (Main)', 'type': 'SALARY_ACCOUNT'},
    {'id': 2, 'name': 'HDFC Regalia Credit Card', 'type': 'CREDIT_CARD'},
    {'id': 3, 'name': 'SBI Savings', 'type': 'SAVINGS_ACCOUNT'},
    {'id': 4, 'name': 'Cash Wallet', 'type': 'CASH_WALLET'},
    {'id': 5, 'name': 'ICICI Amazon Pay Credit Card', 'type': 'CREDIT_CARD'},
]

# text, amount, description, days ago, category, payment method, account
#   amount '?...': the person has to be asked; 'X': there is none.  description '', category None, method None: not looked at.
#   method '?': something must be said about the method.  account '?': the person has to be asked; None: none may be assumed.
PHRASES = [
    ('tea 20', '20', 'Tea', 0, 'Dining Out', None, None),
    ('swiggy 320', '320', 'Swiggy', 0, 'Dining Out', None, None),
    ('zomato dinner 450 upi', '450', 'Zomato dinner', 0, 'Dining Out', 'UPI', None),
    ('petrol 1500 yesterday credit card', '1500', 'Petrol', 1, 'Transport', 'Credit Card', None),
    ('auto 80', '80', 'Auto', 0, 'Transport', None, None),
    ('ola 230', '230', 'Ola', 0, 'Transport', None, None),
    ('rapido 60', '60', 'Rapido', 0, 'Transport', None, None),
    ('metro 40', '40', 'Metro', 0, 'Transport', None, None),
    ('uber to airport 650', '650', 'Uber to airport', 0, 'Transport', None, None),
    ('spent 200 on lunch', '200', 'Lunch', 0, 'Dining Out', None, None),
    ('i spent 200 on lunch', '200', 'Lunch', 0, 'Dining Out', None, None),
    ('paid 500 for electricity', '500', 'Electricity', 0, 'Bills & Utilities', None, None),
    ('paid rs 500 to ramesh for plumbing', '500', 'Ramesh for plumbing', 0, None, None, None),
    ('bought shoes for 2000', '2000', 'Shoes', 0, 'Shopping', None, None),
    ('bought milk 60', '60', 'Milk', 0, 'Groceries', None, None),
    ('milk 60 and bread 40', '100?', 'Milk and bread 40', 0, 'Groceries', None, None),
    ('2 kg rice 140', '140', '2 kg rice', 0, 'Groceries', None, None),
    ('rice 5kg 350', '350', 'Rice 5kg', 0, 'Groceries', None, None),
    ('pizza 2 450', '450', 'Pizza 2', 0, 'Dining Out', None, None),
    ('3 movie tickets 900', '900', '3 movie tickets', 0, 'Entertainment', None, None),
    ('2 coffee 180', '180', '2 coffee', 0, 'Dining Out', None, None),
    ('1l petrol 105', '105', '1l petrol', 0, 'Transport', None, None),
    ('dmart 2,340.50', '2340.50', 'Dmart', 0, 'Groceries', None, None),
    ('bigbasket 1200', '1200', 'Bigbasket', 0, 'Groceries', None, None),
    ('blinkit 430', '430', 'Blinkit', 0, 'Groceries', None, None),
    ('zepto 210', '210', 'Zepto', 0, 'Groceries', None, None),
    ('amazon 999', '999', 'Amazon', 0, 'Shopping', None, None),
    ('myntra 1499', '1499', 'Myntra', 0, 'Shopping', None, None),
    ('netflix 649', '649', 'Netflix', 0, None, None, None),
    ('spotify 119', '119', 'Spotify', 0, None, None, None),
    ('jio recharge 299', '299', 'Jio recharge', 0, 'Bills & Utilities', None, None),
    ('wifi bill 799', '799', 'Wifi bill', 0, 'Bills & Utilities', None, None),
    ('gas cylinder 1100', '1100', 'Gas cylinder', 0, 'Bills & Utilities', None, None),
    ('house rent 25000', '25000', 'House rent', 0, 'Rent', None, None),
    ('rent 25k', '25000', 'Rent', 0, 'Rent', None, None),
    ('maid salary 3000', '3000', 'Maid salary', 0, None, None, None),
    ('doctor 700', '700', 'Doctor', 0, 'Health', None, None),
    ('medicines 340', '340', 'Medicines', 0, 'Health', None, None),
    ('gym 1500', '1500', 'Gym', 0, 'Health', None, None),
    ('haircut 250', '250', 'Haircut', 0, 'Personal Care', None, None),
    ('school fees 12000', '12000', 'School fees', 0, 'Education', None, None),
    ('movie 600', '600', 'Movie', 0, 'Entertainment', None, None),
    ('flight to goa 5400', '5400', 'Flight to goa', 0, 'Travel', None, None),
    ('hotel goa 4000', '4000', 'Hotel goa', 0, 'Travel', None, None),
    ('birthday gift 1200', '1200', 'Birthday gift', 0, 'Gifts', None, None),
    ('sofa 1.5 lakh', '150000', 'Sofa', 0, None, None, None),
    ('car 2 lakh', '200000', 'Car', 0, None, None, None),
    ('1.5k shoes', '1500', 'Shoes', 0, 'Shopping', None, None),
    ('₹450 lunch', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('450/- lunch', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch 450/-', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch rs.450', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch rs 450 only', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch Rs450', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch 450rs', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('450 lunch', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch-450', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch: 450', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch=450', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch450', '450', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch 240 tomorrow', '240', 'Lunch', -1, 'Dining Out', None, None),
    ('lunch 240 day before yesterday', '240', 'Lunch', 2, 'Dining Out', None, None),
    ('lunch 240 2 days ago', '240', 'Lunch', 2, 'Dining Out', None, None),
    ('lunch 240 3 days back', '240', 'Lunch', 3, 'Dining Out', None, None),
    ('lunch 240 a week ago', '240', 'Lunch', 7, 'Dining Out', None, None),
    ('lunch 240 on friday', '240', 'Lunch', 3, 'Dining Out', None, None),
    ('lunch 240 last friday', '240', 'Lunch', 3, 'Dining Out', None, None),
    ('lunch sunday 240', '240', 'Lunch', 1, 'Dining Out', None, None),
    ('lunch 240 on monday', '240', 'Lunch', 0, 'Dining Out', None, None),
    ('dinner last night 900', '900', 'Dinner', 1, 'Dining Out', None, None),
    ('dinner 900 last night', '900', 'Dinner', 1, 'Dining Out', None, None),
    ('lunch 240 this morning', '240', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch 240 3 dec', '240', 'Lunch', 25, 'Dining Out', None, None),
    ('lunch 240 on 3rd', '240', 'Lunch', 25, 'Dining Out', None, None),
    ('lunch 240 on the 3rd', '240', 'Lunch', 25, 'Dining Out', None, None),
    ('3/12 lunch 240', '240', 'Lunch', 25, 'Dining Out', None, None),
    ('lunch 240 03-12-2026', '240', 'Lunch', 25, 'Dining Out', None, None),
    ('lunch 240 3.12.2026', '240', 'Lunch', 25, 'Dining Out', None, None),
    ('lunch 240 dec 3', '240', 'Lunch', 25, 'Dining Out', None, None),
    ('lunch 240 yest', '240', 'Lunch', 1, 'Dining Out', None, None),
    ('lunch 240 yday', '240', 'Lunch', 1, 'Dining Out', None, None),
    ('lunch 240 yesterday evening', '240', 'Lunch', 1, 'Dining Out', None, None),
    ('sunday newspaper 50 today', '50', 'Sunday newspaper', 0, None, None, None),
    ('tea 20 cash', '20', 'Tea', 0, 'Dining Out', 'Cash', 4),
    ('lunch 300 gpay', '300', 'Lunch', 0, 'Dining Out', 'UPI', None),
    ('lunch 300 phonepe', '300', 'Lunch', 0, 'Dining Out', 'UPI', None),
    ('shoes 2000 hdfc', '2000', 'Shoes', 0, 'Shopping', None, '?'),
    ('shoes 2000 hdfc regalia', '2000', 'Shoes', 0, 'Shopping', None, 2),
    ('shoes 2000 hdfc credit card', '2000', 'Shoes', 0, 'Shopping', 'Credit Card', 2),
    ('shoes 2000 hdfc debit card', '2000', 'Shoes', 0, 'Shopping', 'Debit Card', 1),
    ('shoes 2000 hdfc upi', '2000', 'Shoes', 0, 'Shopping', 'UPI', 1),
    ('shoes 2000 from sbi', '2000', 'Shoes', 0, 'Shopping', None, 3),
    ('shoes 2000 icici', '2000', 'Shoes', 0, 'Shopping', None, 5),
    ('amazon 2000 sbi', '2000', 'Amazon', 0, 'Shopping', None, 3),
    ('amazon pay 500 electricity', '500', 'Electricity', 0, 'Bills & Utilities', None, 5),
    ('amazon 500 hdfc regalia', '500', 'Amazon', 0, 'Shopping', None, 2),
    ('shoes 2000 by card', '2000', 'Shoes', 0, 'Shopping', '?', None),
    ('shoes 2000 using credit card', '2000', 'Shoes', 0, 'Shopping', 'Credit Card', None),
    ('shoes 2000 net banking', '2000', 'Shoes', 0, 'Shopping', 'NetBanking', None),
    ('birthday card 50', '50', 'Birthday card', 0, None, None, None),
    ('pan card 107', '107', 'Pan card', 0, None, None, None),
    ('metro card recharge 200', '200', 'Metro card recharge', 0, 'Transport', None, None),
    ('cash 500 vegetables', '500', 'Vegetables', 0, 'Groceries', 'Cash', 4),
    ('paytm 200 chai', '200', 'Chai', 0, 'Dining Out', 'UPI', None),
    ('coffee $5', '5', 'Coffee', 0, 'Dining Out', None, None),
    ('coffee 5 dollars', '5', 'Coffee', 0, 'Dining Out', None, None),
    ('coffee 5 usd', '5', 'Coffee', 0, 'Dining Out', None, None),
    ('taxi 20 euros', '20', 'Taxi', 0, 'Transport', None, None),
    ('aed 30 taxi', '31?', 'Aed taxi', 0, 'Transport', None, None),
    ('lunch 200+50', '250', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch 200 + 50 tip', '250', 'Lunch tip', 0, 'Dining Out', None, None),
    ('tea 20 x 3', '60', 'Tea', 0, 'Dining Out', None, None),
    ('lunch five hundred', '500', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch two hundred fifty', '250', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch five hundred rupees', '500', 'Lunch', 0, 'Dining Out', None, None),
    ('chai pachas', '50', 'Chai', 0, 'Dining Out', None, None),
    ('sabzi do sau', '200', 'Sabzi', 0, 'Groceries', None, None),
    ('chai 20 ka', '20', 'Chai', 0, 'Dining Out', None, None),
    ('kal petrol 500 ka dala', '500', 'Petrol', 1, 'Transport', None, None),
    ('sabzi 200', '200', 'Sabzi', 0, 'Groceries', None, None),
    ('doodh 60', '60', 'Doodh', 0, 'Groceries', None, None),
    ('kirana 1200', '1200', 'Kirana', 0, 'Groceries', None, None),
    ('khana 300 cash me', '300', 'Khana', 0, 'Dining Out', 'Cash', 4),
    ('bijli bill 1800', '1800', 'Bijli bill', 0, 'Bills & Utilities', None, None),
    ('dawai 300', '300', 'Dawai', 0, 'Health', None, None),
    ('चाय 20', '20', 'चाय', 0, 'Dining Out', None, None),
    ('सब्जी 200 कल', '200', 'सब्जी', 1, 'Groceries', None, None),
    ('दूध ६०', '60', 'दूध', 0, 'Groceries', None, None),
    ('भाजी 200', '200', 'भाजी', 0, 'Groceries', None, None),
    ('किराणा 900 रोख', '900', 'किराणा', 0, 'Groceries', 'Cash', None),
    ('पेट्रोल 500 काल', '500', 'पेट्रोल', 1, 'Transport', None, None),
    ('रिक्शा 50', '50', 'रिक्शा', 0, 'Transport', None, None),
    ('औषध 300', '300', 'औषध', 0, 'Health', None, None),
    ('iphone 15 case 800', '800', 'Iphone 15 case', 0, 'Shopping', None, None),
    ('bus 500d 25', '25', 'Bus 500d', 0, 'Transport', None, None),
    ('ott 1 year 1499', '1499', 'Ott 1 year', 0, None, None, None),
    ('recharge 9876543210 299', '299', 'Recharge 9876543210', 0, 'Bills & Utilities', None, None),
    ('7up 40', '40', '7up', 0, None, None, None),
    ('hotel 2 nights 6000', '6000', 'Hotel 2 nights', 0, 'Travel', None, None),
    ('lunch at 1pm 300', '300', 'Lunch', 0, 'Dining Out', None, None),
    ('lunch for 4 people 1200', '1200', 'Lunch for 4 people', 0, 'Dining Out', None, None),
    ('50% off shirt 700', '700', '50% off shirt', 0, 'Shopping', None, None),
    ('Rs 450.00 debited from a/c XX1234 on 27-12-26 to VPA swiggy@ybl UPI Ref 636112345678', '450', 'Swiggy', 1, 'Dining Out', 'UPI', None),
    ('Your A/c XX1234 debited by Rs.1,250.00 on 27Dec26 transfer to BIGBASKET Refno 636112345678 -SBI', '1250', 'Bigbasket', 1, 'Groceries', None, 3),
    ('Rs.899 spent on your HDFC Bank Regalia Credit Card ending 4321 at MYNTRA on 26-12-2026. Avl Limit: Rs.1,20,000', '899', 'Myntra', 2, 'Shopping', 'Credit Card', 2),
    ('INR 2,340.00 spent on ICICI Bank Card XX9012 on 25-Dec-26 at DMART. Avl Lmt: INR 85,000.00', '2340', 'Dmart', 3, 'Groceries', 'Credit Card', 5),
    ('Sent Rs.120.00 From HDFC Bank A/C *1234 To UBER INDIA On 28/12/26 Ref 636298765432', '120', 'Uber india', 0, 'Transport', None, 1),
    ('Paid ₹60 to Sharma Tea Stall using PhonePe', '60', 'Sharma Tea Stall', 0, 'Dining Out', 'UPI', None),
    ('sun cream 450', '450', 'Sun cream', 0, None, None, None),
    ('black friday shoes 2000', '2000', 'Black friday shoes', 0, 'Shopping', None, None),
    ('one plus phone 32000', '32000', 'One plus phone', 0, None, None, None),
    ('two coffees 180', '180', 'Two coffees', 0, 'Dining Out', None, None),
    ('march past uniform 900', '900', 'March past uniform', 0, None, None, None),
    ('may flower bouquet 300', '300', 'May flower bouquet', 0, None, None, None),
    ('1/2 kg paneer 200', '200', '1/2 kg paneer', 0, 'Groceries', None, None),
    ('coca cola 40', '40', 'Coca cola', 0, None, None, None),
    ('teacher gift 500', '500', 'Teacher gift', 0, 'Gifts', None, None),
    ('book cover 60', '60', 'Book cover', 0, 'Education', None, None),
    ('cash withdrawal 5000', '5000', 'Withdrawal', 0, None, 'Cash', 4),
    ('train ticket to pune 340 upi', '340', 'Train ticket to pune', 0, 'Transport', 'UPI', None),
    ('dinner with ria 1200 last night', '1200', 'Dinner with ria', 1, 'Dining Out', None, None),
    ('lunch with team 2400 on wednesday', '2400', 'Lunch with team', 5, 'Dining Out', None, None),
    ('groceries sat 900', '900', 'Groceries sat', 0, 'Groceries', None, None),
    ('groceries on sat 900', '900', 'Groceries', 2, 'Groceries', None, None),
    ('uber 3 days ago 210', '210', 'Uber', 3, 'Transport', None, None),
    ('ek chai 10', '10', 'Ek chai', 0, 'Dining Out', None, None),
    ('do samose 30', '30', 'Do samose', 0, None, None, None),
    ('auto wale ko 70 diye', '70', 'Auto wale', 0, 'Transport', None, None),
    ('aaj sabzi mandi 340', '340', 'Sabzi mandi', 0, 'Groceries', None, None),
    ('parso doctor 600', '600', 'Doctor', 2, 'Health', None, None),
    ('kal raat dinner 800', '800', 'Dinner', 1, 'Dining Out', None, None),
    ('petrol ₹2,000 hdfc regalia yesterday', '2000', 'Petrol', 1, 'Transport', None, 2),
    ('zomato 540 icici amazon pay', '540', 'Zomato', 0, 'Dining Out', None, 5),
    ('flipkart 2300 from hdfc bank', '2300', 'Flipkart', 0, 'Shopping', None, 1),
    ('fees 5000 sbi netbanking', '5000', 'Fees', 0, 'Education', 'NetBanking', 3),
    ('medicine 230 sbi savings', '230', 'Medicine', 0, 'Health', None, 3),
    ('dinner 900 using sbi card', '900', 'Dinner', 0, 'Dining Out', 'Debit Card', 3),
    ('paid electricity bill 1840 via gpay', '1840', 'Electricity bill', 0, 'Bills & Utilities', 'UPI', None),
    ('gave 200 to watchman', '200', 'Watchman', 0, None, None, None),
    ('i bought a shirt for 899 yesterday', '899', 'Shirt', 1, 'Shopping', None, None),
    ('ordered pizza 450 from dominos', '450', 'Pizza dominos', 0, 'Dining Out', None, None),
    ('just paid 60 for parking', '60', 'Parking', 0, 'Transport', None, None),
    ('spent rs. 1,20,000 on laptop', '120000', 'Laptop', 0, 'Shopping', None, None),
    ('emi 12,500', '12500', 'Emi', 0, None, None, None),
    ('sip 5000', '5000', 'Sip', 0, None, None, None),
    ('tea 10 + 10', '20', 'Tea', 0, 'Dining Out', None, None),
    ('bus 25*2', '50', 'Bus', 0, 'Transport', None, None),
    ('milk 2 x 33', '66', 'Milk', 0, 'Groceries', None, None),
    ('iphone 17 pro 134900', '134900', 'Iphone 17 pro', 0, 'Shopping', None, None),
    ('4k tv 45000', '45000', '4k tv', 0, None, None, None),
    ('90s party 1500', '1500', '90s party', 0, 'Entertainment', None, None),
    ('a4 paper 320', '320', 'A4 paper', 0, None, None, None),
    ('covid test 2024 500', '2024?', 'Covid test 500', 0, None, None, None),
    ('taj mahal 1100 23 nov', '1100', 'Taj mahal', 35, None, None, None),
    ('lunch 25 dec 450', '450', 'Lunch', 3, 'Dining Out', None, None),
    ('christmas dinner 2500 on 25th', '2500', 'Christmas dinner', 3, 'Dining Out', None, None),
    ('rent 1 dec 22000', '22000', 'Rent', 27, 'Rent', None, None),
    ('lunch 2 jan 300', '300', 'Lunch', 360, 'Dining Out', None, None),
    ('5 star hotel 9000', '9000', '5 star hotel', 0, 'Travel', None, None),
    ('water can 40', '40', 'Water can', 0, 'Bills & Utilities', None, None),
    ('gol gappe 30', '30', 'Gol gappe', 0, None, None, None),
    ('ola electric service 1200', '1200', 'Ola electric service', 0, 'Transport', None, None),
    ('swiggy instamart 640', '640', 'Swiggy instamart', 0, 'Groceries', None, None),
    ('uber eats 300', '300', 'Uber eats', 0, None, None, None),
    ('chai three hundred', '300', 'Chai', 0, 'Dining Out', None, None),
    ('shoes two thousand five hundred', '2500', 'Shoes', 0, 'Shopping', None, None),
    ('rent twenty five thousand', '25000', 'Rent', 0, 'Rent', None, None),
    ('sabzi dhai sau', '250', 'Sabzi', 0, 'Groceries', None, None),
    ('चाय पचास रुपये', '50', 'चाय', 0, 'Dining Out', None, None),
    ('दूध दो सौ', '200', 'दूध', 0, 'Groceries', None, None),
    ('one tea', 'X', 'One tea', 0, 'Dining Out', None, None),
    ('saath khana', 'X', '', 0, None, None, None),
    ('dinner 7pm 850', '850', 'Dinner', 0, 'Dining Out', None, None),
    ('dinner 850 at 7:30 pm yesterday', '850', 'Dinner', 1, 'Dining Out', None, None),
    ('room 302 snacks 150', '302?', 'Room snacks 150', 0, 'Dining Out', None, None),
    ('flat 4 maintenance 3500', '3500', 'Flat 4 maintenance', 0, 'Rent', None, None),
    ('gift card 1000', '1000', 'Gift card', 0, 'Gifts', None, None),
    ('UPI/P2M/636112345678/ZEPTO/UTIB 210', '210', '', 0, None, 'UPI', None),
    ('Dear Customer, Rs.340.00 is debited from A/c XXXX5678 for BLINKIT on 26-12-26. Avl Bal Rs 23,450.10. Not you? Call 18002586161', '340', 'Blinkit', 2, 'Groceries', None, None),
    ('Alert: You have spent Rs. 1,299.00 on HDFC Bank Credit Card xx4321 at AMAZON PAY INDIA on 27-DEC-2026 14:05. Not you? Call 18002586161', '1299', 'Amazon pay india', 1, 'Shopping', 'Credit Card', 2),
    ('Dear UPI user A/C X1234 debited by 55.0 on date 27Dec26 trf to CHAI POINT Refno 636198765432. If not u? call 1800111109. -SBI', '55', 'Chai point', 1, 'Dining Out', 'UPI', 3),
    ('ICICI Bank Acct XX789 debited for Rs 1,500.00 on 25-Dec-26; RAPIDO credited. UPI:636198765432. Call 18002662 for dispute', '1500', 'Rapido', 3, 'Transport', 'UPI', None),
    ('Rs 5,000.00 credited to your A/c XX1234 on 28-12-26 by NEFT from ACME LTD. Avl Bal Rs 90,000', '1?', '', 0, None, None, None),
    ('45000 4k tv', '45000', '4k tv', 0, None, None, None),
    ('bonus 10k spent on trip 5k', '10000?', '', 0, None, None, None),
    ('You have done a UPI txn. Your a/c no. XXXXXXXX1234 is debited for Rs.80.00 on 28-Dec-26 and credited to VPA ramesh.auto@okaxis', '80', 'Ramesh auto', 0, 'Transport', 'UPI', None),
]


class PhraseTests(SimpleTestCase):
    def read(self, text, **kwargs):
        with mock.patch.object(parser.timezone, 'localdate', lambda: TODAY):
            return parser.parse_expense_nl(text, user_categories=CATEGORIES, account_info=ACCOUNTS, default_account=ACCOUNTS[0], **kwargs)

    def test_each_phrase_is_read_as_a_person_would(self):
        for text, amount, description, ago, category, method, account in PHRASES:
            with self.subTest(text):
                got = self.read(text)
                if amount.startswith('X'):
                    self.assertIsNone(got['amount'])
                elif amount.endswith('?'):
                    self.assertIn('amount', got['check'])
                else:
                    self.assertEqual(Decimal(got['amount']), Decimal(amount))
                    self.assertNotIn('amount', got['check'])
                if description:
                    self.assertEqual(got['description'].lower(), description.lower())
                self.assertEqual(got['date'], (TODAY - timedelta(days=ago)).isoformat())
                if category:
                    self.assertEqual(closest_category(got['category'], CATEGORIES) or got['category'], category)
                if method == '?':
                    self.assertTrue(got['payment_method'] or got['payment_ambiguous'])
                elif method:
                    self.assertEqual(got['payment_method'], method)
                if account == '?':
                    self.assertIn('account', got['check'])
                else:
                    self.assertEqual(got['account_id'], account)

    def test_someone_without_the_narrow_categories_gets_the_broad_ones(self):
        few = ['Food', 'Transport', 'Utilities', 'Other']
        for text, category in (('flight 5400', 'Transport'), ('netflix 649', 'Utilities'), ('haircut 250', 'Other'), ('gift 500', 'Other')):
            with self.subTest(text), mock.patch.object(parser.timezone, 'localdate', lambda: TODAY):
                self.assertEqual(parser.parse_expense_nl(text, user_categories=few)['category'], category)

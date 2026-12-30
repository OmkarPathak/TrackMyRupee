"""Statements laid out the way Indian banks, cards and payment apps export them (headings, dates, padding, footers).

The people and numbers are made up. The layouts are written from what these banks' exports look like, not copied from a real
customer's file: when a real one is misread, add its layout here. Every file tells the same story, so one check fits all.
"""
import io
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from expenses.importing.layout import detect_layout
from expenses.importing.parsing import read_sheets
from expenses.importing.rows import CREDIT, DEBIT, assign_directions, date_cells, parse_rows
from expenses.importing.values import detect_day_first

D = Decimal
# (day, money, which way): balance goes 10,000 → 9,650 → 84,650 → 83,449.50 → 83,949.50
STORY = [(date(2026, 12, 1), D('350'), DEBIT), (date(2026, 12, 2), D('75000'), CREDIT),
         (date(2026, 12, 15), D('1200.50'), DEBIT), (date(2026, 12, 16), D('500'), CREDIT)]
CARD_STORY = [(date(2026, 12, 1), D('350'), DEBIT), (date(2026, 12, 2), D('5000'), CREDIT),
              (date(2026, 12, 15), D('1200.50'), DEBIT)]

BANKS = {
    'HDFC Bank, delimited': ('hdfc.csv', """
  Date     ,Narration                                                                                                                ,Value Dat,Debit Amount       ,Credit Amount      ,Chq/Ref Number   ,Closing Balance
 01/12/26  ,UPI-ZOMATO-ZOMATO@HDFCBANK-HDFC0000001-100000000001-FOOD                                                                 , 01/12/26 ,          350.00    ,            0.00    ,0000100000000001 ,       9650.00
 02/12/26  ,NEFT CR-CITI0000001-ACME LTD-SALARY DEC                                                                                  , 02/12/26 ,            0.00    ,        75000.00    ,CITIN26000000001 ,      84650.00
 15/12/26  ,POS 416021XXXXXX0001 RELIANCE FRESH                                                                                      , 15/12/26 ,         1200.50    ,            0.00    ,0000000000000003 ,      83449.50
 16/12/26  ,UPI-RAHUL-RAHUL@OKAXIS-REFUND                                                                                            , 16/12/26 ,            0.00    ,          500.00    ,0000100000000004 ,      83949.50
"""),
    'HDFC Bank, Excel': ('hdfc.xls', """<html><body><table>
<tr><td>HDFC BANK Ltd.</td></tr><tr><td>Statement of accounts</td></tr><tr><td>A/C Open Date : 01/01/2015</td></tr>
<tr><td>********</td><td>********</td><td>********</td></tr>
<tr><td>Date</td><td>Narration</td><td>Chq./Ref.No.</td><td>Value Dt</td><td>Withdrawal Amt.</td><td>Deposit Amt.</td><td>Closing Balance</td></tr>
<tr><td>********</td><td>**********************</td><td>************</td><td>********</td><td>******************</td><td>******************</td><td>******************</td></tr>
<tr><td>01/12/26</td><td>UPI-ZOMATO</td><td>0000100000000001</td><td>01/12/26</td><td>350.0</td><td></td><td>9650.0</td></tr>
<tr><td>02/12/26</td><td>SALARY DEC</td><td>CITIN1</td><td>02/12/26</td><td></td><td>75000.0</td><td>84650.0</td></tr>
<tr><td>15/12/26</td><td>POS RELIANCE FRESH</td><td>3</td><td>15/12/26</td><td>1200.5</td><td></td><td>83449.5</td></tr>
<tr><td>16/12/26</td><td>UPI-RAHUL-REFUND</td><td>4</td><td>16/12/26</td><td></td><td>500.0</td><td>83949.5</td></tr>
<tr><td>********</td><td>********</td></tr><tr><td>STATEMENT SUMMARY  :-</td></tr>
<tr><td>Opening Balance</td><td></td><td>Dr Count</td><td>Cr Count</td><td>Debits</td><td>Credits</td><td>Closing Bal</td></tr>
<tr><td>10000.0</td><td></td><td>2</td><td>2</td><td>1550.5</td><td>75500.0</td><td>83949.5</td></tr>
<tr><td>Generated On: 17-Dec-2026 10:00:00</td></tr><tr><td>*Closing balance includes funds earmarked for hold and uncleared funds</td></tr></table></body></html>"""),
    'State Bank of India': ('sbi.xls', """Account Name       :\t_Ms. A PERSON
Address            :\t_1 SOME ROAD
Date               :\t_17 Dec 2026
Account Number     :\t_00000011111111111
Interest Rate(% p.a.)  :\t_2.5
MOD Balance  :\t_0.00
Start Date         :\t_1 Dec 2026
End Date           :\t_17 Dec 2026

Txn Date\tValue Date\tDescription\tRef No./Cheque No.\t        Debit\tCredit\tBalance
1 Dec 2026\t1 Dec 2026\t   TO TRANSFER-UPI/DR/100000000001/ZOMATO/HDFC/zomato/Food--\tTRANSFER TO 4897690162091 /\t350.00\t \t9,650.00
2 Dec 2026\t2 Dec 2026\t   BY TRANSFER-NEFT*CITI0000001*SALARY--\tTRANSFER FROM 3199678044304\t \t75,000.00\t84,650.00
15 Dec 2026\t15 Dec 2026\t   by debit card-SBIPG 100000000003 RELIANCE--\t\t1,200.50\t \t83,449.50
16 Dec 2026\t16 Dec 2026\t   BY TRANSFER-UPI/CR/100000000004/RAHUL--\tTRANSFER FROM 4897694162097\t \t500.00\t83,949.50
\t\t\t\t\t\t
**This is a computer generated statement and does not require a signature
"""),
    'ICICI Bank': ('icici.csv', """DETAILED STATEMENT,,,,,,,,
,Account Number,000101000001 ( INR )  - A PERSON,,,,,,
,Transaction Date from,01/12/2026,to,17/12/2026,,,,
,S No.,Value Date,Transaction Date,Cheque Number,Transaction Remarks,Withdrawal Amount (INR ),Deposit Amount (INR ),Balance (INR )
,1,01/12/2026,01/12/2026,-,UPI/100000000001/Food/zomato@hdfcbank/HDFC BANK LTD,350.0,0.0,9650.0
,2,02/12/2026,02/12/2026,-,NEFT-CITIN26000001-ACME LTD-SALARY,0.0,75000.0,84650.0
,3,15/12/2026,15/12/2026,-,VIN/RELIANCE FR/202612151000/0,1200.5,0.0,83449.5
,4,16/12/2026,16/12/2026,-,UPI/100000000004/Refund/rahul@okaxis,0.0,500.0,83949.5
Legends Used in Account Statement,,,,,,,,
1.,ATM,Cash withdrawal from ATM,,,,,,
"""),
    'Axis Bank': ('axis.csv', """Name :- A PERSON
Statement of Account No - 911010000000001 for the period (From : 01-12-2026 To : 17-12-2026)

Tran Date,CHQNO,PARTICULARS,DR,CR,BAL,SOL
01-12-2026,-,UPI/P2M/100000000001/ZOMATO,             350.00, ,            9650.00,1234
02-12-2026,-,NEFT/CITIN26000001/ACME LTD/SALARY, ,           75000.00,           84650.00,1234
15-12-2026,-,POS/RELIANCE FRESH/MUMBAI,            1200.50, ,           83449.50,1234
16-12-2026,-,UPI/P2A/100000000004/RAHUL, ,             500.00,           83949.50,1234

Unless the constituent notifies the bank immediately of any discrepancy it will be taken that the account is correct.
"""),
    'Kotak Mahindra Bank, one amount column': ('kotak.csv', """Account Statement,,,,,,,
Sl. No.,Transaction Date,Value Date,Description,Chq / Ref No.,Amount,Dr / Cr,Balance,Dr / Cr
1,01-12-2026,01-12-2026,UPI/ZOMATO/100000000001/Food,UPI-1,350.00,DR,"9,650.00",CR
2,02-12-2026,02-12-2026,NEFT ACME LTD SALARY,NEFTINW-1,"75,000.00",CR,"84,650.00",CR
3,15-12-2026,15-12-2026,PCD/0001/RELIANCE FRESH,3,"1,200.50",DR,"83,449.50",CR
4,16-12-2026,16-12-2026,Received from RAHUL,UPI-4,500.00,CR,"83,949.50",CR
Opening balance,,,,,"10,000.00",CR,,
Closing balance,,,,,"83,949.50",CR,,
"""),
    'Punjab National Bank': ('pnb.csv', """Txn No.,Txn Date,Description,Branch Name,Cheque No.,Dr Amount,Cr Amount,Balance,Remarks
S1,01/12/2026,UPI/DR/100000000001/ZOMATO,MAIN,,350.00,,"9,650.00 Cr.",
S2,02/12/2026,NEFT_IN:ACME LTD SALARY,MAIN,,,"75,000.00","84,650.00 Cr.",
S3,15/12/2026,POS RELIANCE FRESH,MAIN,,"1,200.50",,"83,449.50 Cr.",
S4,16/12/2026,UPI/CR/100000000004/RAHUL,MAIN,,,500.00,"83,949.50 Cr.",
"""),
    'Canara Bank': ('canara.csv', '''Canara Bank Statement
Txn Date,Value Date,Cheque No.,Description,Branch Code,Debit,Credit,Balance,
="01-12-2026 10:11:12",="01 Dec 2026",="",UPI/DR/100000000001/ZOMATO,33,"350.00","","9,650.00",
="02-12-2026 09:00:00",="02 Dec 2026",="",NEFT CR ACME LTD SALARY,33,"","75,000.00","84,650.00",
="15-12-2026 18:30:41",="15 Dec 2026",="",POS RELIANCE FRESH,33,"1,200.50","","83,449.50",
="16-12-2026 20:00:00",="16 Dec 2026",="",UPI/CR/100000000004/RAHUL,33,"","500.00","83,949.50",
'''),
    'Bank of Baroda': ('bob.csv', """TRAN DATE,VALUE DATE,NARRATION,CHQ.NO.,WITHDRAWAL(DR),DEPOSIT(CR),BALANCE(INR)
01/12/2026,01/12/2026,UPI/100000000001/ZOMATO,,350.00,,"9,650.00Cr"
02/12/2026,02/12/2026,NEFT-ACME LTD-SALARY,,,"75,000.00","84,650.00Cr"
15/12/2026,15/12/2026,POS/RELIANCE FRESH,,"1,200.50",,"83,449.50Cr"
16/12/2026,16/12/2026,UPI/100000000004/RAHUL,,,500.00,"83,949.50Cr"
"""),
    'Union Bank of India': ('union.csv', """Date,Remarks,Tran Id-1,UTR Number,Instr. ID,Withdrawals,Deposits,Balance
01/12/2026,UPIAR/100000000001/DR/ZOMATO,S1,,,350.00,,9650.00
02/12/2026,NEFT:ACME LTD SALARY,S2,CITIN1,,,75000.00,84650.00
15/12/2026,POS:RELIANCE FRESH,S3,,,1200.50,,83449.50
16/12/2026,UPIAB/100000000004/CR/RAHUL,S4,,,,500.00,83949.50
"""),
    'IDFC FIRST Bank': ('idfc.csv', """Transaction Date,Value Date,Particulars,Cheque No.,Debit,Credit,Balance
01-Dec-2026,01-Dec-2026,UPI/MOB/100000000001/ZOMATO,,350.00,,"9,650.00"
02-Dec-2026,02-Dec-2026,NEFT/ACME LTD/SALARY,,,"75,000.00","84,650.00"
15-Dec-2026,15-Dec-2026,POS/RELIANCE FRESH,,"1,200.50",,"83,449.50"
16-Dec-2026,16-Dec-2026,UPI/MOB/100000000004/RAHUL,,,500.00,"83,949.50"
Total,,,,"1,550.50","75,500.00",
"""),
    'IndusInd Bank': ('indusind.csv', """Bank Reference,Value Date,Transaction Date & Time,Type,Description,Debit,Credit,Available Balance
'S1,01-Dec-2026,01-Dec-2026 10:11:12,Transfer Debit,UPI/100000000001/DR/ZOMATO,350.00,-,9650.00
'S2,02-Dec-2026,02-Dec-2026 09:00:00,Transfer Credit,NEFT ACME LTD SALARY,-,75000.00,84650.00
'S3,15-Dec-2026,15-Dec-2026 18:30:41,Transfer Debit,POS RELIANCE FRESH,1200.50,-,83449.50
'S4,16-Dec-2026,16-Dec-2026 20:00:00,Transfer Credit,UPI/100000000004/CR/RAHUL,-,500.00,83949.50
"""),
    'Paytm': ('paytm.csv', """Date,Time,Transaction Details,Other Transaction Details (UPI ID or A/c No),Your Account,Amount,UPI Ref No.,Order ID,Remarks,Tags,Comment
01/12/2026,10:11:12,Paid to Zomato,zomato@paytm,State Bank Of India - 11,-350.00,100000000001,,,#Food,
02/12/2026,09:00:00,Received from Acme Ltd,acme@ybl,State Bank Of India - 11,"+75,000.00",100000000002,,,#Money Received,
15/12/2026,18:30:41,Paid to Reliance Fresh,rel@paytm,State Bank Of India - 11,"-1,200.50",100000000003,,,#Groceries,
16/12/2026,20:00:00,Received from Rahul,rahul@ybl,State Bank Of India - 11,+500.00,100000000004,,,#Money Received,
"""),
}
CARDS = {
    'HDFC Bank credit card': ('hdfc_card.csv', """HDFC BANK~|~Credit Card Statement
Card No:~|~4160 21XX XXXX 0001

Transaction type~|~Primary / Addon Customer Name~|~DATE~|~Description~|~AMT~|~Debit / Credit~|~Base NeuCoins*
Domestic~|~A PERSON~|~01/12/2026 10:11:12~|~ZOMATO ONLINE~|~350.00~|~~|~3
Domestic~|~A PERSON~|~02/12/2026 09:00:00~|~CREDIT CARD PAYMENT RECEIVED~|~5,000.00~|~Cr~|~
Domestic~|~A PERSON~|~15/12/2026 18:30:41~|~RELIANCE FRESH~|~1,200.50~|~~|~12
"""),
    'ICICI Bank credit card': ('icici_card.csv', '''"Accountno:","0000000000000001"
"Customer Name:","A PERSON"
"Transaction Details:"
"Date","Sr.No.","Transaction Details","Reward Point Header","Intl.Amount","Amount(in Rs)","BillingAmountSign"
"4160XXXXXXXX0001"
"01/12/2026","10000000001","ZOMATO LIMITED IN","7","0","350.00",""
"02/12/2026","10000000002","BBPS Payment received","0","0","5000.00","CR"
"15/12/2026","10000000003","RELIANCE FRESH MUMBAI IN","24","0","1200.50",""
'''),
    'SBI Card': ('sbi_card.csv', """Date,Transaction Details,Amount (Rs.),Type
01 Dec 26,ZOMATO GURGAON IN,350.00,D
02 Dec 26,PAYMENT RECEIVED 000PP0000001,"5,000.00",C
15 Dec 26,RELIANCE FRESH MUMBAI IN,"1,200.50",D
"""),
    'Axis Bank credit card': ('axis_card.csv', """Credit Card Statement,,,,
Date,Transaction Details,,Amount (INR),Debit/Credit
01 Dec '26,"ZOMATO,GURGAON",,₹ 350.00,Debit
02 Dec '26,MB PAYMENT,,"₹ 5,000.00",Credit
15 Dec '26,"RELIANCE FRESH,MUMBAI",,"₹ 1,200.50",Debit
** End of Statement **,,,,
"""),
}


def read(file_name, text):
    return understood(read_sheets(io.BytesIO(text.strip('\n').encode()), file_name))


def understood(sheets):
    """What the import makes of a file: (day, money, which way) of each transaction, and what it could not read."""
    found, errors = [], []
    for sheet in sheets:
        layout = detect_layout(sheet)
        if layout is None:
            continue
        rows = parse_rows(sheet, layout, detect_day_first(date_cells(sheet, layout)))
        assign_directions(rows)
        found += [(r.date, r.amount, r.direction) for r in rows if not r.error]
        errors += [(r.number, r.error) for r in rows if r.error]
    return found, errors


class BankLayoutTests(SimpleTestCase):
    maxDiff = None

    def test_every_bank_reads_as_the_same_story(self):
        for bank, (file_name, text) in BANKS.items():
            with self.subTest(bank):
                self.assertEqual(read(file_name, text), (STORY, []))

    def test_every_card_reads_as_the_same_story(self):
        for card, (file_name, text) in CARDS.items():
            with self.subTest(card):
                self.assertEqual(read(file_name, text), (CARD_STORY, []))

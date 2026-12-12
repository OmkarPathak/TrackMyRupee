import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import openpyxl
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from expenses.models import Account, Expense, JournalEntry


class UploadViewTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='testuser', password='password')
        self.client = Client()
        self.client.login(username='testuser', password='password')
        self.user.profile.has_seen_tutorial = True
        self.user.profile.save()
        self.account = Account.objects.create(
            user=self.user,
            name='Primary Account',
            account_type='BANK',
            balance=10000,
            currency='₹',
        )

    def create_excel_file(self, data):
        wb = openpyxl.Workbook()
        ws = wb.active
        for row in data:
            ws.append(row)
        file_io = io.BytesIO()
        wb.save(file_io)
        file_io.seek(0)
        return file_io

    def create_csv_file(self, data, encoding='utf-8'):
        file_io = io.BytesIO()
        content = io.StringIO()
        writer = csv.writer(content)
        for row in data:
            writer.writerow(row)
        file_io.write(content.getvalue().encode(encoding))
        file_io.seek(0)
        return file_io

    @patch('expenses.views.predict_category_ai')
    def test_excel_upload_robust_headers_success(self, mock_ai):
        mock_ai.return_value = 'Food'
        # Non-standard headers: 'Txn Date', 'Details', 'Spent'
        data = [
            ['Txn Date', 'Details', 'Spent', 'Notes'],
            ['2025-01-01', 'Lunch', 100, 'Test'],
            ['2025-01-02', 'Bus', 200, 'Test'],
        ]
        excel_file = self.create_excel_file(data)
        excel_file.name = 'test.xlsx'
        
        response = self.client.post(reverse('upload'), {
            'account': self.account.id,
            'currency': '₹',
            'file': excel_file
        })
        
        self.assertEqual(response.status_code, 200)
        self.assertIn('results', response.context)
        results = response.context['results']
        self.assertEqual(results['created_count'], 2, f"Results: {results}")
        self.assertEqual(Expense.objects.count(), 2)
        self.assertTrue(all(e.account_id == self.account.id for e in Expense.objects.all()))
        # Category prioritization check (none in file, should use AI)
        self.assertEqual(Expense.objects.first().category, 'Food')

    @patch('expenses.fx.get_exchange_rate', return_value=Decimal('84.0'))
    @patch('expenses.models.get_exchange_rate', return_value=Decimal('84.0'))
    @patch('expenses.views.predict_category_ai')
    def test_csv_upload_robust_headers_and_auto_categorize(self, mock_ai, mock_rate_models, mock_rate_fx):
        mock_ai.return_value = 'Transport'
        # Headers: 'Dated', 'Narration', 'Value' (No category column)
        data = [
            ['Dated', 'Narration', 'Value'],
            ['2026-12-15', 'Uber Ride', 350.50],
            ['2026-02-10', 'Train Ticket', 1200],
        ]
        csv_file = self.create_csv_file(data)
        csv_file.name = 'test.csv'
        
        response = self.client.post(reverse('upload'), {
            'account': self.account.id,
            'currency': '$',
            'file': csv_file
        })
        
        self.assertEqual(response.status_code, 200)
        self.assertIn('results', response.context)
        results = response.context['results']
        self.assertEqual(results['created_count'], 2, f"Results: {results}")
        self.assertEqual(Expense.objects.filter(currency='$', account=self.account).count(), 2)
        self.assertEqual(Expense.objects.get(description='Uber Ride').category, 'Transport')
        self.assertEqual(Expense.objects.get(description='Uber Ride').date, date(2026, 12, 15))

    @override_settings(LEDGER_WRITE_ENABLED=True, LEDGER_ENFORCE_BALANCED_WRITE=True)
    @patch('expenses.views.predict_category_ai')
    def test_upload_posts_ledger_when_account_present(self, mock_ai):
        mock_ai.return_value = 'Food'
        data = [
            ['Date', 'Amount', 'Description'],
            ['2025-01-01', 500, 'Ledger-linked import'],
        ]
        csv_file = self.create_csv_file(data)
        csv_file.name = 'test.csv'

        response = self.client.post(reverse('upload'), {
            'account': self.account.id,
            'currency': '₹',
            'file': csv_file,
        })

        self.assertEqual(response.status_code, 200)
        expense = Expense.objects.get(description='Ledger-linked import')
        self.assertEqual(expense.account_id, self.account.id)
        self.assertEqual(JournalEntry.objects.filter(source_type='EXPENSE', source_id=expense.id).count(), 1)

    def test_upload_defaults_to_first_account_when_not_provided(self):
        data = [
            ['Date', 'Amount', 'Description'],
            ['2025-01-01', 500, 'Rent'],
        ]
        csv_file = self.create_csv_file(data)
        csv_file.name = 'test.csv'

        response = self.client.post(reverse('upload'), {'currency': '₹', 'file': csv_file})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Expense.objects.count(), 1)
        self.assertEqual(Expense.objects.first().account_id, self.account.id)

    def test_upload_shows_guidance_when_no_accounts_exist(self):
        self.account.delete()
        response = self.client.get(reverse('upload'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Create Account')

    def test_upload_deduplication(self):
        data = [
            ['Date', 'Amount', 'Description'],
            ['2025-01-01', 500, 'Rent'],
        ]
        csv_file = self.create_csv_file(data)
        csv_file.name = 'test.csv'
        
        # First upload
        self.client.post(reverse('upload'), {'account': self.account.id, 'currency': '₹', 'file': csv_file})
        self.assertEqual(Expense.objects.count(), 1)
        
        # Second upload (same file)
        csv_file.seek(0)
        response = self.client.post(reverse('upload'), {'account': self.account.id, 'currency': '₹', 'file': csv_file})
        
        self.assertIn('results', response.context)
        results = response.context['results']
        self.assertEqual(results['created_count'], 0)
        self.assertEqual(results['duplicate_count'], 1)
        self.assertEqual(Expense.objects.count(), 1)

    def test_upload_invalid_rows_and_errors(self):
        # One valid, one invalid date, one invalid amount
        data = [
            ['Date', 'Amount', 'Description'],
            ['2025-01-01', 100, 'Valid'],
            ['invalid-date', 200, 'Invalid Date'],
            ['2025-01-02', 'invalid-amount', 'Invalid Amount'],
        ]
        csv_file = self.create_csv_file(data)
        csv_file.name = 'test.csv'
        
        response = self.client.post(reverse('upload'), {
            'account': self.account.id,
            'currency': '₹',
            'file': csv_file
        })
        
        results = response.context['results']
        self.assertEqual(results['created_count'], 1)
        self.assertEqual(results['error_count'], 2)
        self.assertEqual(results['total_rows'], 3)
        self.assertEqual(len(results['errors']), 2)
        self.assertEqual(results['errors'][0]['row'], 3) # Row 1 is header, Row 2 is Valid, Row 3 is Invalid Date
        self.assertIn("Invalid date format", results['errors'][0]['reason'])

    def test_csv_encoding_handling(self):
        # Testing Latin-1 encoding
        data = [
            ['Date', 'Amount', 'Description'],
            ['2025-01-01', 100, 'Café'],
        ]
        csv_file = self.create_csv_file(data, encoding='latin-1')
        csv_file.name = 'test.csv'
        
        response = self.client.post(reverse('upload'), {
            'account': self.account.id,
            'currency': '₹',
            'file': csv_file
        })
        
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Expense.objects.count(), 1)
        self.assertEqual(Expense.objects.first().description, 'Café')

    def test_robust_header_discovery_deep_in_file(self):
        # Header starts at row 5
        data = [
            [],
            ['Some', 'Random', 'Text'],
            ['Metadata:', 'v1.0'],
            [],
            ['Date', 'Description', 'Amount'],
            ['2025-01-01', 'Found It', 50],
        ]
        excel_file = self.create_excel_file(data)
        excel_file.name = 'test.xlsx'
        
        response = self.client.post(reverse('upload'), {
            'account': self.account.id,
            'currency': '₹',
            'file': excel_file
        })
        
        self.assertEqual(Expense.objects.count(), 1)
        self.assertEqual(Expense.objects.first().description, 'Found It')

    def test_partial_date_defaults_to_current_year(self):
        recent = date.today() - timedelta(days=3)
        current_year = recent.year
        data = [
            ['Date', 'Description', 'Amount'],
            [recent.strftime('%d %b'), 'Partial Date', 50],
        ]
        csv_file = self.create_csv_file(data)
        csv_file.name = 'test.csv'
        
        self.client.post(reverse('upload'), {
            'account': self.account.id,
            'currency': '₹',
            'file': csv_file
        })
        
        self.assertEqual(Expense.objects.count(), 1)
        self.assertEqual(Expense.objects.first().date.year, current_year)

    def test_csv_upload_headerless(self):
        # Data like the user's screenshot: No headers
        data = [
            ['17/04/2026', '103', 'uber ride'],
            ['11/04/2026', '502', 'lunch at mcdonalds'],
        ]
        csv_file = self.create_csv_file(data)
        csv_file.name = 'expenses_today.csv'
        
        response = self.client.post(reverse('upload'), {
            'account': self.account.id,
            'currency': '₹',
            'file': csv_file
        })
        
        self.assertEqual(response.status_code, 200)
        results = response.context['results']
        self.assertEqual(results['created_count'], 2)
        self.assertEqual(Expense.objects.count(), 2)
        
        # Verify specific values
        uber = Expense.objects.get(description='uber ride')
        self.assertEqual(uber.amount, 103)
        self.assertEqual(uber.date, date(2026, 4, 17))

    def test_xls_html_format_and_column_mapping_safety(self):
        # HTML content simulating HDFC bank statement with .xls extension
        html_content = """
        <html>
        <body>
        <table>
            <tr>
                <td>Date</td>
                <td>Narration</td>
                <td>Chq./Ref.No.</td>
                <td>Value Dt</td>
                <td>Withdrawal Amt.</td>
                <td>Deposit Amt.</td>
                <td>Closing Balance</td>
            </tr>
            <tr>
                <td>01/04/26</td>
                <td>POS 512967XXXXXX6594</td>
                <td>0000609106590811</td>
                <td>01/04/26</td>
                <td>2439.79</td>
                <td></td>
                <td>80787.22</td>
            </tr>
            <tr>
                <td>27/04/26</td>
                <td>Salary</td>
                <td>0000001598202003</td>
                <td>27/04/26</td>
                <td></td>
                <td>114866</td>
                <td>146986.61</td>
            </tr>
        </table>
        </body>
        </html>
        """
        file_io = io.BytesIO(html_content.encode('utf-8'))
        file_io.name = 'statement.xls'

        from decimal import Decimal
        response = self.client.post(reverse('upload'), {
            'account': self.account.id,
            'currency': '₹',
            'file': file_io
        })

        self.assertEqual(response.status_code, 200)
        results = response.context['results']
        # The withdrawal row (first row) should be created
        # The deposit row (second row, salary) should be skipped silently (not counted as an error)
        self.assertEqual(results['created_count'], 1)
        self.assertEqual(results['error_count'], 0)
        expense = Expense.objects.get(description='POS 512967XXXXXX6594')
        self.assertEqual(expense.amount, Decimal('2439.79'))
        self.assertEqual(expense.date, date(2026, 4, 1))

    def test_upload_mixed_duplicates_and_identical_rows_in_one_file(self):
        # A row already in the database is skipped. Identical rows within ONE file are separate payments (two
        # teas the same day), so they are all kept.
        import hashlib
        raw_str = f"2025-01-01_100_₹_Existing Expense_Food"
        dedup_key = hashlib.md5(raw_str.encode('utf-8')).hexdigest()
        Expense.objects.create(
            user=self.user,
            date=date(2025, 1, 1),
            amount=Decimal('100.00'),
            description='Existing Expense',
            category='Food',
            currency='₹',
            account=self.account,
            client_dedup_key=dedup_key,
        )
        self.assertEqual(Expense.objects.count(), 1)

        data = [
            ['Date', 'Amount', 'Description', 'Category'],
            ['2025-01-01', 100, 'Existing Expense', 'Food'],      # Duplicates existing DB entry
            ['2025-01-02', 200, 'New Expense 1', 'Transport'],    # New valid row 1
            ['2025-01-03', 300, 'New Expense 2', 'Shopping'],     # New valid row 2
            ['2025-01-03', 300, 'New Expense 2', 'Shopping'],     # Duplicates previous row in same file
        ]
        csv_file = self.create_csv_file(data)
        csv_file.name = 'mixed.csv'

        response = self.client.post(reverse('upload'), {
            'account': self.account.id,
            'currency': '₹',
            'file': csv_file,
        })
        self.assertEqual(response.status_code, 200)
        results = response.context['results']
        self.assertEqual(results['created_count'], 3)
        self.assertEqual(results['duplicate_count'], 1)
        self.assertEqual(results['error_count'], 0)
        self.assertEqual(results['total_rows'], 4)
        self.assertEqual(Expense.objects.count(), 4)

    @override_settings(LEDGER_WRITE_ENABLED=False)
    def test_upload_50_rows_query_count_bulk_efficiency(self):
        data = [['Date', 'Amount', 'Description']]
        for i in range(50):
            data.append(['2025-01-01', f'{10 + i}', f'Coffee Shop {i}'])
        csv_file = self.create_csv_file(data)
        csv_file.name = 'bulk50.csv'

        # Warm up session and context processor caches so query count measures the upload transaction
        self.client.get(reverse('upload'))

        # Without batching and prefetching, 50 rows with no category column required 200+ queries.
        # With pre-fetching and bulk_create, it executes in only 12 queries, plus 6 to rebuild
        # global_badge_data (the upload saves the Account, which invalidates that cache).
        # (+1 query: the plan's monthly expense cap is counted once before the loop)
        # (+2 queries: the audit-log rows an import now writes, as a typed expense does, and one query that counts
        # the matching expenses already stored. +2 more for the import record that makes it listable and undoable:
        # created, then updated with the counts. +2 for the lookups that spot a possible duplicate or a transfer
        # between the person's own accounts: their other accounts, their transfers out (the stored expenses nearby
        # are one query that also yields the exact-match counts). +13 for the database-held import lock (clear a stale
        # one, take it, release it), looking for an unfinished import of the same file, and reading back what the
        # import has written so the counts are right however many attempts it took. Still constant however many
        # rows the file has.)
        # (The 50 rows go in with one INSERT, or several where the database caps the bound parameters of one statement
        # as SQLite does (999): rows per statement = 999 // columns, so a new column on Expense can add a statement.
        # That is not a per-row cost, so it is worked out here rather than hard-coded.)
        from math import ceil

        from django.db import connection

        from expenses.models import Expense
        columns = [f for f in Expense._meta.concrete_fields if not f.primary_key]
        insert_statements = ceil(50 / connection.ops.bulk_batch_size(columns, range(50)))
        # (-1: the profile arrives with the person now, instead of a query of its own)
        with self.assertNumQueries(37 + insert_statements):
            response = self.client.post(reverse('upload'), {
                'account': self.account.id,
                'currency': '₹',
                'file': csv_file,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['results']['created_count'], 50)



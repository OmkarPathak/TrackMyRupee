"""The older Excel format (.xls, Excel 97 to 2003), which HDFC and ICICI among others still hand out.

The files in `files/` are real ones, saved by LibreOffice, with made-up people and numbers: the first two tell the story in
test_import_bank_layouts.py, ICICI's with true date and number cells; the locked ones need a password.
"""
import io
from pathlib import Path
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.utils import translation
from openpyxl import Workbook

from expenses.importing import parsing
from expenses.importing.parsing import ImportFileError, read_sheets
from expenses.models import Expense
from expenses.tests import crafted_books
from expenses.tests.test_import_audit import Base, D
from expenses.tests.test_import_bank_layouts import STORY, understood

FILES = Path(__file__).parent / 'files'


def old_excel(name, called=None):
    return SimpleUploadedFile(called or name, (FILES / name).read_bytes())


class ReadingTests(SimpleTestCase):
    maxDiff = None

    def test_both_banks_read_as_the_same_story(self):
        for name in ('hdfc.xls', 'icici.xls'):
            with self.subTest(name):
                self.assertEqual(understood(read_sheets(old_excel(name), name)), (STORY, []))

    def test_what_the_file_holds_counts_not_its_name(self):
        for name in ('statement.xlsx', 'statement.csv'):
            with self.subTest(name):
                self.assertEqual(understood(read_sheets(old_excel('hdfc.xls'), name)), (STORY, []))

    def test_a_long_number_keeps_its_digits(self):
        self.assertEqual(read_sheets(old_excel('hdfc.xls'), 'hdfc.xls')[0][-1][:4], [10000, None, 2, 2])

    def test_no_more_rows_are_read_than_the_limit_needs(self):
        self.assertEqual(len(read_sheets(old_excel('hdfc.xls'), 'hdfc.xls', max_rows=-20)[0]), 5)

    def test_a_locked_file_says_so_old_or_new(self):
        for name in ('locked.xls', 'locked.xlsx'):
            with self.subTest(name), self.assertRaisesMessage(ImportFileError, 'locked with a password'):
                read_sheets(old_excel(name), name)

    def test_a_damaged_file_is_refused_in_plain_words(self):
        whole = (FILES / 'hdfc.xls').read_bytes()
        for damaged in (whole[:8], whole[:600], whole[:3000], whole[:512] + b'\xff' * 4000):
            with self.subTest(len(damaged)), self.assertRaisesMessage(ImportFileError, 'This Excel file could not be read'):
                read_sheets(io.BytesIO(damaged), 'broken.xls')

    def test_the_messages_are_translated(self):
        for language in ('hi', 'mr'):
            with self.subTest(language), translation.override(language), self.assertRaises(ImportFileError) as caught:
                read_sheets(old_excel('locked.xls'), 'locked.xls')
            self.assertNotIn('locked', str(caught.exception))


class UploadTests(Base):
    def test_the_spending_is_imported_once(self):
        self.assertEqual(self.results(old_excel('hdfc.xls'))['created_count'], 2)
        self.assertEqual(sorted(Expense.objects.values_list('amount', flat=True)), [D('350.00'), D('1200.50')])
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.balance, D('8449.50'))
        self.assertEqual(self.results(old_excel('hdfc.xls'))['created_count'], 0)

    def test_a_locked_file_adds_nothing_and_says_why(self):
        response = self.upload(old_excel('locked.xls'))
        self.assertTrue(any('locked with a password' in m for m in self.messages(response)), self.messages(response))
        self.assertEqual(Expense.objects.count(), 0)


class SmallFileLongJobTests(SimpleTestCase):
    """A small file can be made to cost minutes. It is refused before the work starts, and no file is read for longer than a while."""
    REFUSED = 'too large or complicated to read'

    def refused(self, data, name):
        with self.assertRaisesMessage(ImportFileError, self.REFUSED):
            read_sheets(io.BytesIO(data), name)

    def test_one_sheet_listed_many_times(self):
        for kind in ('xls', 'xlsx'):
            with self.subTest(kind):
                book = getattr(crafted_books, kind)
                self.assertEqual(len(read_sheets(io.BytesIO(book(20, 1)), f'a.{kind}')[0]), 20)
                self.refused(book(20, parsing.MAX_SHEETS + 1), f'a.{kind}')
        self.refused(crafted_books.xlsx(20, 2), 'a.xlsx')           # (each listing is read in full, and never happens by itself)

    def test_a_workbook_with_a_sheet_a_month_is_read(self):
        book = Workbook()
        for n in range(24):
            (book.create_sheet(f'M{n}') if n else book.active).append(['Date', 'Amount', n])
        buffer = io.BytesIO()
        book.save(buffer)
        self.assertEqual(len(read_sheets(buffer, 'a.xlsx')), 24)

    def test_tables_inside_tables(self):
        row = '<tr><td>1</td><td>x</td></tr>'
        nested = lambda deep: (f'<table>{row}<tr><td>' * deep + '</td></tr></table>' * deep).encode()
        self.assertEqual(len(read_sheets(io.BytesIO(nested(3)), 'a.xls')), 3)
        self.assertEqual(len(read_sheets(io.BytesIO(f'<table>{row}</table>'.encode() * 50), 'a.xls')), 50)
        self.refused(nested(40), 'a.xls')
        self.refused(f'<table>{row}<tr><td>'.encode() * 40, 'a.xls')              # (never closed)

    def test_reading_stops_after_a_while(self):
        with mock.patch.object(parsing, 'READ_SECONDS', -1):
            self.refused(crafted_books.xls(20, 1), 'a.xls')
            self.refused(b'<table><tr><td>1</td></tr></table>', 'a.xls')

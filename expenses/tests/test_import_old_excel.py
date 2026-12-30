"""The older Excel format (.xls, Excel 97 to 2003), which HDFC and ICICI among others still hand out.

The files in `files/` are real ones, saved by LibreOffice, with made-up people and numbers: the first two tell the story in
test_import_bank_layouts.py, ICICI's with true date and number cells; the locked ones need a password.
"""
import io
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.utils import translation

from expenses.importing.parsing import ImportFileError, read_sheets
from expenses.models import Expense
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

"""Turning an uploaded file into plain rows: a list of sheets, each a list of rows of cell values.

Nothing here knows what a statement is. Layout detection and row meaning live in `layout` and `directions`.
"""
import csv
import io
import re
import time
from itertools import islice

import openpyxl
import xlrd
from openpyxl.reader.excel import ExcelReader
from django.utils.translation import gettext as _

MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
_ROW_SLACK = 25                         # rows read past the limit, so a file over it is noticed
MAX_SHEETS = 60                         # a sheet for each month of five years
MAX_NESTED_TABLES = 6                   # of a web page saved as .xls: a table inside a table inside...
READ_SECONDS = 15                       # a real file of the largest size takes a few
_DELIMITERS = [',', ';', '\t', '|']


class ImportFileError(ValueError):
    """A problem with the file itself, worded for the person who uploaded it."""


def _too_much():
    return ImportFileError(_(
        "This file is too large or complicated to read. Copy the sheet with your statement into a new file, save it as .xlsx or .csv, "
        "and try again."))


class _Clock:
    """A small file can be made to take minutes: reading stops when it has gone on for too long."""
    def __init__(self):
        self.until = time.monotonic() + READ_SECONDS

    def check(self):
        if time.monotonic() > self.until:
            raise _too_much()


def decode_bytes(content):
    """Text from a file's bytes. UTF-8 (with or without a BOM) first, then Windows-1252, which is what Excel
    writes on Windows; Latin-1 reads anything, so it is the last resort."""
    for encoding in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def sniff_delimiter(text):
    """The separator a CSV uses. Excel in some regions writes semicolons, and some banks use tabs or pipes."""
    lines = [line for line in text.splitlines()[:30] if line.strip()]
    best, best_score = ',', 0
    for delimiter in _DELIMITERS:
        counts = [line.count(delimiter) for line in lines]
        counts = [c for c in counts if c]
        if not counts:
            continue
        # How many lines have it, weighted by how steady the count is
        modal = max(set(counts), key=counts.count)
        score = counts.count(modal) * (1 + min(modal, 5))
        if score > best_score:
            best, best_score = delimiter, score
    return best


_TEXT_FORMULA = re.compile(r'^\s*="(.*)"\s*$')        # ="01-12-2026": how some banks (Canara) stop Excel from changing a cell


def _csv_rows(text, max_rows):
    delimiter = sniff_delimiter(text)
    if text.count('~|~') > 1:                           # HDFC's card statements separate with three characters
        text, delimiter = text.replace('~|~', '|'), '|'
    rows = list(islice(csv.reader(io.StringIO(text), delimiter=delimiter), max_rows + _ROW_SLACK))
    if '="' in text:
        rows = [[_TEXT_FORMULA.sub(r'\1', cell) for cell in row] for row in rows]
    return rows


def _html_table_rows(text):
    from bs4 import BeautifulSoup
    # A cell is read again for every table around it, so tables inside each other multiply the work
    depth = deepest = 0
    for tag in re.finditer(r'<(/?)table\b', text, re.IGNORECASE):
        depth = max(depth - 1, 0) if tag[1] else depth + 1
        deepest = max(deepest, depth)
    if deepest > MAX_NESTED_TABLES:
        raise _too_much()
    clock = _Clock()
    sheets = []
    for table in BeautifulSoup(text, 'html.parser').find_all('table'):
        rows = []
        for tr in table.find_all('tr'):
            clock.check()
            cells = [td.get_text(strip=True) for td in tr.find_all(['td', 'th'])]
            if any(cells):
                rows.append(cells)
        if rows:
            sheets.append(rows)
    return sheets


_OLD_EXCEL = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'       # how an .xls from Excel 97 to 2003 begins, and also a new .xlsx that has a password


def _old_excel_value(cell, datemode):
    """A cell of an old .xls as openpyxl would give it: whole numbers without ".0", dates as dates."""
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            when = xlrd.xldate_as_datetime(cell.value, datemode)
        except (ValueError, OverflowError):
            return cell.value
        return when.time() if 0 <= cell.value < 1 else when
    if cell.ctype == xlrd.XL_CELL_NUMBER:
        return int(cell.value) if cell.value.is_integer() else cell.value
    return cell.value if cell.ctype == xlrd.XL_CELL_TEXT else None


def _old_excel_sheets(content, max_rows):
    """The sheets of an Excel 97-2003 file, which is what several Indian banks still hand out."""
    locked = 'EncryptedPackage'.encode('utf-16-le') in content
    if not locked:
        try:
            # ragged_rows: a row holds only the cells it has, so a small file cannot claim an enormous table
            workbook = xlrd.open_workbook(file_contents=content, on_demand=True, ragged_rows=True, logfile=io.StringIO())
            # (the same sheet listed again and again makes a small file a long job)
            if workbook.nsheets > MAX_SHEETS:
                raise _too_much()
            clock, sheets = _Clock(), []
            for number in range(workbook.nsheets):
                clock.check()
                sheet = workbook.sheet_by_index(number)
                rows = [[_old_excel_value(cell, workbook.datemode) for cell in sheet.row(r)]
                        for r in range(min(sheet.nrows, max_rows + _ROW_SLACK))]
                workbook.unload_sheet(number)
                if rows:
                    sheets.append(rows)
            return sheets
        except ImportFileError:
            raise
        except Exception as error:          # (a damaged file fails in many ways inside xlrd)
            locked = 'encrypted' in str(error).lower()
    if locked:
        raise ImportFileError(_(
            "This file is locked with a password. Open it in Excel, Google Sheets or LibreOffice, save a copy without the "
            "password, and upload that copy."))
    raise ImportFileError(_(
        "This Excel file could not be read. Open it in Excel, Google Sheets or LibreOffice, save it as .xlsx or .csv, "
        "and try again."))


def _check_listed_sheets(uploaded_file):
    """Refuse an .xlsx that lists very many sheets, or one sheet more than once: openpyxl reads each listing in full."""
    reader = ExcelReader(uploaded_file, data_only=True)
    reader.read_manifest()
    reader.read_workbook()
    parts = [rel.target for _sheet, rel in reader.parser.find_sheets()]
    if len(parts) > MAX_SHEETS or len(set(parts)) < len(parts):
        raise _too_much()
    uploaded_file.seek(0)


def read_sheets(uploaded_file, file_name, max_rows=MAX_IMPORT_ROWS):
    """All the sheets of a spreadsheet or CSV as lists of rows. Raises ImportFileError for a file that cannot be read."""
    name = (file_name or '').lower()
    uploaded_file.seek(0)
    start = uploaded_file.read(len(_OLD_EXCEL))
    uploaded_file.seek(0)
    if start == _OLD_EXCEL:                             # (by what it holds, not by its name)
        return _old_excel_sheets(uploaded_file.read(), max_rows)
    if name.endswith('.csv'):
        text = decode_bytes(uploaded_file.read())
        rows = _csv_rows(text, max_rows) if text else []
        return [rows] if rows else []

    try:
        _check_listed_sheets(uploaded_file)
        workbook = openpyxl.load_workbook(uploaded_file, data_only=True)
        sheets = []
        for sheet in workbook.worksheets:
            rows = list(islice(sheet.iter_rows(values_only=True), max_rows + _ROW_SLACK))
            if rows:
                sheets.append(rows)
        return sheets
    except ImportFileError:
        raise
    except Exception:
        # Some banks save an HTML table or a CSV as ".xls"
        uploaded_file.seek(0)
        text = decode_bytes(uploaded_file.read())
        sheets = []
        if text:
            if '<table' in text.lower() or '<html' in text.lower():
                try:
                    sheets = _html_table_rows(text)
                except ImportFileError:
                    raise
                except Exception as error:
                    raise ImportFileError(_("Failed to parse XLS as HTML table: ") + str(error))
            else:
                try:
                    rows = _csv_rows(text, max_rows)
                except Exception as error:
                    raise ImportFileError(_("Failed to parse XLS as CSV: ") + str(error))
                sheets = [rows] if rows else []
        if not sheets:
            raise ImportFileError(_(
                "This Excel file could not be read. Open it in Excel, Google Sheets or LibreOffice, save it as .xlsx or .csv, "
                "and try again."))
        return sheets

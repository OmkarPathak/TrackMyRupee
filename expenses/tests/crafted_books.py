"""Small workbooks that list one sheet many times, each listing costing the reader a whole sheet of work."""
import io
import re
import struct
import zipfile

from openpyxl import Workbook


def xlsx(rows, listed):
    book = Workbook()
    for n in range(rows):
        book.active.append([n, 'x', 'y', 1.5])
    plain, out = io.BytesIO(), io.BytesIO()
    book.save(plain)
    with zipfile.ZipFile(plain) as source, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as target:
        for part in source.infolist():
            data = source.read(part)
            if part.filename == 'xl/workbook.xml':
                one = re.search(rb'<sheets>(.*?)</sheets>', data, re.S)[1]
                data = data.replace(one, b''.join(
                    re.sub(rb'sheetId="\d+"', b'sheetId="%d"' % (n + 1), re.sub(rb' name="[^"]*"', b' name="S%d"' % n, one)) for n in range(listed)))
            target.writestr(part.filename, data)
    return out.getvalue()


def _record(kind, data=b''):
    return struct.pack('<HH', kind, len(data)) + data


def xls(rows, listed):
    """An Excel 97 file, written by hand: a stream of records inside an OLE container."""
    begins, ends = struct.pack('<HHHHII', 0x600, 5, 0x1000, 1997, 0, 0x600), _record(0x0A)
    names = [f'S{n}'.encode() for n in range(listed)]
    first = len(_record(0x809, begins)) + sum(4 + 8 + len(name) for name in names) + len(ends)
    stream = _record(0x809, begins)
    for name in names:
        stream += _record(0x85, struct.pack('<IBBBB', first, 0, 0, len(name), 0) + name)
    stream += ends + _record(0x809, struct.pack('<HHHHII', 0x600, 0x10, 0x1000, 1997, 0, 0x600))
    stream += b''.join(_record(0x203, struct.pack('<HHHd', n, 0, 0, n)) for n in range(rows)) + ends
    stream = stream.ljust(max(4096, -(-len(stream) // 512) * 512), b'\0')
    blocks = len(stream) // 512
    table = 1
    while table * 128 < table + 1 + blocks:
        table += 1
    chain = [0xFFFFFFFD] * table + [0xFFFFFFFE] + [table + 1 + n + 1 for n in range(blocks - 1)] + [0xFFFFFFFE]
    chain += [0xFFFFFFFF] * (table * 128 - len(chain))

    def entry(name, kind, child, start, size):
        text = (name + '\0').encode('utf-16-le')
        return (text.ljust(64, b'\0') + struct.pack('<HBBIII', len(text), kind, 1, 0xFFFFFFFF, 0xFFFFFFFF, child) + b'\0' * 36
                + struct.pack('<III', start, size, 0))
    folder = (entry('Root Entry', 5, 1, 0xFFFFFFFE, 0) + entry('Workbook', 2, 0xFFFFFFFF, table + 1, len(stream))).ljust(512, b'\0')
    header = (b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\0' * 16 + struct.pack('<HHHHH', 0x3E, 3, 0xFFFE, 9, 6) + b'\0' * 6
              + struct.pack('<IIIIIIIII', 0, table, table, 0, 4096, 0xFFFFFFFE, 0, 0xFFFFFFFE, 0)
              + struct.pack('<109I', *(list(range(table)) + [0xFFFFFFFF] * (109 - table))))
    return header + struct.pack(f'<{len(chain)}I', *chain) + folder + stream

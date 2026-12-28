"""Every page shows the current TrackMyRupee icon: the icons are declared in one include, and nothing else declares them."""
import re
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

TEMPLATES = Path(settings.BASE_DIR) / 'templates'
INCLUDE = 'components/head_icons.html'
ICON_LINK = re.compile(r'rel=["\'](?:shortcut icon|icon|apple-touch-icon|mask-icon)["\']')
NOT_PAGES = ('emails', 'email', 'account/email')        # mail clients ignore <link> icons


class OneIconIncludeTests(TestCase):
    def test_only_the_include_declares_icons(self):
        stray = [str(p.relative_to(TEMPLATES)) for p in TEMPLATES.rglob('*.html')
                 if p.relative_to(TEMPLATES).as_posix() != INCLUDE and ICON_LINK.search(p.read_text())]
        self.assertEqual(stray, [], 'declare icons only in components/head_icons.html')

    def test_every_page_head_includes_it(self):
        missing = []
        for path in TEMPLATES.rglob('*.html'):
            name = path.relative_to(TEMPLATES).as_posix()
            if name.startswith(NOT_PAGES) or name == INCLUDE:
                continue
            text = path.read_text()
            if re.search(r'<head[\s>]', text) and INCLUDE not in text:
                missing.append(name)
        self.assertEqual(missing, [], 'a full page without the icon include')

    def test_the_icon_files_are_the_current_green_logo(self):
        svg = (Path(settings.BASE_DIR) / 'static' / 'icon.svg').read_text()
        self.assertIn('#0F7657', svg)
        self.assertEqual(re.findall(r'#[0-9A-Fa-f]{6}', svg), ['#0F7657'])      # one brand colour, nothing blue left over


def corner_alpha(png_bytes):
    """The transparency of the top-left pixel of a PNG (8-bit RGBA): 0 means a see-through, rounded corner."""
    import struct
    import zlib
    pos, idat, kind = 8, b'', None
    while pos < len(png_bytes):
        length, chunk = struct.unpack('>I4s', png_bytes[pos:pos + 8])
        body = png_bytes[pos + 8:pos + 8 + length]
        if chunk == b'IHDR':
            kind = struct.unpack('>IIBB', body[:10])[3]
        elif chunk == b'IDAT':
            idat += body
        pos += 12 + length
    assert kind == 6, 'the icon must be RGBA so its corners can be see-through'
    return zlib.decompress(idat)[4]


class CornerTests(TestCase):
    """A tab icon with white corners looks like a square sticker on a dark tab bar."""
    def test_the_tab_icons_have_rounded_see_through_corners(self):
        static = Path(settings.BASE_DIR) / 'static'
        self.assertEqual(corner_alpha((static / 'icon.png').read_bytes()), 0)

    def test_every_image_inside_favicon_ico_has_a_see_through_corner(self):
        import struct
        data = (Path(settings.BASE_DIR) / 'static' / 'favicon.ico').read_bytes()
        count = struct.unpack('<H', data[4:6])[0]
        self.assertGreaterEqual(count, 3)
        for i in range(count):
            size, offset = struct.unpack('<II', data[6 + 16 * i + 8:6 + 16 * i + 16])
            self.assertLess(corner_alpha(data[offset:offset + size]), 64, f'image {i}')     # (a small icon's corner pixel is only partly covered)


class PagesTests(TestCase):
    def test_a_public_page_and_the_login_page_link_the_versioned_favicon(self):
        for name in ('account_login', 'offline'):
            html = self.client.get(reverse(name)).content.decode()
            self.assertIn('favicon.ico?v=', html, name)
            self.assertIn('icon.svg', html, name)

    def test_favicon_ico_is_a_real_icon_not_a_redirect(self):
        response = self.client.get('/favicon.ico')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'image/x-icon')
        data = b''.join(response.streaming_content)
        self.assertEqual(data[:4], b'\x00\x00\x01\x00')                        # the ICO file header
        self.assertIn('max-age', response['Cache-Control'])

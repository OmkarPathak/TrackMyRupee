"""An announcement's picture must load on the live site, where DEBUG is off."""
import shutil
import tempfile
from pathlib import Path

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings

from expenses.models import Announcement

PICTURE = b'\x89PNG\r\n\x1a\n' + b'0' * 32


@override_settings(DEBUG=False, SECURE_SSL_REDIRECT=False)
class AnnouncementPictureTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)

    def test_an_uploaded_picture_is_served_to_a_visitor_who_is_not_signed_in(self):
        announcement = Announcement(title='News', body='b')
        announcement.image.save('news.png', ContentFile(PICTURE))
        response = self.client.get(announcement.image.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'image/png')
        self.assertEqual(b''.join(response.streaming_content), PICTURE)

    def test_nothing_else_among_the_uploads_is_served(self):
        root = Path(self.media)
        (root / 'announcements').mkdir()
        (root / 'announcements' / 'notes.txt').write_text('private')
        (root / 'statement.png').write_bytes(PICTURE)
        for address in ('/media/statement.png', '/media/announcements/notes.txt', '/media/announcements/',
                        '/media/announcements/missing.png'):
            self.assertEqual(self.client.get(address).status_code, 404, address)
        # climbing out of the directory is refused outright by Django's safe_join
        self.assertEqual(self.client.get('/media/announcements/%2e%2e/statement.png').status_code, 400)

    def test_it_cannot_be_posted_to(self):
        self.assertEqual(self.client.post('/media/announcements/news.png').status_code, 405)

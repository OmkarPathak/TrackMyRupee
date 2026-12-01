from django.core.files import File
from django.core.management.base import BaseCommand, CommandError

from expenses.models import Announcement

TITLE = 'Meet the Simple dashboard'
BODY = (
    'Less to look at, more of what matters.\n\n'
    '- **Simple** shows what is safe to spend today, what is coming up, your latest transactions and a link to everything else.\n'
    '- **Detailed** is the dashboard you know, with every chart and breakdown.\n\n'
    'You stay on Detailed until you choose. Switch any time in **Settings → Profile → Dashboard**.'
)
CTA_TEXT = 'Choose my dashboard'
CTA_LINK = '/settings/profile/#dashboard-view-setting'


class Command(BaseCommand):
    help = (
        'Create the announcement about the Simple and the Detailed dashboard. By default it is made hidden (a draft with '
        '"Show modal" off): check it in the admin, add the picture, then tick "Show modal" when you want people to see it. '
        'With --publish it is shown at once to everyone who was around before today (never to someone in their first day: '
        'they choose their dashboard in the first-time setup). It sends no push or email. Safe to run again: it does '
        'nothing if the announcement exists.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--publish', action='store_true', help='Show it as a pop-up at once (default: hidden).')
        parser.add_argument('--image', help='A picture (png, jpg, gif or webp) to show above the text.')

    def handle(self, *args, **options):
        existing = Announcement.objects.filter(title=TITLE).first()
        if existing:
            state = 'shown as a pop-up' if existing.show_modal else 'hidden (Show modal is off)'
            self.stdout.write(f'Already there (id {existing.pk}), {state}. Nothing changed.')
            return
        announcement = Announcement(
            title=TITLE, body=BODY, audience='ALL', status='DRAFT', show_modal=bool(options['publish']),
            send_push=False, send_email=False, cta_text=CTA_TEXT, cta_link=CTA_LINK,
        )
        image_path = options.get('image')
        if image_path:
            try:
                handle = open(image_path, 'rb')
            except OSError as error:
                raise CommandError(f'Cannot read the picture: {error}')
            with handle:
                announcement.image.save(image_path.rsplit('/', 1)[-1], File(handle), save=False)
        announcement.full_clean()
        announcement.save()
        if options['publish']:
            self.stdout.write(self.style.SUCCESS(f'Created and shown (id {announcement.pk}).'))
        else:
            self.stdout.write(self.style.SUCCESS(
                f'Created, hidden (id {announcement.pk}). In the admin, check it and tick "Show modal" when you are ready.'))

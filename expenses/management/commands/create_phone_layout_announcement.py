from django.core.management.base import BaseCommand
from django.urls import reverse

from expenses.models import Announcement

TITLE = 'A cleaner look on your phone'
BODY = (
    'Your money lists are now easier to read on a phone.\n\n'
    '- **Calmer lists** on Transactions, Expenses, Income, Transfers, Big purchases, Subscriptions and each account.\n'
    '- **Tap any entry** to see its details, the exact amount and what you can do with it.\n'
    '- **Search, filter and sort** from the top of the page.'
)
CTA_TEXT = 'See my transactions'


class Command(BaseCommand):
    help = (
        'Create the announcement about the new phone layout of the lists. By default it is made hidden (a draft with '
        '"Show modal" off): check it in the admin, then tick "Show modal" when you want people to see it. With --publish '
        'it is shown at once to everyone who was around before today (never to someone in their first day). It sends no '
        'push or email. Safe to run again: it does nothing if the announcement exists.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--publish', action='store_true', help='Show it as a pop-up at once (default: hidden).')

    def handle(self, *args, **options):
        existing = Announcement.objects.filter(title=TITLE).first()
        if existing:
            state = 'shown as a pop-up' if existing.show_modal else 'hidden (Show modal is off)'
            self.stdout.write(f'Already there (id {existing.pk}), {state}. Nothing changed.')
            return
        announcement = Announcement(
            title=TITLE, body=BODY, audience='ALL', status='DRAFT', show_modal=bool(options['publish']),
            send_push=False, send_email=False, cta_text=CTA_TEXT, cta_link=reverse('all-transactions'),
        )
        announcement.full_clean()
        announcement.save()
        if options['publish']:
            self.stdout.write(self.style.SUCCESS(f'Created and shown (id {announcement.pk}).'))
        else:
            self.stdout.write(self.style.SUCCESS(
                f'Created, hidden (id {announcement.pk}). In the admin, check it and tick "Show modal" when you are ready.'))

import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives
from django.core.management.base import BaseCommand
from django.db.models import F
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.utils import timezone
from webpush import send_user_notification
from webpush.models import PushInformation

from blog.templatetags.blog_extras import markdown as render_markdown
from expenses.context_processors import global_badge_data_cache_key
from expenses.models import Announcement, AnnouncementDelivery, Notification
from expenses.utils import markdown_to_plain_text

logger = logging.getLogger(__name__)

DAYS_IN_NOTIFICATIONS = 30
TRIES = 3               # a message that fails is tried again the next times this runs, this many times in all


def add_to_notifications(announcement, users, text, site_url):
    """One quiet entry each, below what needs the person: the title, the first line and the button. It has no ``kind``, so the
    nightly command never pushes it (this command does that, if asked to) and it does not use up the day's one push."""
    last_day = timezone.localdate(announcement.expires_at or timezone.now() + timedelta(days=DAYS_IN_NOTIFICATIONS))
    slug, link = f'announcement-{announcement.pk}', announcement.cta_link
    if link.startswith(site_url + '/'):
        link = link[len(site_url):]
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), '')
    told = set(Notification.objects.filter(slug=slug).values_list('user_id', flat=True))
    new = [Notification(user=user, slug=slug, title=announcement.title, message=first_line, link=link, expires_on=last_day,
                        metadata={'icon': 'bi-stars', 'button': announcement.cta_text})
           for user in users if user.pk not in told]
    Notification.objects.bulk_create(new, batch_size=500)
    cache.delete_many([global_badge_data_cache_key(note.user_id) for note in new])       # the number on the bell
    return len(new)


def deliver(row, way, send):
    """Send it if nobody else has. ``way`` is 'push' or 'email'. True if it went."""
    rows, now = AnnouncementDelivery.objects.filter(pk=row.pk), timezone.now()
    if not rows.filter(**{f'{way}_at': None, f'{way}_tries__lt': TRIES}).update(**{f'{way}_at': now}):
        return False
    try:
        if send():
            return True
        problem = 'it was not accepted'
    except Exception as error:
        problem = error
    rows.filter(**{f'{way}_at': now}).update(**{f'{way}_at': None, f'{way}_tries': F(f'{way}_tries') + 1})
    logger.warning("Announcement %s: the %s to user %s failed: %s", row.announcement_id, way, row.user_id, problem)
    return False


class Command(BaseCommand):
    help = 'Broadcasts queued feature announcements via WebPush and Email based on audience filter'

    def handle(self, *args, **kwargs):
        queued_announcements = list(Announcement.objects.filter(status__in=['QUEUED', 'SENDING']))
        if not queued_announcements:
            self.stdout.write("No queued announcements to send.")
            return

        site_url = getattr(settings, 'SITE_URL', 'https://trackmyrupee.com').rstrip('/')
        icon_path = static('img/pwa-icon-512.png')
        absolute_icon_url = f"{site_url}{icon_path}"

        # Pre-fetch WebPush subscription presence to avoid N+1 queries
        subscribed_user_ids = set(PushInformation.objects.values_list('user_id', flat=True))

        for announcement in queued_announcements:
            # It is sent when everyone has been: a run that stops half-way is taken up by the next one, and each person is claimed
            # just before they are sent anything, so that neither that nor two runs at once sends somebody the same twice
            Announcement.objects.filter(pk=announcement.pk, status='QUEUED').update(status='SENDING', sent_at=timezone.now())
            announcement.refresh_from_db()
            if announcement.status != 'SENDING':
                continue
            self.stdout.write(f"Processing announcement: '{announcement.title}' (Audience: {announcement.audience})...")

            # Resolve target users based on audience
            users_qs = User.objects.filter(is_active=True).exclude(username='demo').select_related('profile')
            if announcement.sent_at:            # (not people who joined while it was being sent)
                users_qs = users_qs.filter(date_joined__lte=announcement.sent_at)

            if announcement.audience == 'PAID':
                target_users = [u for u in users_qs if hasattr(u, 'profile') and u.profile.active_tier in ['PLUS', 'PRO']]
            elif announcement.audience == 'FREE':
                target_users = [u for u in users_qs if hasattr(u, 'profile') and u.profile.active_tier == 'FREE']
            else:  # ALL
                target_users = list(users_qs)

            body_html = render_markdown(announcement.body)
            body_plain = markdown_to_plain_text(announcement.body)
            hosted_image_url = f"{site_url}{announcement.image.url}" if announcement.image else None

            if announcement.show_in_notifications:
                added = add_to_notifications(announcement, target_users, body_plain, site_url)
                self.stdout.write(f'Added to the Notifications of {added} users.')

            push_count = 0
            email_count = 0

            wants_push = lambda user: announcement.send_push and user.id in subscribed_user_ids
            wants_email = lambda user: bool(announcement.send_email and user.email)
            to_reach = [user for user in target_users if wants_push(user) or wants_email(user)]
            AnnouncementDelivery.objects.bulk_create([AnnouncementDelivery(announcement=announcement, user=user) for user in to_reach],
                                                     batch_size=500, ignore_conflicts=True)
            rows = {row.user_id: row for row in announcement.deliveries.all()}

            for user in to_reach:
                row = rows.get(user.pk)
                if row is None:             # (their account was deleted meanwhile)
                    continue
                # 1. Send WebPush if enabled and user is subscribed
                if wants_push(user) and row.push_at is None and row.push_tries < TRIES:
                    push_payload = {
                        "head": announcement.title,
                        "body": body_plain,
                        "icon": absolute_icon_url,
                        "url": announcement.cta_link or f"{site_url}/",
                    }
                    if hosted_image_url:
                        push_payload["image"] = hosted_image_url

                    push_count += deliver(row, 'push', lambda: send_user_notification(user=user, payload=push_payload, ttl=3600) or True)

                # 2. Send Email if enabled and user has valid email
                if wants_email(user) and row.email_at is None and row.email_tries < TRIES:
                    context = {
                        'user': user,
                        'announcement': announcement,
                        'subject': announcement.title,
                        'body_html': body_html,
                        'image_url': hosted_image_url,
                    }

                    html_message = render_to_string('email/announcement.html', context)
                    plain_text = f"{announcement.title}\n\nHi {user.username},\n\n{body_plain}\n\nVisit: {announcement.cta_link or site_url}"

                    msg = EmailMultiAlternatives(subject=announcement.title, body=plain_text,
                                                 from_email=settings.DEFAULT_FROM_EMAIL, to=[user.email])
                    msg.attach_alternative(html_message, "text/html")
                    email_count += deliver(row, 'email', msg.send)

            # What failed and may be tried again keeps it open
            rows = {row.user_id: row for row in announcement.deliveries.all()}
            failed = {way: [row for user in to_reach if wanted(user) and (row := rows.get(user.pk)) and getattr(row, f'{way}_at') is None]
                      for way, wanted in (('push', wants_push), ('email', wants_email))}
            to_try = sum(getattr(row, f'{way}_tries') < TRIES for way, some in failed.items() for row in some)
            given_up = sum(len(some) for some in failed.values()) - to_try
            Announcement.objects.filter(pk=announcement.pk).update(status='SENDING' if to_try else 'SENT')
            if to_try:
                self.stdout.write(self.style.WARNING(f"{to_try} messages failed and are tried again the next time this runs."))
            if given_up:
                logger.error("Announcement %s: %s messages could not be sent after %s tries", announcement.pk, given_up, TRIES)
                self.stdout.write(self.style.ERROR(f"{given_up} messages could not be sent after {TRIES} tries."))

            self.stdout.write(
                self.style.SUCCESS(
                    f"Finished announcement '{announcement.title}': Sent {push_count} pushes, {email_count} emails to {len(target_users)} users."
                )
            )

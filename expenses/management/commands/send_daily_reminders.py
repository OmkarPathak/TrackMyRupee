
import logging

from django.conf import settings
from django.core.management.base import BaseCommand
from django.templatetags.static import static
from django.utils import timezone, translation
from webpush import send_user_notification
from webpush.models import PushInformation

from expenses import day_log
from expenses.models import Expense, NothingSpentDay, UserProfile

logger = logging.getLogger(__name__)

class Command(BaseCommand):
    help = 'Sends the 9 pm reminder to people whose day is still blank (what it says is in expenses/day_log.py)'

    def handle(self, *args, **kwargs):
        today = timezone.localdate()
        self.stdout.write(f"Starting daily reminder run for {today}...")

        # Get all profiles with daily_reminder enabled
        profiles = UserProfile.objects.filter(daily_reminder=True).exclude(user__username='demo').select_related('user')

        # Nobody who has already logged an expense today, or said they spent nothing, needs reminding
        expenses = Expense.objects.filter(date=today).order_by().values_list('user_id')
        filled_today = {row[0] for row in expenses.union(NothingSpentDay.objects.filter(date=today).values_list('user_id'))}

        # Pre-fetch push notification subscriptions once to avoid N+1 queries
        subscribed_user_ids = set(PushInformation.objects.values_list('user_id', flat=True))

        sent_count = 0
        no_subscription_count = 0
        left_alone_count = 0

        # Base URL for media assets
        site_url = getattr(settings, 'SITE_URL', 'https://trackmyrupee.com').rstrip('/')
        absolute_icon_url = f"{site_url}{static('img/pwa-icon-512.png')}"

        for profile in profiles:
            user = profile.user
            if user.id in filled_today:
                continue
            if user.id not in subscribed_user_ids:
                no_subscription_count += 1
                continue

            # One person's trouble must not stop the reminders of everyone after them
            try:
                with translation.override(profile.language or 'en'):
                    payload = day_log.reminder(user, today)
                if payload is None:
                    left_alone_count += 1
                    continue
                send_user_notification(user=user, payload={**payload, 'icon': absolute_icon_url}, ttl=3600)
                sent_count += 1
            except Exception as e:
                self.stdout.write(self.style.WARNING(f"Failed to send Push to {user.username}: {e}"))

        self.stdout.write(self.style.SUCCESS(
            f"Daily reminders sent: {sent_count}, No Subscription: {no_subscription_count}, Left alone: {left_alone_count}"))

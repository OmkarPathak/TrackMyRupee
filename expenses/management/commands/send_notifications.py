
from datetime import timedelta
from urllib.parse import quote
from decimal import Decimal

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.core.management.base import BaseCommand, no_translations
from django.db.models import Q, Sum
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.utils import timezone
from webpush import send_user_notification
from webpush.models import PushInformation

from expenses.budgets import budget_status, bulk_current_spend, has_limit, normalize_category, percent_used
from expenses.goal_progress import milestone_reached
from expenses.templatetags.digit_filters import money_exact
from expenses.models import (
    Account,
    Category,
    Expense,
    Notification,
    RecurringTransaction,
    SavingsGoal,
    UserProfile,
)
from finance_tracker.plans import PLAN_DETAILS, get_limit


MILESTONE_LABELS = {100: "Goal Completed!", 90: "Almost There!", 50: "Halfway Mark!"}


class Command(BaseCommand):
    help = 'Sends optimized notifications (Recurring, Milestones, High Spending) with deduplication'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.current_user_notifications = []
        self.sent_notifications_by_user = {}
        self.users_with_push = set()
        self.active_recurring_by_user = {}
        self.active_cc_accounts_by_user = {}
        self.active_goals_by_user = {}
        self.expense_sums = {}
        self.today = timezone.localdate()
        self.budget_key_by_user = {}
        self.calendar_key = self.today.replace(day=1)

    @no_translations     # a job has no person's language: what it writes must not depend on what ran before it
    def handle(self, *args, **kwargs):
        self.today = timezone.localdate()
        self.stdout.write(f"Starting notification run for {self.today}...")

        # Family emergency sheets whose delay ran out with no answer (the owner is told once)
        from expenses.family import emergency
        emergency.notify_due_releases()
        emergency.notify_expiring_access()
        
        # --- Pre-fetch all necessary data to avoid N+1 queries ---
        
        # 1. Pre-fetch savings goals: the ones still open, plus any that were reached recently, so the
        #    "Goal Completed" alert is still sent now that a reached goal is flagged completed.
        self.active_goals_by_user = {}
        recently_reached = timezone.now() - timedelta(days=30)
        for goal in SavingsGoal.objects.filter(Q(is_completed=False) | Q(updated_at__gte=recently_reached)):
            self.active_goals_by_user.setdefault(goal.user_id, []).append(goal)
            
        # 2. Pre-fetch Active Recurring Transactions
        self.active_recurring_by_user = {}
        for rt in RecurringTransaction.objects.filter(is_active=True).select_related('physical_asset'):
            self.active_recurring_by_user.setdefault(rt.user_id, []).append(rt)
            
        # 3. Pre-fetch this month's effective limits (all users, one query) and every user's categories
        #    (in id order: the plan lock budgets the first N of them, same as the Budget page)
        #    (each user's budget month: the calendar month, or the salary cycle they are in)
        from expenses.budget_cycle import current_groups, month_key
        from expenses.budget_resolver import bulk_effective_limits_by_name
        self.limits_by_user_name = {}
        self.budget_key_by_user = {}      # users with a salary day; everyone else is in the calendar month
        limits_of_month = {}
        for group in current_groups(self.today):
            wanted = None if group['user_ids'] is None else set(group['user_ids'])
            skip = set(group.get('except_ids') or ())
            if group['key'] not in limits_of_month:
                limits_of_month[group['key']] = bulk_effective_limits_by_name(group['key'])
            for (uid, name), limit in limits_of_month[group['key']].items():
                if has_limit(limit) and (uid in wanted if wanted is not None else uid not in skip):
                    self.limits_by_user_name[(uid, name)] = limit
            for uid in wanted or ():
                self.budget_key_by_user[uid] = group['key']
        self.calendar_key = month_key(self.today)
        limited_users = {uid for uid, _ in self.limits_by_user_name}
        self.categories_by_user = {}
        for cat in Category.objects.filter(user_id__in=limited_users).only('id', 'user_id', 'name').order_by('id'):
            self.categories_by_user.setdefault(cat.user_id, []).append(cat)
            
        # 4. Pre-fetch this month's spend per user and category for budget checking
        #    (same attribution rules as the Budget page: expenses + budget-counted capital events,
        #    category names matched case-insensitively)
        self.expense_sums = bulk_current_spend(self.today)

        # 5. Pre-fetch sent notifications for deduplication
        self.sent_notifications_by_user = {}
        for n in Notification.objects.filter(
            created_at__year=self.today.year,
            created_at__month=self.today.month
        ).values('user_id', 'slug'):
            self.sent_notifications_by_user.setdefault(n['user_id'], set()).add(n['slug'])
        #    A budget alert is named after the budget month, and a salary cycle can start in the month before it.
        for n in Notification.objects.filter(slug__startswith='budget-', created_at__gte=timezone.now() - timedelta(days=45)).values('user_id', 'slug'):
            self.sent_notifications_by_user.setdefault(n['user_id'], set()).add(n['slug'])
        #    A milestone is announced once ever (its slug has no month in it), not once a month.
        for n in Notification.objects.filter(slug__startswith='milestone-').values('user_id', 'slug'):
            self.sent_notifications_by_user.setdefault(n['user_id'], set()).add(n['slug'])
            
        # 6. Pre-fetch Push Information presence
        self.users_with_push = set(PushInformation.objects.values_list('user_id', flat=True))

        # 7. Pre-fetch Active Revolving Credit Accounts with Billing Day
        self.active_cc_accounts_by_user = {}
        for acc in Account.objects.filter(is_active=True, credit_card_billing_day__isnull=False).select_related('user'):
            self.active_cc_accounts_by_user.setdefault(acc.user_id, []).append(acc)

        users = UserProfile.objects.exclude(user__username='demo').select_related('user')

        
        for profile in users:
            user = profile.user
            self.stdout.write(f"Processing notifications for {user.username}...")
            
            self.current_user_notifications = []
            
            # 1. Check for Upcoming Recurring Transactions (Income, Expense, Transfer)
            self._process_recurring_reminders(user)

            # 1b. Check for Credit Card Billing Date Reminders
            self._process_credit_card_reminders(user)
            
            # 2. Check for AI Insights: High Spending
            self._process_budget_alerts(user)
            
            # 3. Check for AI Insights: Milestones
            self._process_milestone_alerts(user)
            
            # 4. Check for Subscription Expiries
            self._process_subscription_reminders(profile)

            # 5. Send Consolidated Email
            if self.current_user_notifications:
                self._send_consolidated_email(user, self.current_user_notifications)
            
        # 6. Cleanup Old Notifications
        self._cleanup_old_notifications()
        
        self.stdout.write(self.style.SUCCESS("Notification run complete!"))

    def _is_recently_sent(self, user, slug):
        """Deduplication logic: check if this slug was sent in the current calendar month."""
        user_sent_slugs = self.sent_notifications_by_user.get(user.id, set())
        return slug in user_sent_slugs

    def _create_notification(self, user, title, message, n_type, slug=None, link=None, metadata=None, related_transaction=None):
        """Helper to create UI and Push notification if not recently sent."""
        if slug and self._is_recently_sent(user, slug):
            return False

        # 1. Create UI Notification
        Notification.objects.create(
            user=user,
            title=title,
            message=message,
            notification_type=n_type,
            slug=slug,
            link=link,
            metadata=metadata,
            related_transaction=related_transaction
        )
        
        # 2. Send Push Notification (WebPush)
        if user.id in self.users_with_push:
            site_url = getattr(settings, 'SITE_URL', 'https://trackmyrupee.com').rstrip('/')
            icon_path = static('img/pwa-icon-512.png')
            absolute_icon_url = f"{site_url}{icon_path}"
            
            payload = {
                "head": title,
                "body": message,
                "icon": absolute_icon_url, 
                "url": f"{site_url}{link}" if link else f"{site_url}/notifications/"
            }
            try:
                send_user_notification(user=user, payload=payload, ttl=1000)
            except Exception as e:
                self.stdout.write(self.style.WARNING(f"Failed to send Push to {user}: {e}"))
            
        # 3. Queue for Email Consolidation
        self.current_user_notifications.append({
            'title': title,
            'message': message,
            'type': n_type,
            'link': link or "/notifications/"
        })
        return True

    def _send_consolidated_email(self, user, notifications):
        """Sends a single consolidated HTML email only if the user tier allows it."""
        if not user.email:
            return

        profile = user.profile
        tier = profile.active_tier
        if not PLAN_DETAILS.get(tier, {}).get('limits', {}).get('email_notifications', False):
            self.stdout.write(f"Skipping email for {user.username} ({tier.capitalize()} Tier)")
            return

        subject = notifications[0]['title'] if len(notifications) == 1 else "Your Daily Financial Digest"
        
        # Prepare context for the template
        context = {
            'user': user,
            'notifications': notifications,
            'today': self.today,
            'currency_symbol': profile.currency,
            'base_url': settings.SITE_URL if hasattr(settings, 'SITE_URL') else "https://trackmyrupee.com"
        }

        html_content = render_to_string('email/recurring_reminder.html', context)
        text_content = "\n\n".join([f"{n['title']}: {n['message']}" for n in notifications])

        try:
            msg = EmailMultiAlternatives(
                subject=subject,
                body=text_content,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[user.email]
            )
            msg.attach_alternative(html_content, "text/html")
            msg.send()
            self.stdout.write(self.style.SUCCESS(f"Sent consolidated email to {user.email} ({len(notifications)} alerts)"))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Failed to send Email to {user.email}: {e}"))

    def _process_recurring_reminders(self, user):
        """Notifies about upcoming recurring transactions (Income, Expense, Transfer) in 3 days."""
        reminder_days = 3
        due_date = self.today + timedelta(days=reminder_days)
        
        # Enforce Tier Limits for reminders
        profile = user.profile
        limit = get_limit(profile.active_tier, 'recurring_transactions')
        
        recurring = self.active_recurring_by_user.get(user.id, [])
        # Sort by created_at to be consistent with model-level locking logic
        recurring.sort(key=lambda x: (x.created_at or timezone.now(), x.id))
        
        if limit != -1:
            recurring = recurring[:limit]
            
        for rt in recurring:
            next_due = rt.next_due_date
            if next_due == due_date:
                slug = f"recurring-{rt.id}-{next_due.year}-{next_due.month}"
                if rt.transaction_type == 'INSURANCE_PREMIUM':
                    policy_name = rt.physical_asset.name if rt.physical_asset else rt.description
                    title = f"Upcoming Insurance Premium: {policy_name}"
                    message = f"Your {rt.get_frequency_display().lower()} insurance premium of {money_exact(rt.amount, rt.currency)} for {policy_name} is due on {next_due.strftime('%b %d')}."
                    linked_acc = rt.physical_asset.linked_accounts.first() if rt.physical_asset else None
                    link = f"/accounts/{linked_acc.uuid}/" if linked_acc else "/accounts/list/"
                else:
                    title = f"Upcoming {rt.get_transaction_type_display()}: {rt.description}"
                    message = f"Your {rt.get_frequency_display().lower()} {rt.get_transaction_type_display().lower()} of {money_exact(rt.amount, rt.currency)} is due on {next_due.strftime('%b %d')}."
                    
                    # Dynamic Link based on type
                    link = "/expenses/" if rt.transaction_type == 'EXPENSE' else "/income/list/"
                    if rt.transaction_type == 'TRANSFER': link = "/transfers/"
                
                self._create_notification(
                    user, title, message, 'RECURRING', 
                    slug=slug, link=link, related_transaction=rt
                )

    def _process_credit_card_reminders(self, user):
        """Notifies about upcoming credit card / revolving credit billing dates in 3 days."""
        reminder_days = 3
        due_date = self.today + timedelta(days=reminder_days)

        cc_accounts = self.active_cc_accounts_by_user.get(user.id, [])
        for account in cc_accounts:
            next_billing = account.next_billing_date
            if next_billing == due_date:
                slug = f"billing-{account.id}-{next_billing.year}-{next_billing.month}"
                title = f"Upcoming Credit Card Bill: {account.name}"
                message = f"The billing date for {account.name} is in 3 days ({next_billing.strftime('%b %d')})."
                link = f"/accounts/{account.uuid}/"
                self._create_notification(
                    user, title, message, 'RECURRING',
                    slug=slug, link=link
                )

    def _process_budget_alerts(self, user):
        """Notifies when a category reaches its warning level or goes over its limit (see budgets.py)."""
        profile = user.profile
        limit_count = get_limit(profile.active_tier, 'budget_categories')
        
        categories = self.categories_by_user.get(user.id, [])     # already in id order
        if limit_count != -1:
            categories = categories[:limit_count]                 # plan lock, as on the Budget page
            
        budget_key = self.budget_key_by_user.get(user.id, self.calendar_key)
        for cat in categories:
            limit = self.limits_by_user_name.get((user.id, normalize_category(cat.name)))
            if limit is None:
                continue
            spent = self.expense_sums.get((user.id, normalize_category(cat.name)), 0)
            status = budget_status(spent, limit)

            if status == 'over':
                slug = f"budget-exceeded-{cat.id}-{budget_key.year}-{budget_key.month}"
                title = f"Budget Exceeded: {cat.name}"
                message = f"You have exceeded your budget for {cat.name}. Total spent: {money_exact(spent, user.profile.currency)} (Limit: {money_exact(limit, user.profile.currency)})"
                link = f"/expenses/?category={quote(cat.name, safe='')}"
                self._create_notification(user, title, message, 'ANALYTICS', slug=slug, link=link)
            elif status == 'limit':
                slug = f"budget-warning-{cat.id}-{budget_key.year}-{budget_key.month}"
                title = f"Budget Alert: {cat.name}"
                message = f"You have used {percent_used(spent, limit):.0f}% of your budget for {cat.name}. Total spent: {money_exact(spent, user.profile.currency)} (Limit: {money_exact(limit, user.profile.currency)})"
                link = f"/expenses/?category={quote(cat.name, safe='')}"
                self._create_notification(user, title, message, 'ANALYTICS', slug=slug, link=link)

    def _process_milestone_alerts(self, user):
        """Notifies about savings goal milestones (50, 90, 100)."""
        profile = user.profile
        limit_count = get_limit(profile.active_tier, 'savings_goals')
        
        goals = self.active_goals_by_user.get(user.id, [])
        # Sort to match locking logic
        goals.sort(key=lambda x: (x.created_at or timezone.now(), x.id))
        
        if limit_count != -1:
            goals = goals[:limit_count]
            
        for goal in goals:
            pct = goal.progress_percentage
            
            threshold = milestone_reached(pct)
            if threshold is None:
                continue
            label = MILESTONE_LABELS[threshold]
            slug = f"milestone-{goal.id}-{threshold}"
            title = f"Milestone: {goal.name}"
            message = f"{label} You've reached {pct}% of your goal for {goal.name}!"
            link = f"/goals/{goal.id}/"
            # The highest threshold reached is the one announced. If it is a duplicate, nothing more is said for THIS goal.
            self._create_notification(user, title, message, 'MILESTONE', slug=slug, link=link)

    def _process_subscription_reminders(self, profile):
        """Notifies about upcoming plan expiries (2 days prior). Only for plans that really end:
        a recurring subscription renews itself, so it gets no expiry warning."""
        if profile.tier in ['PLUS', 'PRO'] and not profile.is_lifetime and profile.subscription_end_date:
            expiry_target = self.today + timedelta(days=2)
            if profile.subscription_end_date.date() == expiry_target and not profile.expiry_reminder_sent:
                if profile.pays_by_subscription:
                    return
                title = "Subscription Expiring Soon"
                message = f"Your {profile.get_tier_display()} plan ends in 2 days ({profile.subscription_end_date.strftime('%b %d')})."
                link = "/pricing/"
                if self._create_notification(profile.user, title, message, 'SYSTEM', link=link):
                    profile.expiry_reminder_sent = True
                    profile.save(update_fields=['expiry_reminder_sent'])

    def _cleanup_old_notifications(self):
        """Cleanup notifications older than 90 days. Milestones are kept (at most three per goal): their
        slug is what stops them being announced again."""
        cutoff_date = timezone.now() - timedelta(days=90)
        deleted_count, _ = Notification.objects.filter(created_at__lt=cutoff_date).exclude(
            notification_type='MILESTONE'
        ).delete()
        if deleted_count > 0:
            self.stdout.write(self.style.SUCCESS(f"Cleaned up {deleted_count} old notifications"))

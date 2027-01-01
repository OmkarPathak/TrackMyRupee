
import logging
from datetime import datetime, time, timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives
from django.core.management.base import BaseCommand
from django.db.models import Count, Exists, OuterRef, Q
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from webpush import send_user_notification
from webpush.models import PushInformation

from expenses import alerts, occasions
from expenses.analytics.facts import ExpenseRow
from expenses.budgets import bulk_current_spend, has_limit, normalize_category
from expenses.context_processors import global_badge_data_cache_key
from expenses.goal_progress import milestone_reached
from expenses.insights.context import revolving_codes
from expenses.ledger_read_service import LedgerReadService
from expenses.models import (
    Account,
    Category,
    Expense,
    Loan,
    LoanRepayment,
    Notification,
    RecurringTransaction,
    SavingsGoal,
    UserProfile,
)
from expenses.insights.gating import plan_of, rule_allowed
from expenses.insights.types import Plan
from expenses.plan_locks import Waiting, open_loans
from finance_tracker.plans import PLAN_DETAILS, get_limit, insight_tier

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = ("Finds what is worth telling each person (the rules and the words are in expenses/alerts.py), saves it for the bell, sends "
            "at most one push a day and one morning email. Run it in the daytime: nothing is pushed between 9 pm and 8 am.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.current_user_notifications = []
        self.sent_notifications_by_user = {}
        self.users_with_push = set()
        self.active_recurring_by_user = {}
        self.active_cc_accounts_by_user = {}
        self.active_goals_by_user = {}
        self.expense_sums = {}
        self.balances = {}
        self.account_names = {}
        self.expense_rows_by_user = {}
        self.postings_by_user = {}
        self.deposits_by_user = {}
        self.loans_by_user = {}
        self.open_alerts = {}             # {(user id, slug): the unread alert that is already there}
        self.current_slugs = set()
        self.pushed_today = set()
        self.spent_last_month = set()     # people with an expense in the month before
        self.accounts_held = {}           # {user id: how many accounts are in use}
        self.calendar_range = None
        self.budget_range_by_user = {}
        self.today = timezone.localdate()
        self.budget_key_by_user = {}
        self.calendar_key = self.today.replace(day=1)

    def handle(self, *args, **kwargs):
        self.today = timezone.localdate()
        self.stdout.write(f"Starting notification run for {self.today}...")

        # Subscriptions that could not be cancelled when they had to be
        from expenses.subscription_gateway import retry_stops
        retry_stops()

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
        for rt in RecurringTransaction.objects.filter(is_active=True).select_related(
                'physical_asset', 'account', 'from_account', 'to_account', 'loan', 'user__profile'):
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
                self.budget_range_by_user[uid] = (group['start'], group['end'])
            if wanted is None:
                self.calendar_range = (group['start'], group['end'])
        self.calendar_key = month_key(self.today)
        limited_users = {uid for uid, _name in self.limits_by_user_name}
        self.categories_by_user = {}
        for cat in Category.objects.filter(user_id__in=limited_users).only('id', 'user_id', 'name').order_by('id'):
            self.categories_by_user.setdefault(cat.user_id, []).append(cat)
            
        # 4. Pre-fetch this month's spend per user and category for budget checking
        #    (same attribution rules as the Budget page: expenses + budget-counted capital events,
        #    category names matched case-insensitively)
        self.expense_sums = bulk_current_spend(self.today)

        # 5. Pre-fetch sent notifications for deduplication
        self.sent_notifications_by_user = {}
        #    (each slug says which month, budget month or day it is about, so 45 days cover all of them)
        for uid, slug, metadata in Notification.objects.filter(
                created_at__gte=timezone.now() - timedelta(days=45), slug__isnull=False).values_list('user_id', 'slug', 'metadata'):
            sent = self.sent_notifications_by_user.setdefault(uid, set())
            sent.add(slug)
            if isinstance(metadata, dict):
                sent.update(metadata.get('covers') or ())
        #    A milestone is announced once ever (its slug has no month in it), not once a month.
        for n in Notification.objects.filter(slug__startswith='milestone-').values('user_id', 'slug'):
            self.sent_notifications_by_user.setdefault(n['user_id'], set()).add(n['slug'])
            
        # 6. Pre-fetch Push Information presence
        self.users_with_push = set(PushInformation.objects.values_list('user_id', flat=True))

        # 7. Pre-fetch cards and other revolving credit with a billing or a due day
        self.active_cc_accounts_by_user = {}
        for acc in Account.objects.filter(is_active=True, account_type__in=revolving_codes()).filter(
                Q(credit_card_billing_day__isnull=False) | Q(credit_card_due_day__isnull=False)).order_by('id'):
            self.active_cc_accounts_by_user.setdefault(acc.user_id, []).append(acc)

        # 8. The rest of what the alerts look at
        self._load_for_alerts()

        users = UserProfile.objects.exclude(user__username='demo').select_related('user')

        
        for profile in users:
            user = profile.user
            self.stdout.write(f"Processing notifications for {user.username}...")
            
            self.current_user_notifications = []
            self.current_slugs = set()

            # One person's trouble must not stop the alerts of everyone after them
            try:
                with translation.override(profile.language or 'en'):
                    self._process_user(user, profile)
            except Exception:
                logger.exception("Alerts failed for user %s", user.id)
                self.stdout.write(self.style.ERROR(f"Alerts failed for {user.username}"))

        # What assistants added and was deleted since (see connector/audit.py)
        from connector.audit import purge
        purge()

        # 6. Cleanup Old Notifications
        self._cleanup_old_notifications()

        self.stdout.write(self.style.SUCCESS("Notification run complete!"))

    def _process_user(self, user, profile):
        self._process_short_accounts(user)
        self._process_recurring_reminders(user)
        self._process_paused_schedules(user)
        self._process_credit_card_reminders(user)
        self._process_emis(user)
        self._process_budget_alerts(user)
        self._process_things_to_check(user)
        self._process_deposits(user)
        self._process_milestone_alerts(user)
        self._process_subscription_reminders(profile)
        self._process_occasions(user, profile)
        self._settle(user)
        if self.current_user_notifications:
            self._send_consolidated_email(user, self.current_user_notifications)
        self._push(user, profile)

    def _is_recently_sent(self, user, slug):
        """Whether this was already said (or was part of an alert that said it)."""
        user_sent_slugs = self.sent_notifications_by_user.get(user.id, set())
        return slug in user_sent_slugs

    def _said(self, user):
        """Told already, and no longer open (an open one is brought up to date with today's figures)."""
        return lambda slug: self._is_recently_sent(user, slug) and (user.id, slug) not in self.open_alerts

    def _load_for_alerts(self):
        """Everybody's figures for the alerts, in a handful of queries however many people there are."""
        today = self.today
        accounts = {}
        for schedules in self.active_recurring_by_user.values():
            accounts.update(alerts.paying_accounts(schedules))
        for held in self.active_cc_accounts_by_user.values():
            accounts.update({card.id: card for card in held})
        self.balances = LedgerReadService.get_account_balances(list(accounts.values())) if accounts else {}

        for pk, uid, day, category, amount, account_id, account_name, made, text, batch in Expense.objects.filter(
                date__gte=today - timedelta(days=alerts.DUPLICATE_DAYS), date__lte=today).order_by('date', 'id').values_list(
                'id', 'user_id', 'date', 'category', 'base_amount', 'account_id', 'account__name', 'created_at', 'description', 'import_batch_id'):
            text = text.decode('utf-8', 'replace') if isinstance(text, bytes) else (text or '')
            self.expense_rows_by_user.setdefault(uid, []).append(
                ExpenseRow(pk, day, category or '', amount or 0, account_id, made, text, batch is not None))
            self.account_names[account_id] = account_name or ''

        suffix = ' (Recurring)'
        for uid, text, day, amount, currency in Expense.objects.filter(
                date__gte=today - timedelta(days=alerts.PRICE_DAYS), date__lte=today, description__endswith=suffix).order_by(
                'date', 'id').values_list('user_id', 'description', 'date', 'amount', 'currency'):
            text = text.decode('utf-8', 'replace') if isinstance(text, bytes) else text
            self.postings_by_user.setdefault(uid, {})[text[:-len(suffix)]] = (day, amount, currency)

        for account in Account.objects.filter(is_active=True, deposit_closed_date__isnull=True, deposit_maturity_date__gte=today,
                                              deposit_maturity_date__lte=today + timedelta(days=alerts.MATURITY_DAYS)).order_by('id'):
            self.deposits_by_user.setdefault(account.user_id, []).append(account)

        # EMIs recorded by hand: no schedule adds them, and the last one is about a month old
        scheduled = RecurringTransaction.objects.filter(loan=OuterRef('pk'), transaction_type='LOAN', is_active=True)
        by_hand = {loan.id: loan for loan in Loan.objects.filter(is_active=True, repayment_type='EMI').filter(~Exists(scheduled))}
        latest = {}
        for repayment in LoanRepayment.active.filter(loan_id__in=list(by_hand), date__gte=today - timedelta(days=40),
                                                     pre_emi_period_end__isnull=True).order_by('date', 'id'):
            latest[repayment.loan_id] = repayment
        for loan_id, repayment in latest.items():
            loan = by_hand[loan_id]
            self.loans_by_user.setdefault(loan.user_id, []).append((loan, repayment))

        for note in Notification.objects.filter(is_read=False, slug__isnull=False).exclude(kind=''):
            self.open_alerts[(note.user_id, note.slug)] = note
        # For the monthly looks, only on the days they are said
        first = today.replace(day=1)
        if occasions.SPEND_FROM <= today.day < occasions.SPEND_FROM + occasions.WINDOW:
            self.spent_last_month = set(Expense.objects.filter(
                date__gte=(first - timedelta(days=1)).replace(day=1), date__lt=first).order_by().values_list('user_id', flat=True).distinct())
        if occasions.NETWORTH_FROM <= today.day < occasions.NETWORTH_FROM + occasions.WINDOW:
            self.accounts_held = dict(Account.objects.filter(is_active=True).order_by().values_list('user_id').annotate(n=Count('id')))
        if occasions.festivals_missing(today):
            logger.warning("No festival dates for next year yet: add them to FESTIVALS in expenses/occasions.py")

        midnight = timezone.make_aware(datetime.combine(today, time.min))
        self.pushed_today = set(Notification.objects.filter(pushed_at__gte=midnight).values_list('user_id', flat=True))

    def _deliver(self, user, found):
        """Save the alerts not said before. One that is still open is brought up to date instead of being repeated."""
        chosen = alerts.prefs(user.profile)
        for alert in found:
            self.current_slugs.add(alert.slug)
            if not alerts.wanted(alert.kind, chosen):
                continue
            there = self.open_alerts.get((user.id, alert.slug))
            if there is not None:
                if (there.title, there.message, there.link) != (alert.title, alert.message, alert.link):
                    there.title, there.message, there.link, there.metadata = alert.title, alert.message, alert.link, alert.metadata
                    there.save(update_fields=['title', 'message', 'link', 'metadata'])
                continue
            if self._is_recently_sent(user, alert.slug):
                continue
            Notification.objects.create(
                user=user, title=alert.title[:255], message=alert.message, notification_type=alert.type, slug=alert.slug, link=alert.link,
                metadata=alert.metadata, related_transaction=alert.related, kind=alert.kind, needs_you=alert.needs_you,
                expires_on=alert.expires)
            self.sent_notifications_by_user.setdefault(user.id, set()).update((alert.slug, *alert.covers))
            if alert.kind in alerts.GREETINGS + alerts.LOOKS:
                continue                    # in the app and on the phone, not in the morning email
            self.current_user_notifications.append(
                {'title': alert.title, 'message': alert.message, 'type': alert.type, 'link': alert.link or "/notifications/",
                 'label': alerts.group_label(alert.kind)})

    def _settle(self, user):
        """An alert that asked for something, and is no longer true (the money was moved, the bill paid), is put away."""
        done = [note.pk for (uid, slug), note in self.open_alerts.items()
                if uid == user.id and slug not in self.current_slugs
                and (note.needs_you and note.kind in alerts.SETTLES or slug.startswith('budget-warning-'))]
        if done:
            Notification.objects.filter(pk__in=done).update(is_read=True)
        cache.delete(global_badge_data_cache_key(user.id))

    def _push(self, user, profile):
        """The one push of the day (alerts.push_order says which)."""
        chosen = alerts.prefs(profile)
        if user.id not in self.users_with_push or user.id in self.pushed_today or not chosen['push'] or alerts.in_quiet_hours():
            return
        waiting = alerts.current(user, self.today).filter(
            Q(created_at__gte=timezone.now() - timedelta(hours=24)) | Q(snoozed_until=self.today), pushed_at__isnull=True).exclude(kind='')
        note = next((n for n in sorted(waiting, key=alerts.push_order) if alerts.wanted(n.kind, chosen)), None)
        if note is None:
            return
        site_url = getattr(settings, 'SITE_URL', 'https://trackmyrupee.com').rstrip('/')
        payload = alerts.push_payload(note, chosen)
        payload.update(icon=f"{site_url}{static('img/pwa-icon-512.png')}", url=f"{site_url}{payload['url']}")
        try:
            send_user_notification(user=user, payload=payload, ttl=6 * 3600)
        except Exception as e:
            self.stdout.write(self.style.WARNING(f"Failed to send Push to {user}: {e}"))
            return
        Notification.objects.filter(pk=note.pk).update(pushed_at=timezone.now())
        self.pushed_today.add(user.id)

    def _send_consolidated_email(self, user, notifications):
        """Sends a single consolidated HTML email only if the user tier allows it."""
        if not user.email:
            return

        profile = user.profile
        tier = profile.active_tier
        if not PLAN_DETAILS.get(tier, {}).get('limits', {}).get('email_notifications', False):
            self.stdout.write(f"Skipping email for {user.username} ({tier.capitalize()} Tier)")
            return

        subject = notifications[0]['title'] if len(notifications) == 1 else _('Your Daily Financial Digest')
        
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

    def _schedules(self, user):
        """The active schedules the person's plan allows (in the order the plan lock uses)."""
        limit = get_limit(user.profile.active_tier, 'recurring_transactions')
        found = sorted(self.active_recurring_by_user.get(user.id, []), key=lambda x: (x.created_at or timezone.now(), x.id))
        if found and limit != -1:         # (one on a locked account or loan records nothing, and holds no place)
            waiting = Waiting(user)
            found = [rt for rt in found if not waiting.on(rt)][:limit]
        return found

    def _process_paused_schedules(self, user):
        """Those the plan has locked record nothing: the person hears it once, instead of finding out from a wrong balance."""
        held = self.active_recurring_by_user.get(user.id, [])
        if held and user.profile.active_tier != 'PRO':
            open_ids = {rt.pk for rt in self._schedules(user)}
            self._deliver(user, alerts.paused_schedules([rt for rt in held if rt.pk not in open_ids and alerts._usable(rt)], self.today))

    def _process_short_accounts(self, user):
        self._deliver(user, alerts.short_accounts(self._schedules(user), self.balances, user.profile.currency, self.today))

    def _process_recurring_reminders(self, user):
        """What is due tomorrow, unless an account that is short for it already said so."""
        self._deliver(user, alerts.payments_ahead(self._schedules(user), self.today, self._said(user)))

    def _process_credit_card_reminders(self, user):
        self._deliver(user, alerts.cards(self.active_cc_accounts_by_user.get(user.id, []), self.balances, self.today))

    def _process_emis(self, user):
        due = self.loans_by_user.get(user.id, [])
        limit = get_limit(user.profile.active_tier, 'loans')
        if due and limit != -1:                         # (only loans the plan leaves open: a locked one could not be opened)
            within = set(open_loans(user).values_list('pk', flat=True))
            due = [row for row in due if row[0].pk in within]
        self._deliver(user, alerts.emis(due, self.today))

    def _process_budget_alerts(self, user):
        """Notifies when a category nears its limit or goes over it (see budgets.py)."""
        limit_count = get_limit(user.profile.active_tier, 'budget_categories')
        categories = self.categories_by_user.get(user.id, [])     # already in id order
        if limit_count != -1:
            categories = categories[:limit_count]                 # plan lock, as on the Budget page
        rows = []
        for cat in categories:
            name = normalize_category(cat.name)
            limit = self.limits_by_user_name.get((user.id, name))
            if limit is not None:
                rows.append((cat.id, cat.name, self.expense_sums.get((user.id, name), 0), limit))
        if rows:
            start, end = self.budget_range_by_user.get(user.id, self.calendar_range)
            self._deliver(user, alerts.budgets(rows, start, end, self.budget_key_by_user.get(user.id, self.calendar_key),
                                               user.profile.currency, self.today, self._said(user)))

    def _process_things_to_check(self, user):
        self._deliver(user, alerts.duplicates(self.expense_rows_by_user.get(user.id, []), self.account_names, user.profile.currency))
        if rule_allowed(Plan.of(insight_tier('recurring.price_change')), plan_of(user.profile)):   # (as on the Recurring page)
            self._deliver(user, alerts.price_rises(self._schedules(user), self.postings_by_user.get(user.id, {}), self.today))

    def _process_deposits(self, user):
        self._deliver(user, alerts.deposits(self.deposits_by_user.get(user.id, []), self.today))

    def _process_milestone_alerts(self, user):
        """Notifies about savings goal milestones (50, 90, 100). The highest one reached is announced, once ever."""
        limit_count = get_limit(user.profile.active_tier, 'savings_goals')
        goals = sorted(self.active_goals_by_user.get(user.id, []), key=lambda x: (x.created_at or timezone.now(), x.id))
        if limit_count != -1:
            goals = goals[:limit_count]
        found = ((goal, milestone_reached(goal.progress_percentage)) for goal in goals)
        self._deliver(user, [alerts.goal(goal, threshold) for goal, threshold in found if threshold is not None])

    def _process_subscription_reminders(self, profile):
        """Notifies about upcoming plan expiries (2 days prior). Only for plans that really end:
        a recurring subscription renews itself, so it gets no expiry warning."""
        if profile.tier in ['PLUS', 'PRO'] and not profile.is_lifetime and profile.subscription_end_date:
            ends = timezone.localdate(profile.subscription_end_date)
            if ends == self.today + timedelta(days=2) and not profile.expiry_reminder_sent and (
                    profile.subscription_halted or not profile.pays_by_subscription):
                self._deliver(profile.user, [alerts.plan_ending(profile, ends, self.today)])
                profile.expiry_reminder_sent = True
                profile.save(update_fields=['expiry_reminder_sent'])

    def _process_occasions(self, user, profile):
        """The new year for everyone, Indian festivals and tax dates for people who use rupees, and the monthly looks."""
        found = occasions.new_year(user, self.today)
        if profile.currency == '₹':
            found += occasions.festivals(self.today) + occasions.seasons(self.today)
        if not found:                   # one at a time: a look waits for the greeting's days to pass
            found = occasions.looks(self.today, self._schedules(user), spent_last_month=user.id in self.spent_last_month,
                                    accounts=self.accounts_held.get(user.id, 0))
        self._deliver(user, found)

    def _cleanup_old_notifications(self):
        """Cleanup notifications older than 90 days. Milestones are kept (at most three per goal): their
        slug is what stops them being announced again."""
        cutoff_date = timezone.now() - timedelta(days=90)
        deleted_count, _ = Notification.objects.filter(created_at__lt=cutoff_date).exclude(
            notification_type='MILESTONE'
        ).delete()
        if deleted_count > 0:
            self.stdout.write(self.style.SUCCESS(f"Cleaned up {deleted_count} old notifications"))

import logging
from datetime import timedelta

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core import context as allauth_context
from django.conf import settings
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger(__name__)

# Set in the visitor's session when the last email they asked for could not be sent; the page they land on says so
SEND_FAILED = 'email_send_failed'
RETRY_ADDRESS = 'email_retry_address'      # ... and, for a confirmation, the address "Try again" sends to


class CustomAccountAdapter(DefaultAccountAdapter):
    """
    Custom django-allauth AccountAdapter enforcing:
    1. Inactive user check: Inactive users (is_active=False) cannot trigger any emails.
    2. DB-backed cooldown: Minimum 15 minutes between verification emails to the same address.
    3. DB-backed daily cap: Maximum 3 verification emails per 24-hour window per recipient.
    """

    def get_client_ip(self, request):
        """allauth keys its rate limits on this. Its own version reads the first X-Forwarded-For entry, which a caller
        can choose, so every limit could be dodged by changing that header; use the trusted address instead."""
        from finance_tracker.client_ip import client_ip
        return client_ip(request) or super().get_client_ip(request)

    COOLDOWN_MINUTES = 15
    DAILY_LIMIT = 3
    # EmailLog has no "kind" column, so verification mails are recognised by their subject
    # (account/email/email_confirmation*_subject.txt). Any other mail, such as the welcome
    # email sent a moment earlier, must not count against the cooldown.
    VERIFICATION_SUBJECT = 'Confirm Your Email Address'

    def is_email_bomb_risk(self, recipient_email, user=None):
        """
        Check database-backed EmailLog history to enforce cooldown and daily limits.
        """
        from expenses.models import EmailLog

        if not recipient_email:
            return False, ""

        now = timezone.now()

        # Check if user account is deactivated
        if user and not user.is_active:
            logger.warning("Blocked email send to inactive user id=%s", user.pk)
            return True, _("This account is inactive. Please contact support.")

        # Also check if user with this email exists and is inactive
        if not user:
            existing_user = User.objects.filter(email__iexact=recipient_email, is_active=False).first()
            if existing_user:
                logger.warning("Blocked email send to an inactive account (user id=%s)", existing_user.pk)
                return True, _("This account is inactive. Please contact support.")

        fifteen_minutes_ago = now - timedelta(minutes=self.COOLDOWN_MINUTES)
        twenty_four_hours_ago = now - timedelta(hours=24)

        # 1. Cooldown check: Was any confirmation email sent in the last 15 minutes?
        recent_sends = EmailLog.objects.filter(
            to_email__iexact=recipient_email,
            subject__icontains=self.VERIFICATION_SUBJECT,
            sent_at__gte=fifteen_minutes_ago,
        ).exclude(status='FAILED').exists()

        if recent_sends:
            logger.warning("Email rate limit cooldown triggered")
            return True, _("Please wait %(minutes)d minutes before requesting another verification email.") % {
                'minutes': self.COOLDOWN_MINUTES,
            }

        # 2. Daily cap check: Have 3 or more confirmation emails been sent in the last 24 hours?
        daily_count = EmailLog.objects.filter(
            to_email__iexact=recipient_email,
            subject__icontains=self.VERIFICATION_SUBJECT,
            sent_at__gte=twenty_four_hours_ago,
        ).exclude(status='FAILED').count()

        if daily_count >= self.DAILY_LIMIT:
            logger.warning("Email daily limit reached (%d)", daily_count)
            return True, _("Daily limit for verification emails reached. Please try again tomorrow.")

        return False, ""

    def send_mail(self, template_prefix, email, context):
        """
        Intercept allauth email sends to enforce DB-backed rate limiting and active user checks.
        """
        user = context.get('user')

        # Identify confirmation / verification emails
        is_verification_email = any(
            keyword in template_prefix for keyword in ['email_confirmation', 'email_confirmation_signup', 'email_confirm']
        )

        if is_verification_email:
            is_blocked, error_msg = self.is_email_bomb_risk(email, user=user)
            if is_blocked:
                logger.warning("Blocked allauth email send (template=%s): %s", template_prefix, error_msg)
                # Fail gracefully by not calling super().send_mail()
                return

        session = getattr(allauth_context.request, 'session', None)
        if session is not None:
            session.pop(SEND_FAILED, None)
            session.pop(RETRY_ADDRESS, None)
        try:
            super().send_mail(template_prefix, email, context)
        except Exception:
            # A delivery failure must not turn sign-up or password reset into a 500: the page they land on says
            # it could not be sent, and the failure is already in EmailLog.
            logger.exception("Could not send allauth email (template=%s)", template_prefix)
            if session is not None:
                session[SEND_FAILED] = True
                if is_verification_email and user:
                    session[RETRY_ADDRESS] = [user.pk, email]

    def add_message(self, request, level, message_template=None, *args, **kwargs):
        """No "Confirmation email sent" message for one that was not."""
        if (message_template or '').endswith('email_confirmation_sent.txt') and request.session.get(SEND_FAILED):
            return
        super().add_message(request, level, message_template, *args, **kwargs)

    def get_email_confirmation_url(self, request, emailconfirmation):
        if request is None and allauth_context.request is None:       # the scheduled retry has no request
            site_url = getattr(settings, 'SITE_URL', 'https://trackmyrupee.com').rstrip('/')
            return site_url + reverse('account_confirm_email', args=[emailconfirmation.key])
        return super().get_email_confirmation_url(request, emailconfirmation)

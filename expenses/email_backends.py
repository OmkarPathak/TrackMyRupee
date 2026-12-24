import logging
import re

from django.conf import settings
from django.contrib.auth.models import User
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

# One-time links (email confirmation, password reset) must not sit readable in the log table.
_SECRET_LINK_RE = re.compile(r'https?://[^\s"\'<>]*(?:confirm-email|password/reset/key)[^\s"\'<>]*')


def redact_secret_links(text):
    return _SECRET_LINK_RE.sub('[link removed]', text) if text else text


def bare_message_id(value) -> str:
    """Brevo gives the id with angle brackets when it accepts a message and not always in its events: compare without."""
    if isinstance(value, (set, list, tuple)):
        value = sorted(str(v) for v in value if v)[0] if any(value) else ''
    return str(value or '').strip().strip('<>')[:255]


class LoggedEmailBackend(BaseEmailBackend):
    """
    A transparent email backend that logs every sent email to the database
    (EmailLog model) while delegating actual delivery to the correct real backend.

    In production (DEBUG=False) it uses Brevo (Anymail).
    In development (DEBUG=True) it falls back to the console backend.

    During tests, Django's test runner calls setup_test_environment() which
    overrides settings.EMAIL_BACKEND to 'locmem' BEFORE this backend is ever
    used, so this class is never instantiated during tests.  That means
    mail.outbox works correctly with no special-casing needed here.
    """

    def _get_real_backend(self):
        """Return an instance of the actual delivery backend."""
        if getattr(settings, 'IS_TESTING', False):
            # A test that switches to this backend with DEBUG off (to check what gets logged) must still never reach
            # Brevo: with a real key in .env every such test sent a live API call, from the developer's own address.
            from django.core.mail.backends.locmem import EmailBackend as LocmemBackend
            return LocmemBackend(fail_silently=self.fail_silently)
        if settings.DEBUG:
            from django.core.mail.backends.console import EmailBackend as ConsoleBackend
            return ConsoleBackend(fail_silently=self.fail_silently)
        else:
            from anymail.backends.brevo import EmailBackend as BrevoBackend
            return BrevoBackend(fail_silently=self.fail_silently)

    @staticmethod
    def _is_anymail(backend) -> bool:
        from anymail.backends.base import AnymailBaseBackend
        return isinstance(backend, AnymailBaseBackend)

    def _outcome(self, backend, message, sent_count, failure):
        """(status, message id, error) of one message. Through Brevo, SENT means it gave the message an id."""
        from django.core.mail.backends.console import EmailBackend as ConsoleBackend

        error = str(failure)[:500] if failure else None
        if self._is_anymail(backend):
            message_id = bare_message_id(getattr(getattr(message, 'anymail_status', None), 'message_id', None))
            if message_id:
                return 'SENT', message_id, None
            return 'FAILED', '', error or 'The mail service returned no message id'
        if sent_count > 0:
            return ('CONSOLE' if isinstance(backend, ConsoleBackend) else 'SENT'), '', None
        return 'FAILED', '', error or 'Backend reported 0 sent messages'

    def send_messages(self, email_messages):
        if not email_messages:
            return 0

        backend = self._get_real_backend()
        failure = None
        try:
            sent_count = backend.send_messages(email_messages)
        except Exception as e:
            logger.error(f"Error sending email messages via real backend: {e}")
            failure = e
            sent_count = 0

        outcomes = [self._outcome(backend, message, sent_count, failure) for message in email_messages]
        if failure is None:
            # Accepted without an id: nothing shows the message exists, so it is a failure like any other
            unconfirmed = next((error for status, _, error in outcomes if status == 'FAILED'), None)
            if unconfirmed and self._is_anymail(backend):
                failure = RuntimeError(unconfirmed)
                sent_count = sum(status == 'SENT' for status, _, _ in outcomes)

        # Log each message to the database regardless of send success
        for message, (status, message_id, error) in zip(email_messages, outcomes):
            try:
                from .models import EmailLog

                recipient = message.to[0] if message.to else ""
                user = User.objects.filter(email=recipient).first() if recipient else None

                html_body = ""
                if hasattr(message, 'alternatives'):
                    for content, mimetype in message.alternatives:
                        if mimetype == 'text/html':
                            html_body = content
                            break

                EmailLog.objects.create(
                    user=user,
                    to_email=", ".join(message.to) if message.to else "No Recipient",
                    subject=message.subject,
                    body=redact_secret_links(message.body),
                    html_body=redact_secret_links(html_body),
                    status=status,
                    message_id=message_id,
                    error_message=error,
                )
            except Exception as e:
                logger.error(f"Failed to log email to database: {e}")

        # Callers rely on this to know a send failed (a drip or report must not be marked as sent).
        if failure is not None and not self.fail_silently:
            raise failure
        return sent_count

"""SENT only when Brevo gave an id, what its webhook changes afterwards, and what happens when an email cannot be sent."""
import json
from datetime import timedelta
from unittest.mock import patch

from allauth.account.models import EmailAddress
from anymail.backends.test import EmailBackend as AnymailTestBackend
from django.contrib.auth.models import User
from django.core import mail
from django.core.mail import EmailMessage
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from expenses.adapters import RETRY_ADDRESS, SEND_FAILED, CustomAccountAdapter
from expenses.email_backends import LoggedEmailBackend
from expenses.models import EmailLog

LOGGED = 'expenses.email_backends.LoggedEmailBackend'
LOCMEM = 'django.core.mail.backends.locmem.EmailBackend'
SUBJECT = 'Confirm Your Email Address - TrackMyRupee'
OUTAGE = 'django.core.mail.backends.locmem.EmailBackend.send_messages'


def message():
    return EmailMessage('Hello', 'Body', 'from@example.test', ['to@example.test'])


@override_settings(EMAIL_BACKEND=LOGGED)
class LoggedStatusTests(TestCase):
    def send_through(self, backend):
        with patch.object(LoggedEmailBackend, '_get_real_backend', return_value=backend):
            message().send()
        return EmailLog.objects.get()

    def test_accepted_with_an_id_is_sent(self):
        class Brevo(AnymailTestBackend):
            def send_messages(self, messages):
                for m in messages:
                    m.anymail_status = type('S', (), {'message_id': '<abc@relay.test>'})()
                return len(messages)

        log = self.send_through(Brevo())
        self.assertEqual((log.status, log.message_id), ('SENT', 'abc@relay.test'))

    def test_accepted_without_an_id_is_a_failure(self):
        class Silent(AnymailTestBackend):
            def send_messages(self, messages):
                return len(messages)

        with self.assertRaises(RuntimeError):
            self.send_through(Silent())
        self.assertEqual(EmailLog.objects.get().status, 'FAILED')

    def test_a_console_print_is_not_called_sent(self):
        from django.core.mail.backends.console import EmailBackend as Console
        from io import StringIO

        self.assertEqual(self.send_through(Console(stream=StringIO())).status, 'CONSOLE')


class BrevoEventTests(TestCase):
    def setUp(self):
        self.log = EmailLog.objects.create(to_email='to@example.test', subject='Hi', body='b', message_id='abc@relay.test')

    def post(self, body, secret='s3cret', **headers):
        headers.setdefault('HTTP_AUTHORIZATION', f'Bearer {secret}')
        with patch.dict('os.environ', {'BREVO_WEBHOOK_SECRET': 's3cret'}):
            return self.client.post(reverse('brevo-events'), json.dumps(body), content_type='application/json', **headers)

    def event(self, name, **more):
        return {'event': name, 'message-id': '<abc@relay.test>', **more}

    def status(self):
        self.log.refresh_from_db()
        return self.log.status

    def test_delivered_then_bounced(self):
        self.assertEqual(self.post(self.event('delivered')).status_code, 200)
        self.assertEqual(self.status(), 'DELIVERED')
        self.post([self.event('hard_bounce', reason='no such mailbox')])
        self.assertEqual(self.status(), 'BOUNCED')
        self.assertIn('no such mailbox', self.log.error_message)
        self.post(self.event('delivered'))                      # late: a bounce stays
        self.assertEqual(self.status(), 'BOUNCED')

    def test_a_soft_bounce_is_only_noted(self):
        self.post(self.event('soft_bounce', reason='mailbox full'))
        self.assertEqual(self.status(), 'SENT')
        self.assertIn('mailbox full', self.log.error_message)

    def test_it_needs_the_secret(self):
        self.assertEqual(self.post(self.event('delivered'), secret='wrong').status_code, 403)
        with patch.dict('os.environ', {'BREVO_WEBHOOK_SECRET': ''}):
            response = self.client.post(reverse('brevo-events'), '{}', content_type='application/json', HTTP_AUTHORIZATION='Bearer ')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.status(), 'SENT')


@override_settings(EMAIL_BACKEND=LOGGED, ACCOUNT_EMAIL_VERIFICATION='mandatory')
class CouldNotSendTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('newcomer', 'newcomer@example.test', 'pw-Long-enough-1')
        self.address = EmailAddress.objects.create(user=self.user, email=self.user.email, primary=True, verified=False)
        mail.outbox.clear()      # creating a user sends the welcome email

    def failed(self, hours_ago):
        log = EmailLog.objects.create(user=self.user, to_email=self.user.email, subject=SUBJECT, body='b', status='FAILED')
        EmailLog.objects.filter(pk=log.pk).update(sent_at=timezone.now() - timedelta(hours=hours_ago))

    def test_the_reset_page_says_so_and_stops_saying_so(self):
        with patch(OUTAGE, side_effect=OSError('down')):
            response = self.client.post(reverse('account_reset_password'), {'email': self.user.email}, follow=True)
        self.assertContains(response, "We couldn't send the email")
        response = self.client.post(reverse('account_reset_password'), {'email': self.user.email}, follow=True)
        self.assertNotContains(response, "We couldn't send the email")

    def test_try_again_sends_to_the_address_that_failed_and_to_nobody_else(self):
        self.client.post(reverse('retry-confirmation'))
        self.assertEqual(mail.outbox, [])
        session = self.client.session
        session[SEND_FAILED], session[RETRY_ADDRESS] = True, [self.user.pk, self.user.email]
        session.save()
        response = self.client.post(reverse('retry-confirmation'))
        self.assertRedirects(response, reverse('account_email_verification_sent'), fetch_redirect_response=False)
        self.assertEqual([m.to for m in mail.outbox], [[self.user.email]])
        self.assertNotIn(SEND_FAILED, self.client.session)

    def test_the_job_retries_a_failure_after_a_wait(self):
        self.failed(hours_ago=0)
        call_command('retry_confirmation_emails', stdout=open('/dev/null', 'w'))
        self.assertEqual(mail.outbox, [])
        EmailLog.objects.update(sent_at=timezone.now() - timedelta(hours=2))
        call_command('retry_confirmation_emails', stdout=open('/dev/null', 'w'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('https://', mail.outbox[0].body)
        call_command('retry_confirmation_emails', stdout=open('/dev/null', 'w'))        # one has gone out: no more
        self.assertEqual(len(mail.outbox), 1)

    def test_the_job_gives_up(self):
        for hours_ago in (60, 50, 40, 30):
            self.failed(hours_ago)
        call_command('retry_confirmation_emails', stdout=open('/dev/null', 'w'))
        self.assertEqual(mail.outbox, [])

    def test_the_job_leaves_confirmed_people_alone(self):
        self.failed(hours_ago=2)
        EmailAddress.objects.update(verified=True)
        call_command('retry_confirmation_emails', stdout=open('/dev/null', 'w'))
        self.assertEqual(mail.outbox, [])

    def test_a_failed_send_does_not_count_against_the_daily_limit(self):
        for _ in range(3):
            self.failed(hours_ago=1)
        self.assertFalse(CustomAccountAdapter().is_email_bomb_risk(self.user.email, user=self.user)[0])

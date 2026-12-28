"""Signing an assistant in: the addresses it reads, the consent page, tokens and disconnecting."""
import base64
import hashlib
import os
import subprocess
import sys
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from oauth2_provider.cimd import SafeMetadataFetcher
from oauth2_provider.models import (get_access_token_model, get_application_model, get_grant_model,
                                    get_refresh_token_model)

from connector.connections import connections

SITE = 'https://testserver'
RESOURCE = SITE + '/mcp'
CLIENT_ID = 'https://claude.ai/oauth/mcp-oauth-client-metadata'
CALLBACK = 'https://claude.ai/api/mcp/auth_callback'
VERIFIER = 'v' * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b'=').decode()
# What Claude publishes (read 2026-12-28)
CLAUDE = {
    'client_id': CLIENT_ID, 'client_name': 'Claude', 'redirect_uris': [CALLBACK], 'response_types': ['code'],
    'grant_types': ['authorization_code', 'refresh_token', 'urn:ietf:params:oauth:grant-type:jwt-bearer'],
    'token_endpoint_auth_method': 'none',
}


@override_settings(MCP_ENABLED=True, MCP_ALLOWED_USER_IDS=(), SITE_URL=SITE, ALLOWED_HOSTS=['testserver'])
class Base(TestCase):
    def setUp(self):
        cache.clear()
        fetch = patch.object(SafeMetadataFetcher, 'fetch', return_value=(dict(CLAUDE), 3600))
        fetch.start()
        self.addCleanup(fetch.stop)
        self.user = self.person('asha')
        self.client.force_login(self.user)

    def person(self, name, tier='PRO', **profile):
        user = User.objects.create_user(name, password='test-pass-123')
        user.profile.tier = tier
        user.profile.consent_granted = True
        user.profile.has_seen_tutorial = True
        for key, value in profile.items():
            setattr(user.profile, key, value)
        user.profile.save()
        return user

    def query(self, **changes):
        query = {
            'response_type': 'code', 'client_id': CLIENT_ID, 'redirect_uri': CALLBACK, 'state': 'xyz',
            'code_challenge': CHALLENGE, 'code_challenge_method': 'S256', 'resource': RESOURCE,
            'scope': 'accounts transactions budgets',
        }
        query.update(changes)
        return {k: v for k, v in query.items() if v is not None}

    def open_consent(self, **changes):
        return self.client.get(reverse('oauth-authorize'), self.query(**changes))

    def answer(self, share=('accounts', 'transactions', 'budgets'), allow=True, **changes):
        self.open_consent()                         # as a browser does, before any button can be pressed
        data = {**self.query(**changes), 'share': list(share)}
        if allow:
            data['allow'] = '1'
        return self.client.post(reverse('oauth-authorize'), data)

    def returned(self, response):
        self.assertEqual(response.status_code, 302, getattr(response, 'content', b'')[:300])
        self.assertTrue(response['Location'].startswith(CALLBACK), response['Location'])
        return {k: v[0] for k, v in parse_qs(urlsplit(response['Location']).query).items()}

    def exchange(self, **data):
        self.client.logout()                        # the assistant's server holds no session
        return self.client.post(reverse('oauth-token'), {'client_id': CLIENT_ID, 'resource': RESOURCE, **data})

    def connect(self, **answer):
        code = self.returned(self.answer(**answer))['code']
        response = self.exchange(grant_type='authorization_code', code=code, redirect_uri=CALLBACK, code_verifier=VERIFIER)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()


# What ChatGPT publishes (read 2026-12-28)
GPT_ID = 'https://chatgpt.com/oauth/client.json'
GPT_CALLBACK = 'https://chatgpt.com/connector_platform_oauth_redirect'
CHATGPT = {
    'client_id': GPT_ID, 'client_name': 'ChatGPT', 'redirect_uris': [GPT_CALLBACK], 'response_types': ['code'],
    'grant_types': ['authorization_code', 'refresh_token', 'urn:ietf:params:oauth:grant-type:jwt-bearer'],
    'token_endpoint_auth_method': 'private_key_jwt', 'token_endpoint_auth_methods_supported': ['none', 'private_key_jwt'],
}


class ChatGPTTests(Base):
    def publish(self, document):
        fetch = patch.object(SafeMetadataFetcher, 'fetch', return_value=(dict(document), 3600))
        fetch.start()
        self.addCleanup(fetch.stop)

    def test_chatgpt_signs_in_and_reads(self):
        self.publish(CHATGPT)
        asked = {'client_id': GPT_ID, 'redirect_uri': GPT_CALLBACK}
        self.assertContains(self.open_consent(**asked), 'ChatGPT')
        response = self.answer(**asked)
        self.assertTrue(response['Location'].startswith(GPT_CALLBACK), response['Location'])
        code = parse_qs(urlsplit(response['Location']).query)['code'][0]
        token = self.exchange(client_id=GPT_ID, grant_type='authorization_code', code=code, redirect_uri=GPT_CALLBACK,
                              code_verifier=VERIFIER)
        self.assertEqual(token.status_code, 200, token.content)
        answered = self.client.post('/mcp', '{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}', content_type='application/json',
                                    headers={'Authorization': 'Bearer ' + token.json()['access_token'],
                                             'Origin': 'https://chatgpt.com'})
        self.assertEqual(answered.status_code, 200, answered.content)

    def test_a_client_that_can_only_sign_its_requests_is_still_refused(self):
        self.publish({**CHATGPT, 'token_endpoint_auth_methods_supported': ['private_key_jwt']})
        self.assertEqual(self.open_consent(client_id=GPT_ID, redirect_uri=GPT_CALLBACK).status_code, 400)


class DiscoveryTests(Base):
    def test_the_two_documents_point_at_this_site(self):
        for path in ('/.well-known/oauth-protected-resource', '/.well-known/oauth-protected-resource/mcp'):
            data = self.client.get(path).json()
            self.assertEqual(data['resource'], RESOURCE)
            self.assertEqual(data['authorization_servers'], [SITE])
        data = self.client.get('/.well-known/oauth-authorization-server').json()
        self.assertEqual(data['issuer'], SITE)
        self.assertEqual(data['code_challenge_methods_supported'], ['S256'])
        self.assertEqual(data['token_endpoint_auth_methods_supported'], ['none'])
        self.assertTrue(data['client_id_metadata_document_supported'])
        self.assertNotIn('registration_endpoint', data)

    @override_settings(MCP_ENABLED=False)
    def test_switched_off_nothing_answers(self):
        for path in ('/.well-known/oauth-protected-resource/mcp', '/.well-known/oauth-authorization-server',
                     '/oauth/authorize/', '/settings/connected-apps/'):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        self.assertEqual(self.client.post('/oauth/token/').status_code, 404)
        self.assertNotContains(self.client.get(reverse('settings-home')), '/settings/connected-apps/')


class ConsentTests(Base):
    def test_the_page_says_who_is_asking_and_what_for(self):
        response = self.open_consent()
        self.assertContains(response, 'Connect Claude?')
        for name in ('accounts', 'transactions', 'budgets'):
            self.assertContains(response, f'value="{name}"')

    def test_the_page_stands_on_its_own_without_the_apps_menus(self):
        response = self.open_consent()
        for marker in ('mobile-bottom-nav', 'has-sidebar', 'aria-label="Main Navigation"'):
            self.assertNotContains(response, f'class="{marker}' if marker == 'mobile-bottom-nav' else marker)
        self.assertContains(self.client.get(reverse('connected-apps')), 'mobile-bottom-nav')

    def test_signing_in_comes_back_to_the_request(self):
        self.client.logout()
        response = self.open_consent()
        self.assertEqual(response.status_code, 302)
        location = urlsplit(response['Location'])
        self.assertEqual(location.path, reverse('account_login'))
        self.assertIn('/oauth/authorize/', parse_qs(location.query)['next'][0])

    def test_allow_returns_a_code_and_cancel_returns_a_refusal(self):
        back = self.returned(self.answer())
        self.assertEqual(back['state'], 'xyz')
        self.assertIn('code', back)
        self.assertEqual(self.returned(self.answer(allow=False))['error'], 'access_denied')

    def test_a_second_visit_still_asks(self):
        self.connect()
        self.client.force_login(self.user)
        response = self.open_consent(approval_prompt='auto')
        self.assertContains(response, 'Connect Claude?')

    def test_only_what_was_ticked_is_shared(self):
        tokens = self.connect(share=['accounts'])
        self.assertEqual(tokens['scope'], 'accounts')

    def test_ticking_something_that_was_not_asked_for_shares_nothing_extra(self):
        tokens = self.connect(scope='accounts', share=['accounts', 'transactions'])
        self.assertEqual(tokens['scope'], 'accounts')

    def test_nothing_ticked_is_refused(self):
        self.assertEqual(self.answer(share=[]).status_code, 400)
        self.assertFalse(get_grant_model().objects.exists())

    def test_without_pro_the_page_explains_and_the_server_refuses(self):
        for name, tier, extra in [('free', 'FREE', {}), ('plus', 'PLUS', {}),
                                  ('lapsed', 'PRO', {'subscription_end_date': timezone.now() - timedelta(days=1)}),
                                  ('demo', 'PRO', {})]:
            with self.subTest(name):
                self.client.force_login(self.person(name, tier, **extra))
                page = self.open_consent()
                if name != 'demo':                  # the demo account's writes are stopped before the view
                    self.assertContains(page, 'needs TrackMyRupee Pro')
                    self.assertEqual(self.answer().status_code, 403)
                else:
                    self.answer()
                self.assertFalse(get_grant_model().objects.exists())

    def test_a_beta_list_hides_it_from_everyone_else(self):
        with override_settings(MCP_ALLOWED_USER_IDS=(self.user.pk + 1,)):
            self.assertEqual(self.open_consent().status_code, 404)
            self.assertEqual(self.client.get(reverse('connected-apps')).status_code, 404)

    def test_a_request_for_another_address_is_refused(self):
        for resource in ('https://evil.example/mcp', None):
            with self.subTest(resource=resource):
                self.assertEqual(self.open_consent(resource=resource).status_code, 400)
                self.assertEqual(self.answer(resource=resource).status_code, 400)
        self.assertFalse(get_grant_model().objects.exists())

    def test_an_answer_for_a_client_that_never_opened_the_page_is_refused(self):
        response = self.client.post(reverse('oauth-authorize'), {**self.query(), 'share': ['accounts'], 'allow': '1'})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(get_grant_model().objects.exists())

    def test_only_claudes_own_descriptions_are_read(self):
        response = self.open_consent(client_id='https://evil.example/client.json')
        self.assertNotContains(response, 'Connect Claude?', status_code=response.status_code)
        self.assertFalse(get_application_model().objects.filter(client_id__startswith='https://evil').exists())

    def test_the_answer_is_never_sent_to_another_address(self):
        response = self.open_consent(redirect_uri='https://evil.example/cb')
        self.assertNotEqual(response.status_code, 302)

    def test_without_the_code_challenge_it_is_refused(self):
        response = self.open_consent(code_challenge=None, code_challenge_method=None)
        self.assertNotContains(response, 'Connect Claude?', status_code=response.status_code)


class TokenTests(Base):
    def test_the_code_buys_tokens_for_this_address_and_only_hashes_are_kept(self):
        tokens = self.connect()
        self.assertEqual(tokens['token_type'], 'Bearer')
        self.assertEqual(tokens['expires_in'], 3600)
        stored = get_access_token_model().objects.get()
        self.assertEqual(stored.resource, [RESOURCE])
        self.assertNotEqual(stored.token, tokens['access_token'])
        self.assertNotEqual(get_refresh_token_model().objects.get().token, tokens['refresh_token'])

    def test_a_wrong_verifier_gets_nothing(self):
        code = self.returned(self.answer())['code']
        response = self.exchange(grant_type='authorization_code', code=code, redirect_uri=CALLBACK, code_verifier='w' * 64)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(get_access_token_model().objects.exists())

    def test_the_refresh_token_is_replaced_and_using_the_old_one_ends_the_connection(self):
        first = self.connect()
        second = self.exchange(grant_type='refresh_token', refresh_token=first['refresh_token']).json()
        self.assertNotEqual(second['refresh_token'], first['refresh_token'])
        again = self.exchange(grant_type='refresh_token', refresh_token=first['refresh_token'])
        self.assertEqual((again.status_code, again.json()['error']), (400, 'invalid_grant'))
        after = self.exchange(grant_type='refresh_token', refresh_token=second['refresh_token'])
        self.assertEqual(after.status_code, 400)

    def test_the_sign_in_type_we_do_not_offer_is_refused(self):
        response = self.exchange(grant_type='urn:ietf:params:oauth:grant-type:jwt-bearer', assertion='x')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(get_access_token_model().objects.exists())

    def test_a_flood_is_turned_away(self):
        with patch('connector.views.over_limit', return_value=True):
            response = self.client.post(reverse('oauth-token'))
        self.assertEqual((response.status_code, response['Retry-After']), (429, '60'))


class ConnectedAppsTests(Base):
    def test_the_page_lists_the_app_and_disconnect_ends_it(self):
        tokens = self.connect(share=['budgets'])
        self.client.force_login(self.user)
        page = self.client.get(reverse('connected-apps'))
        self.assertContains(page, 'Claude')
        self.assertContains(page, 'Budgets and spending by category')
        self.assertContains(page, RESOURCE)
        app = get_application_model().objects.get()
        response = self.client.post(reverse('disconnect-app', args=[app.pk]))
        self.assertRedirects(response, reverse('connected-apps'))
        self.assertEqual(connections(self.user), [])
        self.assertEqual(self.exchange(grant_type='refresh_token', refresh_token=tokens['refresh_token']).status_code, 400)

    def test_disconnecting_leaves_other_people_connected(self):
        self.connect()
        other = self.person('ravi')
        self.client.force_login(other)
        self.connect()
        self.client.force_login(other)
        self.client.post(reverse('disconnect-app', args=[get_application_model().objects.get().pk]))
        self.assertEqual(connections(other), [])
        self.assertEqual(len(connections(self.user)), 1)

    def test_a_new_approval_replaces_the_older_wider_one(self):
        wide = self.connect()
        self.client.force_login(self.user)
        self.connect(share=('budgets',))
        self.assertEqual([str(label) for label in connections(self.user)[0]['shares']], ['Budgets and spending by category'])
        refused = self.exchange(grant_type='refresh_token', refresh_token=wide['refresh_token'])
        self.assertEqual(refused.status_code, 400)

    def test_cancelling_a_new_approval_keeps_the_old_one(self):
        self.connect()
        self.client.force_login(self.user)
        self.answer(allow=False)
        self.assertEqual(len(connections(self.user)), 1)

    def test_a_password_set_by_an_admin_or_a_command_ends_every_connection(self):
        self.connect()
        self.user.set_password('set-from-the-admin-789')
        self.user.save()
        self.assertEqual(connections(self.user), [])

    def test_saving_the_person_or_rehashing_at_sign_in_keeps_them_connected(self):
        self.connect()
        user = User.objects.get(pk=self.user.pk)
        user.first_name = 'Asha'
        user.save()
        with self.settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.ScryptPasswordHasher',
                                             'django.contrib.auth.hashers.PBKDF2PasswordHasher',
                                             'django.contrib.auth.hashers.MD5PasswordHasher']):
            self.assertTrue(user.check_password('test-pass-123'))           # re-hashes and saves
        self.assertEqual(len(connections(self.user)), 1)

    def test_changing_the_password_ends_every_connection(self):
        self.connect()
        self.client.force_login(self.user)
        response = self.client.post(reverse('account_change_password'), {
            'oldpassword': 'test-pass-123', 'password1': 'a-new-pass-456!', 'password2': 'a-new-pass-456!'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(connections(self.user), [])

    def test_settings_links_to_the_page(self):
        self.assertContains(self.client.get(reverse('settings-home')), reverse('connected-apps'))
        steps = self.client.get(reverse('connected-apps'))
        self.assertContains(steps, 'id="connector-link"')
        self.assertContains(steps, 'Add custom connector')
        self.assertContains(steps, 'data-docs-path="25-connect-ai/"')

    def test_without_pro_there_is_no_link_to_copy(self):
        self.client.force_login(self.person('free', 'FREE'))
        page = self.client.get(reverse('connected-apps'))
        self.assertContains(page, 'needs TrackMyRupee Pro')
        self.assertNotContains(page, 'connector-copy')


class BetaListTests(TestCase):
    def test_a_list_that_cannot_be_read_allows_nobody(self):
        for value, expected in (('', '()'), ('3, 5', '(3, 5)'), ('me@example', '(0,)'), ('3;5', '(0,)')):
            with self.subTest(value):
                out = subprocess.run(
                    [sys.executable, '-c', 'from finance_tracker import settings; print(settings.MCP_ALLOWED_USER_IDS)'],
                    env={**os.environ, 'MCP_ALLOWED_USER_IDS': value}, capture_output=True, text=True, check=True)
                self.assertEqual(out.stdout.strip().splitlines()[-1], expected)

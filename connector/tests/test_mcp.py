"""The /mcp address: who gets in, the two forms of the protocol, the limits and the record of calls."""
import json
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from oauth2_provider.models import get_access_token_model

from connector import limits, tools
from connector.models import ToolCall

from .test_connect import RESOURCE, SITE, Base

MODERN = '2026-07-28'


class McpBase(Base):
    def setUp(self):
        super().setUp()
        self.token = self.connect()['access_token']

    def post(self, body, token='', headers=None, **extra):
        token = self.token if token == '' else token
        headers = dict(headers or {})
        if token:
            headers['Authorization'] = f'Bearer {token}'
        return self.client.post('/mcp', body if isinstance(body, str) else json.dumps(body),
                                content_type='application/json', headers=headers, **extra)

    def rpc(self, method, params=None, modern=True, headers=None, **kwargs):
        params = dict(params or {})
        headers = dict(headers or {})
        if modern:
            params['_meta'] = {'io.modelcontextprotocol/protocolVersion': MODERN}
            headers = {'MCP-Protocol-Version': MODERN, 'Mcp-Method': method, **headers}
            if method == 'tools/call':
                headers.setdefault('Mcp-Name', params.get('name'))
        return self.post({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}, headers=headers, **kwargs)


class ProtocolTests(McpBase):
    def test_discover_list_and_call_as_claude_does(self):
        found = self.rpc('server/discover').json()['result']
        self.assertEqual(found['resultType'], 'complete')
        self.assertIn(MODERN, found['supportedVersions'])
        listed = self.rpc('tools/list').json()['result']['tools']
        self.assertEqual([t['name'] for t in listed], ['get_context', 'list_accounts', 'list_categories',
                                                       'search_transactions', 'spending_summary', 'get_budget_status'])
        self.assertTrue(listed[0]['annotations']['readOnlyHint'])
        called = self.rpc('tools/call', {'name': 'get_context', 'arguments': {}}).json()['result']
        self.assertFalse(called['isError'])
        data = json.loads(called['content'][0]['text'])
        self.assertEqual(data['today'], timezone.localtime().date().isoformat())
        self.assertLessEqual(data['budget_month']['start'], data['today'])
        self.assertGreaterEqual(data['budget_month']['end'], data['today'])

    def test_the_older_form_opens_with_initialize(self):
        opened = self.rpc('initialize', {'protocolVersion': '2025-06-18'}, modern=False).json()['result']
        self.assertEqual(opened['protocolVersion'], '2025-06-18')
        self.assertNotIn('resultType', opened)
        note = self.post({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
        self.assertEqual(note.status_code, 202)
        self.assertEqual(self.rpc('ping', modern=False).json()['result'], {})

    def test_what_is_not_understood_is_refused(self):
        unknown = self.rpc('resources/list')
        self.assertEqual((unknown.status_code, unknown.json()['error']['code']), (404, -32601))
        version = self.post({'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}, headers={'MCP-Protocol-Version': '2031-01-01'})
        self.assertEqual(version.json()['error']['code'], -32022)
        self.assertEqual(self.rpc('ping', headers={'Mcp-Method': 'tools/list'}).json()['error']['code'], -32020)
        self.assertEqual(self.rpc('tools/call', {'name': 'delete_everything'}).json()['error']['code'], -32602)
        self.assertEqual(self.post('{not json').json()['error']['code'], -32700)
        self.assertEqual(self.post('[1, 2]').json()['error']['code'], -32600)
        self.assertEqual(self.post('x' * (64 * 1024 + 1)).status_code, 413)
        self.assertEqual(self.client.get('/mcp').status_code, 405)

    def test_another_websites_page_cannot_call_it(self):
        self.assertEqual(self.rpc('ping', headers={'Origin': 'https://evil.example'}).status_code, 403)
        self.assertEqual(self.rpc('ping', headers={'Origin': 'https://claude.ai'}).status_code, 200)


class WhoGetsInTests(McpBase):
    def refused(self, response):
        self.assertEqual(response.status_code, 401)
        self.assertIn(f'resource_metadata="{SITE}/.well-known/oauth-protected-resource/mcp"', response['WWW-Authenticate'])

    def test_no_token_wrong_token_and_expired_token(self):
        self.refused(self.rpc('tools/list', token=None))
        self.refused(self.rpc('tools/list', token='made-up'))
        get_access_token_model().objects.update(expires=timezone.now() - timedelta(seconds=1))
        self.refused(self.rpc('tools/list'))

    def test_a_token_for_another_address_or_for_none_is_refused(self):
        for resource in (['https://evil.example/mcp'], []):
            with self.subTest(resource=resource):
                get_access_token_model().objects.update(resource=resource)
                self.refused(self.rpc('tools/list'))
        get_access_token_model().objects.update(resource=[RESOURCE])
        self.assertEqual(self.rpc('tools/list').status_code, 200)

    def test_a_signed_in_browser_without_a_token_gets_nothing(self):
        self.client.force_login(self.user)
        self.refused(self.rpc('tools/list', token=None))

    def test_access_ends_the_moment_pro_does(self):
        def change(**fields):
            for key, value in fields.items():
                setattr(self.user.profile, key, value)
            self.user.profile.save()
        cases = {
            'lapsed': {'subscription_end_date': timezone.now() - timedelta(minutes=1)},
            'downgraded': {'tier': 'PLUS', 'subscription_end_date': None},
            'free': {'tier': 'FREE'},
            'consent withdrawn': {'tier': 'PRO', 'consent_granted': False},
        }
        for name, fields in cases.items():
            with self.subTest(name):
                change(**fields)
                for method in ('server/discover', 'tools/list'):
                    self.assertEqual(self.rpc(method).status_code, 403)
                self.assertEqual(self.rpc('tools/call', {'name': 'get_context'}).status_code, 403)
        change(tier='PRO', consent_granted=True, subscription_end_date=None)
        self.assertEqual(self.rpc('tools/list').status_code, 200)

    def test_off_the_beta_list_switched_off_or_disabled_account(self):
        with override_settings(MCP_ALLOWED_USER_IDS=(self.user.pk + 1,)):
            self.assertEqual(self.rpc('tools/list').status_code, 403)
        with override_settings(MCP_ENABLED=False):
            self.assertEqual(self.rpc('tools/list').status_code, 404)
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.rpc('tools/list').status_code, 403)

    def test_a_tool_for_something_not_ticked_is_hidden_and_refused(self):
        secret = tools.Tool('list_secret', 'Secret', 'x', lambda user, args: ({'x': 1}, 1), ('budgets',))
        get_access_token_model().objects.update(scope='accounts')
        with patch.object(tools, 'TOOLS', [*tools.TOOLS, secret]):
            self.assertNotIn('list_secret', self.rpc('tools/list').content.decode())
            result = self.rpc('tools/call', {'name': 'list_secret'}).json()['result']
        self.assertTrue(result['isError'])
        self.assertNotIn('"x":1', result['content'][0]['text'])


class LimitTests(McpBase):
    def test_too_many_calls_in_a_minute(self):
        with patch('connector.protocol.CALLS_PER_MINUTE', 3):
            codes = [self.rpc('ping').status_code for _ in range(4)]
        self.assertEqual(codes, [200, 200, 200, 429])

    def test_only_two_at_once_for_one_person_and_four_in_all(self):
        with limits.slot(self.user.pk), limits.slot(self.user.pk):
            response = self.rpc('ping')
            self.assertEqual((response.status_code, response['Retry-After']), (429, '60'))
        with limits.slot(-1), limits.slot(-1), limits.slot(-2), limits.slot(-2):
            self.assertEqual(self.rpc('ping').status_code, 429)
        self.assertEqual(self.rpc('ping').status_code, 200)
        self.assertFalse(limits._running)

    def test_an_answer_that_is_too_long_or_fails_says_so_without_the_details(self):
        def broken(user, args):
            raise RuntimeError('secret detail')
        for run, outcome in ((lambda u, a: ({'x': 'y' * 30_000}, 1), ToolCall.LIMITED), (broken, ToolCall.ERROR)):
            with self.subTest(outcome), patch.object(tools, 'TOOLS', [tools.Tool('t', 'T', 'x', run)]), \
                    patch('connector.protocol.log'):
                result = self.rpc('tools/call', {'name': 't'}).json()['result']
                self.assertTrue(result['isError'])
                self.assertNotIn('secret detail', result['content'][0]['text'])
                self.assertEqual(ToolCall.objects.first().outcome, outcome)


class RecordTests(McpBase):
    def test_each_tool_call_is_recorded_and_old_records_are_removed(self):
        old = ToolCall.objects.create(user=self.user, tool='get_context')
        ToolCall.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=91))
        cache.delete('connector:audit-purged')
        self.rpc('tools/call', {'name': 'get_context'})
        call = ToolCall.objects.get()
        self.assertEqual((call.user, call.app, call.tool, call.rows, call.outcome), (self.user, 'Claude', 'get_context', 1, 'ok'))

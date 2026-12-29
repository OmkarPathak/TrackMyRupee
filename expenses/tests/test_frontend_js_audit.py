import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from unittest import skipUnless

NODE = shutil.which('node')

HARNESS = r"""
const vm = require('vm');
const fs = require('fs');
const code = fs.readFileSync(process.argv[2], 'utf8');
const handlers = {};
const log = { shown: [], opened: [], focused: 0, navigated: [], fetched: [] };
let answer = null;
const mkClient = (url) => ({
  url,
  focus() { log.focused++; return Promise.resolve(this); },
  navigate(u) { log.navigated.push(u); return Promise.resolve(this); },
});
let windowClients = [];
const sandbox = {
  URL, console, Promise, Date,
  fetch: (u, o) => { log.fetched.push([u, JSON.parse(o.body)]); return answer ? Promise.resolve({ ok: true, json: () => Promise.resolve(answer) }) : Promise.reject(new Error('offline')); },
  self: {
    location: { origin: 'https://app.example' },
    addEventListener: (n, fn) => { handlers[n] = fn; },
    registration: { showNotification: (t, o) => { log.shown.push([t, o]); return Promise.resolve(); } },
    skipWaiting() {}, clients: {},
  },
  caches: {},
  clients: {
    matchAll: () => Promise.resolve(windowClients),
    openWindow: (u) => { log.opened.push(u); return Promise.resolve(); },
  },
};
vm.createContext(sandbox);
vm.runInContext(code, sandbox);
const run = async (scenario) => {
  const waits = [];
  const ev = Object.assign({ waitUntil: (p) => waits.push(p) }, scenario.event);
  if (scenario.push) ev.data = { json: () => scenario.push };
  if (scenario.event.notification) ev.notification = { close() {}, data: scenario.event.notification.data };
  windowClients = (scenario.clients || []).map(mkClient);
  answer = scenario.answer || null;
  handlers[scenario.type](ev);
  await Promise.all(waits);
};
(async () => {
  for (const sc of JSON.parse(process.argv[3])) { await run(sc); }
  console.log(JSON.stringify(log));
})();
"""


@skipUnless(NODE, 'node is not installed')
class ServiceWorkerBehaviourTest(TestCase):
    def run_sw(self, scenarios):
        js = self.client.get(reverse('service-worker')).content.decode()
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'sw.js').write_text(js)
            Path(tmp, 'h.js').write_text(HARNESS)
            out = subprocess.run([NODE, str(Path(tmp, 'h.js')), str(Path(tmp, 'sw.js')), json.dumps(scenarios)],
                                 capture_output=True, text=True, timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_push_without_payload_still_shows_a_notification(self):
        log = self.run_sw([{'type': 'push', 'event': {}}])
        self.assertEqual(len(log['shown']), 1)
        self.assertEqual(log['shown'][0][0], 'TrackMyRupee Notification')

    def test_click_external_url_is_not_followed(self):
        log = self.run_sw([{'type': 'notificationclick',
                            'event': {'notification': {'data': {'url': 'https://evil.example/phish'}}}}])
        self.assertEqual(log['opened'], ['https://app.example/'])

    def test_click_same_origin_opens_target(self):
        log = self.run_sw([{'type': 'notificationclick',
                            'event': {'notification': {'data': {'url': '/expenses/?x=1'}}}}])
        self.assertEqual(log['opened'], ['https://app.example/expenses/?x=1'])

    def test_click_focuses_window_already_on_target(self):
        log = self.run_sw([{'type': 'notificationclick',
                            'event': {'notification': {'data': {'url': '/expenses/'}}},
                            'clients': ['https://app.example/expenses/']}])
        self.assertEqual(log['opened'], [])
        self.assertEqual(log['navigated'], [])
        self.assertEqual(log['focused'], 1)

    def test_click_navigates_other_open_window(self):
        log = self.run_sw([{'type': 'notificationclick',
                            'event': {'notification': {'data': {'url': '/goals/'}}},
                            'clients': ['https://app.example/']}])
        self.assertEqual(log['navigated'], ['https://app.example/goals/'])

    def test_click_without_data_goes_home(self):
        log = self.run_sw([{'type': 'notificationclick', 'event': {'notification': {}}}])
        self.assertEqual(log['opened'], ['https://app.example/'])

    REMINDER = {'head': 'How was today?', 'body': 'Nothing logged yet.', 'icon': '/i.png', 'url': '/day-check/?day=2026-12-24', 'tag': 'day-check-2026-12-24',
                'actions': [{'action': 'nothing', 'title': 'Spent nothing'}, {'action': 'add', 'title': 'Add one'}],
                'day_check': {'answer_url': '/api/day-check/answer/', 'token': 'tok', 'add_url': '/day-check/?day=2026-12-24&add=1',
                              'failed': {'head': "We couldn't save that", 'body': 'Tap to open the app.'}}}

    def tap(self, action, answer=None):
        shown = self.run_sw([{'type': 'push', 'event': {'data': 'x'}, 'push': self.REMINDER}])['shown'][0]
        self.assertEqual(shown[1]['actions'], self.REMINDER['actions'])
        return self.run_sw([{'type': 'notificationclick', 'answer': answer,
                             'event': {'action': action, 'notification': {'data': shown[1]['data']}}}])

    def test_spent_nothing_is_answered_without_opening_the_app(self):
        log = self.tap('nothing', {'notification': {'head': 'Thursday is filled', 'body': '24 of 24', 'tag': 'day-check-2026-12-24'}})
        self.assertEqual(log['fetched'], [['https://app.example/api/day-check/answer/', {'token': 'tok', 'on': True}]])
        self.assertEqual((log['shown'][0][0], log['shown'][0][1]['tag'], log['shown'][0][1]['icon']), ('Thursday is filled', 'day-check-2026-12-24', '/i.png'))
        self.assertEqual(log['opened'], [])

    def test_undo_takes_it_back(self):
        self.assertEqual(self.tap('undo', {'notification': {'head': 'How was today?'}})['fetched'][0][1], {'token': 'tok', 'on': False})

    def test_an_answer_that_could_not_be_saved_says_so_and_leads_to_the_app(self):
        log = self.tap('nothing')
        self.assertEqual((log['shown'][0][0], log['shown'][0][1]['data']['url']), ("We couldn't save that", '/day-check/?day=2026-12-24'))

    def test_add_one_and_a_plain_tap_open_the_check_in(self):
        self.assertEqual(self.tap('add')['opened'], ['https://app.example/day-check/?day=2026-12-24&add=1'])
        self.assertEqual(self.tap('')['opened'], ['https://app.example/day-check/?day=2026-12-24'])

    ALERT = {'head': 'An EMI is due today', 'body': 'Did it go out?', 'icon': '/i.png', 'url': '/loans/7/', 'tag': 'alert-9',
             'actions': [{'action': 'record', 'title': 'Yes, record it'}, {'action': 'tomorrow', 'title': 'Tomorrow'}],
             'alert': {'answer_url': '/api/alerts/answer/', 'token': 'tok', 'failed': {'head': "We couldn't save that", 'body': 'Tap to open the app.'}}}

    def tap_alert(self, action, answer=None):
        shown = self.run_sw([{'type': 'push', 'event': {'data': 'x'}, 'push': self.ALERT}])['shown'][0]
        self.assertEqual(shown[1]['actions'], self.ALERT['actions'])
        return self.run_sw([{'type': 'notificationclick', 'answer': answer, 'event': {'action': action, 'notification': {'data': shown[1]['data']}}}])

    def test_an_emi_is_recorded_without_opening_the_app(self):
        for action in ('record', 'tomorrow'):
            log = self.tap_alert(action, {'notification': {'head': 'EMI recorded', 'body': '', 'tag': 'alert-9'}})
            self.assertEqual(log['fetched'], [['https://app.example/api/alerts/answer/', {'token': 'tok', 'do': action}]])
            self.assertEqual((log['shown'][0][0], log['opened']), ('EMI recorded', []))

    def test_an_alert_that_could_not_be_answered_leads_to_the_app(self):
        log = self.tap_alert('record')
        self.assertEqual((log['shown'][0][0], log['shown'][0][1]['data']['url']), ("We couldn't save that", '/loans/7/'))
        self.assertEqual(self.tap_alert('')['opened'], ['https://app.example/loans/7/'])
        self.assertEqual(self.tap_alert('open')['opened'], ['https://app.example/loans/7/'])

    def test_stale_duplicate_worker_file_is_gone(self):
        self.assertFalse(Path(settings.BASE_DIR, 'static', 'js', 'service-worker.js').exists())


class EscapingSourceTest(TestCase):
    """Guards against raw interpolation of user-entered labels in innerHTML templates."""

    def read(self, *parts):
        return Path(settings.BASE_DIR, *parts).read_text()

    def test_filter_toolbar_escapes_option_labels_and_values(self):
        js = self.read('static', 'js', 'tmr_filter.js')
        self.assertIn('function escapeHtml', js)
        for raw in ('${opt.label}', '${opt.value}', '${labelText}', '${valText}', '${f.label}', '${opt.key}'):
            self.assertNotIn(raw, js, raw)

    def test_home_tooltip_escapes_labels(self):
        html = self.read('templates', 'home.html')
        for raw in ('tooltip-label">${label}', 'tooltip-label">${ev.subtype}', 'tooltip-header">${title}'):
            self.assertNotIn(raw, html, raw)

    def test_fund_search_escapes_scheme_name(self):
        html = self.read('templates', 'expenses', 'holding_list.html')
        self.assertNotIn('">${item.scheme_name}', html)


@skipUnless(NODE, 'node is not installed')
class FilterEscapeHelperTest(TestCase):
    def test_escape_html_function(self):
        js = Path(settings.BASE_DIR, 'static', 'js', 'tmr_filter.js').read_text()
        fn = re.search(r'function escapeHtml\(value\) \{.*?\n\}', js, re.S).group(0)
        script = fn + "\nconsole.log(escapeHtml('<img src=x onerror=\"a\">&\\''));"
        out = subprocess.run([NODE, '-e', script], capture_output=True, text=True, timeout=10)
        self.assertEqual(out.stdout.strip(), "&lt;img src=x onerror=&quot;a&quot;&gt;&amp;&#39;")

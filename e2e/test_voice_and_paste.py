"""The microphone and the paste button, wherever there is a line to type: the expense page, its sheet, Add income and Move Money."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import Category

# A stand-in for the browser's speech recognition: window.heard decides what it does.
FAKE_SPEECH = """
window.speech = [];
window.webkitSpeechRecognition = window.SpeechRecognition = function () {
  var me = this; window.speech.push(me); me.stopped = false;
  me.abort = function () { me.stopped = true; };
  me.start = function () {
    me.lang_used = me.lang;
    if (window.heard === undefined) return;                       // still listening
    setTimeout(function () {
      if (me.stopped) return;
      if (window.heard.error) { if (me.onerror) me.onerror({ error: window.heard.error }); }
      else if (window.heard.text) me.onresult({ results: [[{ transcript: window.heard.text }]] });
      if (me.onend) me.onend();
    }, 30);
  };
};
"""
MONEY = '#tmr-money-sheet [data-kind]:not([hidden]) '
PLACES = {
    'page': {'line': '#tmr-quick-input', 'mic': '#tmr-mic', 'paste': '#tmr-paste', 'message': '#tmr-voice-msg', 'sum': '#tmr-sum-amount', 'say': 'Food 250 cash.', 'shown': '₹250'},
    'expense': {'line': '#tmr-quick-input', 'mic': '#tmr-mic', 'paste': '#tmr-paste', 'message': '#tmr-voice-msg', 'sum': '#tmr-sum-amount', 'say': 'Food 250 cash.', 'shown': '₹250'},
    'income': {'line': MONEY + '[data-line]', 'mic': MONEY + '[data-mic]', 'paste': MONEY + '[data-paste]', 'message': MONEY + '[data-notice]', 'sum': MONEY + '[data-sum]',
               'say': 'Salary 85,000.', 'shown': '₹85,000'},
    'move': {'line': MONEY + '[data-line]', 'mic': MONEY + '[data-mic]', 'paste': MONEY + '[data-paste]', 'message': MONEY + '[data-notice]', 'sum': MONEY + '[data-sum]',
             'say': '2,000 HDFC to cash', 'shown': '₹2,000'},
}


class VoiceAndPasteTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('talker')
        Category.objects.get_or_create(user=self.user, name='Food')
        make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 25000)
        make_account(self.user, 'Pocket Cash', 'CASH_WALLET', 500)

    def places(self, speech=FAKE_SPEECH):
        """Every place, on a phone, opened the way a person opens it."""
        for name, at in PLACES.items():
            page = self.new_page(self.user, phone=True)
            if speech:
                page.add_init_script(speech)
            page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
            self.open_place(page, name)
            with self.subTest(place=name):
                yield name, page, at
            page.context.close()

    def open_place(self, page, name):
        if name == 'page':
            self.open(page, reverse('expense-create'))
        else:
            self.open(page, reverse('income-list'))
            page.click('[data-bs-target="#addActionsSheet"]')
            page.click('#addActionsSheet.show ' + ('[data-day-drawer]' if name == 'expense' else f'[data-money-sheet="{name}"]'))
            page.wait_for_selector('.dayd.show:not(.showing)')
        page.wait_for_selector(PLACES[name]['mic'], state='visible')

    def test_examples_are_not_called_yours(self):
        for name, page, _at in self.places():
            if name != 'move':                                               # (moves have no examples)
                self.assertEqual(page.locator('.tmr-usual__label:visible').inner_text().strip(), 'Try one of these')

    def test_what_is_said_is_read(self):
        for _name, page, at in self.places():
            page.evaluate('text => { window.heard = { text: text } }', at['say'])
            page.click(at['mic'])
            page.wait_for_selector(at['sum'], state='visible')
            self.assertEqual(page.inner_text(at['sum']), at['shown'])
            self.assertEqual(page.input_value(at['line']), at['say'])
            self.assertEqual(page.evaluate('window.speech[0].lang_used'), 'en-IN')
            self.assertEqual(page.get_attribute(at['mic'], 'aria-pressed'), 'false')
            self.assertFalse(page.is_visible(at['message']))

    def test_when_it_does_not_work_it_says_so(self):
        for _name, page, at in self.places():
            for heard, words in (({'error': 'no-speech'}, "didn't hear"), ({}, "didn't hear"), ({'error': 'not-allowed'}, 'blocked'),
                                 ({'error': 'network'}, "isn't available"), ({'error': 'audio-capture'}, "isn't available")):
                page.evaluate('heard => { window.heard = heard }', heard)
                page.click(at['mic'])
                page.wait_for_selector(f'{at["message"]}:has-text("{words}")', state='visible')
                self.assertEqual(page.get_attribute(at['mic'], 'aria-pressed'), 'false')
            page.fill(at['line'], 'x')                                       # typing takes the message away
            self.assertFalse(page.is_visible(at['message']))

    def test_listening_stops_on_a_second_tap_on_typing_and_on_closing(self):
        for name, page, at in self.places():
            for stop in (lambda: page.click(at['mic']), lambda: page.fill(at['line'], 'tea')):
                page.fill(at['line'], '')
                page.click(at['mic'])
                self.assertEqual(page.get_attribute(at['mic'], 'aria-pressed'), 'true')
                self.assertIn('Listening', page.get_attribute(at['line'], 'placeholder'))
                stop()
                self.assertEqual(page.get_attribute(at['mic'], 'aria-pressed'), 'false')
                self.assertNotIn('Listening', page.get_attribute(at['line'], 'placeholder'))
                self.assertTrue(page.evaluate('window.speech[window.speech.length - 1].stopped'))
            if name != 'page':
                page.click(at['mic'])
                page.click('.dayd.show .dayd-close')
                page.wait_for_selector('.dayd.show', state='hidden')
                self.assertTrue(page.evaluate('window.speech[window.speech.length - 1].stopped'))

    def test_without_speech_in_the_browser_the_keyboard_is_offered(self):
        for _name, page, at in self.places(speech='delete window.SpeechRecognition; delete window.webkitSpeechRecognition; '
                                                  'Object.defineProperty(window, "webkitSpeechRecognition", { value: undefined });'):
            page.click(at['mic'])
            page.wait_for_selector(f'{at["message"]}:has-text("microphone on your keyboard")', state='visible')
            self.assertTrue(page.eval_on_selector(at['line'], 'e => e === document.activeElement'))

    def test_what_was_copied_is_read(self):
        for name, page, at in self.places():
            page.evaluate('() => navigator.clipboard.writeText("  ")')
            page.click(at['paste'])
            page.wait_for_selector(f'{at["message"]}:has-text("clipboard is empty")', state='visible')
            copied = {'income': 'Rs 85,000.00 credited to your A/c XX1234\non 27-12-26 by NEFT.', 'move': ' 2000 hdfc\nto cash '}.get(name, 'Food\n 250   cash')
            page.evaluate('text => navigator.clipboard.writeText(text)', copied)
            page.click(at['paste'])
            page.wait_for_selector(at['sum'], state='visible')
            self.assertEqual(page.inner_text(at['sum']), at['shown'])
            self.assertEqual(page.input_value(at['line']), ' '.join(copied.split()))
            self.assertFalse(page.is_visible(at['message']))

    def test_the_message_stays_when_the_forms_data_comes_in_later(self):
        """On a slow connection a person taps Paste before the accounts and categories are there."""
        page, held = self.new_page(self.user, phone=True), []
        page.add_init_script('navigator.clipboard.readText = () => Promise.reject(new Error("no"));')
        page.route('**' + reverse('expense-composer-data'), held.append)
        self.open_place(page, 'page')
        page.click('#tmr-paste')
        page.wait_for_selector('#tmr-voice-msg', state='visible')
        with page.expect_response('**' + reverse('expense-composer-data')):
            for route in held:
                route.continue_()
        page.wait_for_function("getComputedStyle(document.getElementById('tmr-usual').parentNode).visibility === 'visible'")      # (drawn)
        self.assertTrue(page.is_visible('#tmr-voice-msg'))

    def test_a_clipboard_that_may_not_be_read(self):
        for _name, page, at in self.places(speech='navigator.clipboard.readText = () => Promise.reject(new Error("no"));'):
            page.click(at['paste'])
            page.wait_for_selector(f'{at["message"]}:has-text("choose Paste instead")', state='visible')

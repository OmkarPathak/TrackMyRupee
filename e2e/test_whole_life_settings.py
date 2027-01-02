"""Getting in, an assistant that adds entries, the reminders and the home page: see test_whole_life.py for how these journeys work."""
import json
import re
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from oauth2_provider.cimd import SafeMetadataFetcher

from connector.tests import test_connect as claude
from connector.tests.test_mcp import MODERN
from e2e import test_alerts_journeys
from e2e.test_whole_life import EMAIL, NEW_PASSWORD, PASSWORD, Person
from expenses.models import Account, Expense, Income, Notification, Transfer, UserProfile
from expenses.templatetags.digit_filters import compact_amount


class SettingsTests(Person):
    STEPS = ('password_forgotten', 'an_email_to_confirm', 'an_assistant_is_let_in', 'it_adds_entries', 'one_is_undone_and_it_is_sent_away', 'detailed_figures',
             'the_home_page_in_their_order', 'each_kind_of_reminder', 'not_now_and_done', 'pro_ends_for_the_assistant', 'consent_is_withdrawn')

    def test_settings_and_connections(self):
        cache.clear()                                                # (how often a mail may be asked for is counted there)
        fetch = patch.object(SafeMetadataFetcher, 'fetch', return_value=(dict(claude.CLAUDE), 3600))      # what Claude says about itself
        fetch.start()
        self.addCleanup(fetch.stop)
        with override_settings(MCP_ENABLED=True, MCP_WRITES_ENABLED=True, MCP_ALLOWED_USER_IDS=(), MCP_WRITE_USER_IDS=(), SITE_URL=self.live_server_url,
                               DEBUG=True):                          # (this site has no https here)
            self.settle_in('PRO', HDFC_Bank=100000, Axis_Savings=20000)
            self.live()

    # -- 1. Getting in ------------------------------------------------------------
    def mailed(self, address, path):
        """The link of the last mail to somebody."""
        self.wait_until(lambda: any(address in m.to for m in mail.outbox), 'no mail was sent')
        letter = [m for m in mail.outbox if address in m.to][-1]
        return re.search(rf'https?://[^/\s]+({path}\S+)', letter.body).group(1)

    def password_forgotten(self):
        page = self.page
        self.sign_out()
        self.open(page, '/accounts/login/')
        page.locator('a[href*="password/reset"]').first.click()
        page.wait_for_url('**/accounts/password/reset/')
        page.fill('input[name="email"]', EMAIL)
        page.click('form.password_reset button[type="submit"]')
        page.wait_for_url('**/password/reset/done/')
        self.open(page, self.mailed(EMAIL, '/accounts/password/reset/key/'))
        for box in ('password1', 'password2'):
            page.fill(f'input[name="{box}"]', NEW_PASSWORD)
        page.click('form.password_reset button[type="submit"]')
        page.wait_for_url('**/password/reset/key/done/')
        self.sign_in(PASSWORD)
        page.wait_for_selector('text=not correct')
        self.sign_in(NEW_PASSWORD)
        page.wait_for_url(lambda url: '/accounts/login' not in url)

    def an_email_to_confirm(self):
        """Somebody new, where an address has to be confirmed first: nothing opens before the link in the mail does."""
        page, address = self.new_page(), 'ravi.whole.life@example.com'
        with override_settings(ACCOUNT_EMAIL_VERIFICATION='mandatory'):
            self.open(page, '/accounts/signup/')
            page.fill('input[name="email"]', address)
            for box in ('password1', 'password2'):
                page.fill(f'input[name="{box}"]', PASSWORD)
            page.click('#btn_continue')
            page.wait_for_selector('#consent_section', state='visible')
            for box in ('[name=consent_transactions]', '[name=consent_device]', '#id_confirm_age'):
                page.check(box)
            page.click('#btn_submit_consent')
            page.wait_for_url('**/accounts/confirm-email/')
            self.open(page, reverse('expense-list'))
            self.assertIn('/accounts/login', page.url)
            self.open(page, self.mailed(address, '/accounts/confirm-email/'))
            confirm = page.locator('form[action*="confirm-email"] button[type="submit"]:visible')
            if confirm.count():
                with page.expect_navigation():
                    confirm.first.click()
            self.assertTrue(User.objects.get(email=address).emailaddress_set.get().verified)
            if '/accounts/login' in page.url:
                page.fill('input[name="login"]', address)
                page.fill('input[name="password"]', PASSWORD)
                page.locator('form button[type="submit"]:visible').first.click()
            page.wait_for_url('**/onboarding**')
        page.context.close()

    # -- 2. Claude ----------------------------------------------------------------------
    def connect(self, add=True):
        """Claude opens the consent page in the browser; what the person allows is what its token can do."""
        page = self.page
        sent_to = []

        def back_to_claude(route):
            """Where the app sends the browser is noted, not opened (a route for claude.ai itself would not see a redirect to it)."""
            if route.request.method != 'POST':
                return route.fallback()
            sent_to.append(route.fetch(max_redirects=0).headers['location'])
            route.fulfill(status=204)
        page.context.route(lambda url: urlsplit(url).path == reverse('oauth-authorize'), back_to_claude)
        self.go('oauth-authorize', '?' + urlencode({
            'response_type': 'code', 'client_id': claude.CLIENT_ID, 'redirect_uri': claude.CALLBACK, 'state': 'xyz', 'code_challenge': claude.CHALLENGE,
            'code_challenge_method': 'S256', 'resource': self.live_server_url + '/mcp', 'scope': 'accounts transactions budgets add'}))
        self.shows('Connect Claude?')
        self.assertFalse(page.is_checked('#share-add'))              # adding is something they turn on themselves
        if add:
            page.check('#share-add')
        page.get_by_role('button', name='Allow').click()
        self.wait_until(lambda: sent_to, 'the browser was not sent back to Claude')
        page.context.unroute_all()
        self.assertTrue(sent_to[0].startswith(claude.CALLBACK), sent_to)
        code = parse_qs(urlsplit(sent_to[0]).query)['code'][0]
        answer = Client().post(reverse('oauth-token'), {'client_id': claude.CLIENT_ID, 'resource': self.live_server_url + '/mcp', 'grant_type': 'authorization_code',
                                                        'code': code, 'redirect_uri': claude.CALLBACK, 'code_verifier': claude.VERIFIER})
        self.assertEqual(answer.status_code, 200, answer.content)
        self.token = answer.json()['access_token']

    def asks(self, tool, **arguments):
        """What Claude gets back; the status when it is not let in at all."""
        answer = Client().post('/mcp', json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {
            'name': tool, 'arguments': arguments, '_meta': {'io.modelcontextprotocol/protocolVersion': MODERN}}}), content_type='application/json', headers={
                'Authorization': f'Bearer {self.token}', 'MCP-Protocol-Version': MODERN, 'Mcp-Method': 'tools/call', 'Mcp-Name': tool})
        if answer.status_code != 200:
            return answer.status_code
        result = answer.json()['result']
        text = result['content'][0]['text']
        return {'error': text} if result['isError'] else json.loads(text)

    def an_assistant_is_let_in(self):
        self.connect(add=False)                                      # reading only at first
        self.assertIn(self.bank, json.dumps(self.asks('list_accounts')))
        self.assertNotIn('Neighbour', json.dumps(self.asks('list_accounts')))
        refused = self.asks('add_expense', amount=450, category='Food', account=self.bank)
        self.assertFalse(isinstance(refused, dict) and refused.get('saved'), refused)
        self.assertFalse(self.mine(Expense).exists())
        self.connect()

    def it_adds_entries(self):
        lunch = self.asks('add_expense', amount=450, category='Food', account=self.bank, description='Lunch')
        self.assertTrue(lunch['saved'], lunch)
        self.assertTrue(self.asks('add_income', amount=80000, income_type='Salary', account=self.bank)['saved'])
        self.assertTrue(self.asks('add_transfer', amount=5000, from_account=self.bank, to_account='Axis Savings')['saved'])
        self.books[self.bank] += 80000 - 450 - 5000
        self.books['Axis Savings'] += 5000
        self.check_books()
        for account in ('Neighbour Bank', 'A bank they do not have'):         # somebody else's account is as unknown as one that does not exist
            self.assertIn('No account has that name', self.asks('add_expense', amount=9, category='Food', account=account)['error'])
        self.assertIn('error', self.asks('undo_entry', entry_id=str(Expense.objects.get(user=self.neighbour).uuid)))
        self.go('expense-list')
        self.shows('Lunch')
        self.lunch = lunch['entry_id']

    def one_is_undone_and_it_is_sent_away(self):
        page = self.page
        self.asks('undo_entry', entry_id=self.lunch)                 # Claude takes one back, the person another
        self.books[self.bank] += 450
        self.check_books()
        self.go('connected-apps')
        page.locator('.tx-row:visible, tr:visible', has_text='5,000').get_by_role('button', name='Undo').click()
        dialog = page.locator('#deleteModal.show')
        if dialog.count():
            dialog.locator('#deleteModalConfirmBtn').click()
        self.wait_until(lambda: not self.mine(Transfer, is_deleted=False).exists(), 'the transfer was not undone')
        self.books[self.bank] += 5000
        self.books['Axis Savings'] -= 5000
        self.check_books()
        self.go('connected-apps')
        with page.expect_navigation():
            page.get_by_role('button', name='Disconnect').click()
        self.assertEqual(self.asks('list_accounts'), 401)
        self.assertEqual(self.mine(Income, is_deleted=False).get().amount, 80000)          # what it added stays

    # -- 3. The two dashboards --------------------------------------------------------------
    def view(self, name):
        UserProfile.objects.filter(user=self.me).update(dashboard_view=name)

    def detailed_figures(self):
        page = self.page
        self.add_expense('food 1500 hdfc', 1500)
        self.add_expense('travel 300 hdfc', 300, category='Travel')
        worth = self.net_worth()
        self.view('DETAILED')
        self.go('home')
        if self.phone:                                                # (a phone says the same three in its own layout, a lakh and over in short)
            page.wait_for_selector('#home-phone-networth a')
            places = (('#home-phone-networth strong', compact_amount(worth, '₹')), ('#home-phone .pr-stats a:has-text("Income") strong', '80000'),
                      ('#home-phone-spent', '1800'))
        else:
            page.wait_for_selector('#nw-available-cash')
            places = (('#bento-card-networth', f'{worth:.0f}'), ('#bento-card-income', '80000'), ('#bento-card-spent', '1800'))
        for place, amount in places:
            amount = amount.replace(',', '')
            self.wait_until(lambda place=place, amount=amount: amount in re.sub(r'[,\s]', '', page.inner_text(place)),
                            f'{place} does not say {amount}: {page.inner_text(place)}')

    def the_home_page_in_their_order(self):
        page = self.page
        self.view('SIMPLE')
        self.go('home')
        cards = "[...document.querySelectorAll('#simple-recent, #bento-card-networth, #simple-goals')].map(e => e.id)"
        self.assertEqual(page.evaluate(cards), ['simple-recent', 'bento-card-networth', 'simple-goals'])
        self.go('profile-settings', '#home')
        page.wait_for_selector('#home-form', state='visible')
        page.focus('.hp-item:has(#hp-on-goals) [data-hp-grip]')
        for _ in range(3):
            page.keyboard.press('ArrowUp')
        page.uncheck('#hp-on-net_worth')
        with page.expect_navigation():
            page.click('#home-form button.btn-action-primary')
        page.wait_for_url('**/settings/profile/#home')
        self.go('home')
        self.assertEqual(page.evaluate(cards), ['simple-goals', 'simple-recent'])

    # -- 4. Reminders ---------------------------------------------------------------------------
    GROUPS = {'bills': {'short', 'bills', 'emi'}, 'cards': {'card'}, 'budgets': {'budget'}, 'checks': {'price', 'duplicate'}, 'savings': {'deposit', 'goal'}}
    seed, scheduled, spend, morning = (getattr(test_alerts_journeys.Journeys, name) for name in ('seed', 'scheduled', 'spend', 'morning'))

    def told_about(self):
        Notification.objects.filter(user=self.me).delete()
        self.morning()
        return set(self.mine(Notification).values_list('kind', flat=True))

    def switch(self, group, on):
        self.go('profile-settings')
        if not self.phone:                                            # (a phone has them all on one page)
            self.page.click('[data-set-link=alerts]')
        box = self.page.locator(f'#id_alert_{group}')
        self.assertEqual(box.is_checked(), not on)
        box.click()
        self.page.get_by_role('button', name='Save changes').locator('visible=true').click()
        self.wait_until(lambda: self.me.profile.alert_prefs.get(group) is on, f'{group} was not switched')

    def each_kind_of_reminder(self):
        """Everything that can happen has happened to them. Each switch silences its own reminders and no others."""
        self.user = self.me
        self.seed_records()
        everything = self.told_about()
        self.assertLessEqual(set().union(*self.GROUPS.values()), everything)
        for group, kinds in self.GROUPS.items():
            self.switch(group, False)
            self.assertEqual(everything - self.told_about(), kinds, group)
            self.switch(group, True)
        self.assertEqual(self.told_about(), everything)

    def seed_records(self):
        """The records are made at once rather than typed (each kind is typed in another journey): the books start from there."""
        self.mine(Account, name=self.bank).update(name='Everyday Bank')
        self.seed()
        self.bank = 'Everyday Bank'
        self.books = dict(self.mine(Account).values_list('name', 'balance'))

    def not_now_and_done(self):
        page = self.new_page(self.me, phone=True)                    # (the buttons are on the phone's list)
        self.open(page, reverse('notification-list'))
        row = page.locator('[data-alert]', has_text='Regalia')
        row.get_by_role('button', name='Remind me tomorrow').click()
        page.wait_for_selector('.tmr-alert--done')
        note = self.mine(Notification).get(kind='card')
        self.assertEqual(note.snoozed_until, self.today + timedelta(days=1))
        self.open(page, reverse('notification-list'))
        self.assertEqual(page.locator('[data-alert]', has_text='Regalia').count(), 0)
        page.get_by_role('button', name='Mark all as read').first.click()
        self.wait_until(lambda: not self.mine(Notification, is_read=False).exclude(pk=note.pk).exists(), 'some are still unread')
        page.context.close()

    # -- 5. The end ---------------------------------------------------------------------------------
    def pro_ends_for_the_assistant(self):
        self.connect()
        self.assertIsInstance(self.asks('list_accounts'), dict)
        profile = UserProfile.objects.filter(user=self.me)
        profile.update(tier='FREE', is_lifetime=False)
        self.assertEqual(self.asks('list_accounts'), 403)
        self.assertEqual(self.asks('add_expense', amount=9, category='Food', account=self.bank), 403)
        self.check_books()
        profile.update(tier='PRO', is_lifetime=True)
        self.assertIsInstance(self.asks('list_accounts'), dict)

    def consent_is_withdrawn(self):
        me = self.me.pk
        self.go('settings-home')
        self.page.locator(f'a[href*="{reverse("withdraw-consent")}"]').locator('visible=true').click()
        self.page.wait_for_url(f'**{reverse("withdraw-consent")}**')
        self.page.get_by_role('button', name='Withdraw & Delete').click()
        self.wait_until(lambda: not User.objects.filter(pk=me).exists(), 'the account is still there')
        self.assertFalse(Expense.objects.filter(user_id=me).exists())
        self.assertEqual(self.asks('list_accounts'), 401)
        self.sign_in(NEW_PASSWORD)
        self.page.wait_for_selector('text=not correct')
        self.books = {}

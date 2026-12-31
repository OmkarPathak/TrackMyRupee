"""The Dashboard (Simple) tab of the Profile settings, in a browser: the arrows, the switches, the chips, and what the Simple dashboard then
shows."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_user

CARD_IDS = ('simple-coming-up', 'simple-recent', 'bento-card-networth', 'simple-goals')


class HomePageSettingsTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.models import UserProfile
        self.user = make_user('homemaker')
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')

    def schedule_something(self):
        """Coming up only appears on the page while something is due, so give the person a bill."""
        from datetime import timedelta
        from decimal import Decimal as D
        from django.utils import timezone
        from expenses.models import Account, RecurringTransaction
        account = Account.objects.create(user=self.user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')
        due = timezone.localdate() + timedelta(days=3)
        RecurringTransaction.objects.create(user=self.user, description='Rent', amount=D('100'), base_amount=D('100'), currency='₹',
                                            account=account, transaction_type='EXPENSE', category='Bills', frequency='MONTHLY',
                                            start_date=due, next_due_date=due, is_active=True)

    def layout(self):
        from expenses.models import UserProfile
        return UserProfile.objects.get(user=self.user).simple_layout

    def open_tab(self):
        page = self.new_page(self.user)
        self.open(page, reverse('profile-settings') + '#home')
        page.wait_for_selector('#home-form', state='visible')
        return page

    def save(self, page):
        with page.expect_navigation():
            page.click('#home-form button.btn-action-primary')
        page.wait_for_url('**/settings/profile/#home')

    def dashboard_order(self, page):
        self.open(page, reverse('home'))
        return page.evaluate("ids => ids.filter(i => document.getElementById(i))"
                             ".sort((a, b) => (document.getElementById(a).compareDocumentPosition(document.getElementById(b)) & 4) ? -1 : 1)",
                             list(CARD_IDS))

    def test_the_tab_is_there_for_someone_on_simple_and_opens_from_the_address(self):
        page = self.open_tab()
        self.assertTrue(page.is_visible('#set-pane-home'))
        self.assertFalse(page.is_visible('#set-pane-profile'))
        self.assertEqual(page.get_attribute('#set-tab-home', 'aria-selected'), 'true')

    def test_the_tab_is_not_there_for_someone_on_detailed(self):
        from expenses.models import UserProfile
        UserProfile.objects.filter(user=self.user).update(dashboard_view='DETAILED')
        page = self.new_page(self.user)
        self.open(page, reverse('profile-settings'))
        self.assertEqual(page.locator('#set-tab-home').count(), 0)

    def expand(self, page, card):
        page.click(f'.hp-item:has(#hp-on-{card}) [data-hp-toggle]')
        page.wait_for_selector(f'#hp-opts-{card}', state='visible')

    def drag(self, page, card, onto):
        """Hold a card's handle and pull it to the middle of another card's row."""
        grip = page.locator(f'.hp-item:has(#hp-on-{card}) [data-hp-grip]').bounding_box()
        target = page.locator(f'.hp-item:has(#hp-on-{onto})').bounding_box()
        page.mouse.move(grip['x'] + grip['width'] / 2, grip['y'] + grip['height'] / 2)
        page.mouse.down()
        page.mouse.move(grip['x'] + 5, target['y'] + 4, steps=8)          # up to the top half of the other card
        page.mouse.up()

    def test_options_are_closed_until_the_card_is_tapped(self):
        page = self.open_tab()
        self.assertFalse(page.is_visible('#hp-opts-goals'))
        self.assertEqual(page.get_attribute('.hp-item:has(#hp-on-goals) [data-hp-toggle]', 'aria-expanded'), 'false')
        self.expand(page, 'goals')
        self.assertEqual(page.get_attribute('.hp-item:has(#hp-on-goals) [data-hp-toggle]', 'aria-expanded'), 'true')
        page.click('.hp-item:has(#hp-on-goals) [data-hp-toggle]')
        self.assertFalse(page.is_visible('#hp-opts-goals'))

    def test_tapping_the_switch_does_not_open_the_options(self):
        page = self.open_tab()
        page.uncheck('#hp-on-goals')
        self.assertFalse(page.is_visible('#hp-opts-goals'))

    def test_dragging_a_card_by_its_handle_moves_it_and_the_dashboard_follows(self):
        self.schedule_something()
        page = self.open_tab()
        page.set_viewport_size({'width': 1200, 'height': 1800})            # the whole list on screen, so the mouse can reach it
        self.drag(page, 'goals', 'recent')                                  # Goals above Recent (and Net worth)
        self.save(page)
        self.assertEqual([b['id'] for b in self.layout()['blocks']][:6], ['stats', 'insight', 'coming_up', 'goals', 'recent', 'net_worth'])
        self.assertEqual(self.dashboard_order(page), ['simple-coming-up', 'simple-goals', 'simple-recent', 'bento-card-networth'])

    def test_the_arrow_keys_on_a_handle_move_a_card_too(self):
        page = self.open_tab()
        page.focus('.hp-item:has(#hp-on-goals) [data-hp-grip]')
        for _ in range(3):                                                  # past Available cash, Net worth and Recent
            page.keyboard.press('ArrowUp')
        self.save(page)
        self.assertEqual([b['id'] for b in self.layout()['blocks']][:6], ['stats', 'insight', 'coming_up', 'goals', 'recent', 'net_worth'])

    def test_chips_set_how_many_and_how_far_ahead(self):
        self.schedule_something()
        page = self.open_tab()
        self.expand(page, 'coming_up')
        self.expand(page, 'recent')
        page.click('label[for="opt__coming_up__days__14"]')
        page.click('label[for="opt__recent__limit__8"]')
        self.save(page)
        saved = {b['id']: b['opts'] for b in self.layout()['blocks']}
        self.assertEqual((saved['coming_up']['days'], saved['recent']['limit']), (14, 8))
        self.open(page, reverse('home'))
        self.assertTrue(page.is_visible('#simple-coming-up'))               # the bill is due in 3 days, inside the 14
        # and the tab shows them chosen when it opens again
        self.open(page, reverse('profile-settings') + '#home')
        self.assertTrue(page.is_checked('#opt__coming_up__days__14'))
        self.assertTrue(page.is_checked('#opt__recent__limit__8'))

    def test_the_figures_can_be_picked_and_put_in_order(self):
        page = self.open_tab()
        self.expand(page, 'stats')
        page.focus('.hp-subitem:has(#opt__stats__tiles__saved) [data-hp-grip]')
        page.keyboard.press('ArrowUp')
        page.keyboard.press('ArrowUp')
        page.uncheck('#opt__stats__tiles__spent')
        self.save(page)
        self.assertEqual(self.layout()['blocks'][0]['opts']['tiles'], ['saved', 'income'])
        self.open(page, reverse('home'))
        labels = page.eval_on_selector_all('.sdx-stats .sdx-label', 'els => els.map(e => e.textContent.trim())')
        self.assertEqual(labels, ['Saved', 'Income'])

    def test_a_part_of_the_top_card_can_be_hidden(self):
        page = self.open_tab()
        page.uncheck('#hero__link')
        self.save(page)
        self.assertIs(self.layout()['hero']['link'], False)

    def test_hiding_empty_cards_takes_the_empty_goals_card_away(self):
        page = self.open_tab()
        page.check('#hp-hide-empty')
        self.save(page)
        self.assertNotIn('simple-goals', self.dashboard_order(page))

    def test_back_to_the_standard_layout(self):
        page = self.open_tab()
        page.uncheck('#hp-on-goals')
        self.save(page)
        self.assertNotEqual(self.layout(), {})
        with page.expect_navigation():
            page.click('#home-form button[name="reset"]')
        page.wait_for_url('**/settings/profile/#home')
        self.assertEqual(self.layout(), {})
        self.assertIn('simple-goals', self.dashboard_order(page))

    def test_the_dashboard_links_to_the_tab(self):
        page = self.new_page(self.user)
        self.open(page, reverse('home'))
        page.click('#simple-customise-link')
        page.wait_for_url('**/settings/profile/#home')
        page.wait_for_selector('#home-form', state='visible')

    def test_the_links_can_be_picked_and_put_in_order(self):
        page = self.open_tab()
        self.expand(page, 'shortcuts')
        for key in ('transactions', 'expenses', 'income', 'budgets', 'subscriptions', 'calendar', 'investments', 'big_purchases',
                    'analytics', 'guided_setup', 'detailed', 'family', 'loans'):
            page.uncheck(f'#opt__shortcuts__links__{key}')
        page.check('#opt__shortcuts__links__settings')                      # Settings is not one of the five standard links
        page.focus('.hp-subitem:has(#opt__shortcuts__links__settings) [data-hp-grip]')
        for _ in range(12):                                                 # up past every link, to above Goals
            page.keyboard.press('ArrowUp')
        self.save(page)
        links = self.layout()['blocks'][-1]['opts']['links']
        self.assertEqual(sorted(links), sorted(['accounts', 'goals', 'settings']))
        self.assertLess(links.index('settings'), links.index('goals'))
        self.open(page, reverse('home'))
        labels = page.eval_on_selector_all('.sdx-links a.sdx-chip-link', 'els => els.map(e => e.textContent.trim())')
        self.assertEqual(sorted(labels), ['Accounts', 'Goals', 'Settings'])
        self.assertLess(labels.index('Settings'), labels.index('Goals'))

    def test_the_credit_cards_card_can_be_switched_on_and_shows_a_card(self):
        from decimal import Decimal as D

        from expenses.models import Account
        Account.objects.create(user=self.user, name='Visa Gold', account_type='CREDIT_CARD', balance=-D('4200'), currency='₹',
                               credit_limit=D('20000'), credit_card_billing_day=8, credit_card_due_day=25)
        page = self.open_tab()
        page.check('#hp-on-cards')
        self.save(page)
        self.open(page, reverse('home'))
        text = page.inner_text('#simple-cards')
        self.assertIn('Visa Gold', text)
        self.assertIn('4,200', text)
        self.assertIn('21%', text)

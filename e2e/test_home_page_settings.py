"""The Home page tab of the Profile settings, in a browser: the arrows, the switches, the chips, and what the Simple dashboard then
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

    def layout(self):
        from expenses.models import UserProfile
        return UserProfile.objects.get(user=self.user).simple_layout

    def open_tab(self):
        page = self.new_page(self.user)
        self.open(page, reverse('profile-settings') + '#home')
        page.wait_for_selector('#home-form', state='visible')
        return page

    def save(self, page):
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

    def test_an_arrow_moves_a_card_and_the_dashboard_follows(self):
        page = self.open_tab()
        page.click('#hp-list > .hp-item:has(#hp-on-goals) > .pf-row [data-hp-move="up"]')       # Goals above Net worth
        page.click('#hp-list > .hp-item:has(#hp-on-goals) > .pf-row [data-hp-move="up"]')       # and above Recent
        self.save(page)
        self.assertEqual([b['id'] for b in self.layout()['blocks']][:5], ['stats', 'coming_up', 'goals', 'recent', 'net_worth'])
        self.assertEqual(self.dashboard_order(page), ['simple-coming-up', 'simple-goals', 'simple-recent', 'bento-card-networth'])

    def test_the_first_cards_up_and_the_last_cards_down_are_off(self):
        page = self.open_tab()
        first = page.locator('#hp-list > .hp-item').first
        last = page.locator('#hp-list > .hp-item').last
        self.assertTrue(first.locator('.pf-row [data-hp-move="up"]').is_disabled())
        self.assertTrue(last.locator('.pf-row [data-hp-move="down"]').is_disabled())
        first.locator('.pf-row [data-hp-move="down"]').click()                  # the first card moves to second place
        items = page.locator('#hp-list > .hp-item')
        self.assertTrue(items.nth(0).locator('.pf-row [data-hp-move="up"]').is_disabled())     # a different card is first now
        self.assertTrue(items.nth(1).locator('.pf-row [data-hp-move="up"]').is_enabled())      # the one that moved can go back up

    def test_a_card_switched_off_hides_its_options_and_leaves_the_dashboard(self):
        page = self.open_tab()
        self.assertTrue(page.is_visible('#hp-opts-goals'))
        page.uncheck('#hp-on-goals')
        self.assertFalse(page.is_visible('#hp-opts-goals'))
        self.save(page)
        self.assertNotIn('simple-goals', self.dashboard_order(page))

    def test_chips_set_how_many_and_how_far_ahead(self):
        page = self.open_tab()
        page.click('label[for="opt__coming_up__days__14"]')
        page.click('label[for="opt__recent__limit__8"]')
        self.save(page)
        saved = {b['id']: b['opts'] for b in self.layout()['blocks']}
        self.assertEqual((saved['coming_up']['days'], saved['recent']['limit']), (14, 8))
        self.open(page, reverse('home'))
        self.assertIn('Nothing scheduled in the next 14 days.', page.inner_text('#simple-coming-up'))
        # and the tab shows them chosen when it opens again
        self.open(page, reverse('profile-settings') + '#home')
        self.assertTrue(page.is_checked('#opt__coming_up__days__14'))
        self.assertTrue(page.is_checked('#opt__recent__limit__8'))

    def test_the_figures_can_be_picked_and_put_in_order(self):
        page = self.open_tab()
        page.click('.hp-subitem:has(#opt__stats__tiles__saved) [data-hp-move="up"]')
        page.click('.hp-subitem:has(#opt__stats__tiles__saved) [data-hp-move="up"]')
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

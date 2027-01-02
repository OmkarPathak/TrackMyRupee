"""Cards that use one limit between them: the question, the form, the lists and the card's page, as a person meets them."""
from django.urls import reverse

from .base import E2ETestCase, make_account, make_user


class SharedLimitTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.models import Account
        self.user = make_user('asha')
        make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 82000)
        self.cards = {}
        for name, owed, limit in (('SBI Cashback', 42978, 746000), ('ICICI Amazon Pay', 400000, 940000), ('ICICI Coral', 100000, 940000),
                                  ('ICICI MakeMyTrip', 0, 940000)):
            card = make_account(self.user, name, 'CREDIT_CARD', -owed)
            Account.objects.filter(pk=card.pk).update(credit_limit=limit, credit_card_billing_day=20)
            self.cards[name] = Account.objects.get(pk=card.pk)

    def groups(self):
        from expenses.models import Account
        found = {}
        for card in Account.objects.filter(user=self.user).exclude(limit_group=None):
            found.setdefault(card.limit_group, set()).add(card.name)
        return sorted(found.values(), key=len)

    def text(self, page, selector):
        return ' '.join(page.inner_text(selector).split())

    def test_on_a_phone_the_question_is_answered_and_the_cards_stand_together(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('account-list'))
        self.assertIn('Do these 3 cards share one limit of ₹9.4L?', self.text(page, '[data-limit-row]'))
        page.click('[data-limit-row] a')
        page.click('#shared-limit-question button[value=yes]')
        page.wait_for_selector('#shared-limit')
        self.assertEqual(len(self.groups()[0]), 3)
        self.open(page, reverse('account-list'))
        self.assertEqual(page.locator('[data-limit-row]').count(), 0)
        self.assertEqual(self.text(page, '[data-shared-limit]'), '53% ICICI 3 cards share one limit ₹5,00,000 of ₹9.4L')
        # the three under it keep their own amounts, and their names start where the group's does
        kids = page.locator('.tx-row--kid')
        self.assertEqual(kids.count(), 3)
        left = lambda row: row.locator('.tx-row__title').bounding_box()['x']
        self.assertEqual({round(left(kids.nth(i))) for i in range(3)}, {round(left(page.locator('[data-shared-limit]')))})
        self.assertIn('₹1,00,000', self.text(page, '.tx-row--kid:has-text("Coral")'))
        self.assertFalse(page.evaluate('document.documentElement.scrollWidth > innerWidth'))
        page.click('.tx-row--kid:has-text("Coral") a')
        page.wait_for_selector('#shared-limit')
        self.assertIn('This card ₹1,00,000 Other cards ₹4,00,000', self.text(page, '#shared-limit'))

    def test_the_row_of_a_shared_limit_hides_its_cards_and_remembers(self):
        from expenses import shared_limits
        shared_limits.share(self.cards['ICICI Coral'], [self.cards['ICICI Amazon Pay'], self.cards['ICICI MakeMyTrip']])
        page = self.new_page(self.user, phone=True)
        shown = lambda: page.locator('.tx-row--kid:visible').count()
        self.open(page, reverse('account-list'))
        self.assertEqual(shown(), 3)                # (shown until the person hides them)
        self.assertIn('Amazon', page.locator('.tx-row--kid').first.inner_text())
        group = page.locator('[data-shared-limit] button')
        group.click()
        self.wait_until(lambda: shown() == 0, 'the cards are still shown')
        self.assertEqual(group.get_attribute('aria-expanded'), 'false')
        self.open(page, reverse('account-list') + '?kind=SHORT_TERM_CREDIT')
        self.assertEqual(shown(), 0)
        self.assertTrue(page.locator('.tx-row:has-text("SBI Cashback")').first.is_visible())
        page.locator('[data-shared-limit] button').focus()
        page.keyboard.press('Enter')
        self.wait_until(lambda: shown() == 3, 'the cards did not come back')
        page.evaluate("localStorage.setItem('tmr_folded_limits', '{broken')")
        self.open(page, reverse('account-list'))
        self.assertEqual(shown(), 3)

    def test_no_is_not_asked_again(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-list'))
        link = page.get_by_role('link').filter(has_text='ICICI: do these cards share one limit of ₹9,40,000?').first
        link.click()
        page.click('#shared-limit-question button[value=no]')
        page.wait_for_selector('#shared-limit-question', state='detached')
        self.open(page, reverse('account-list'))
        self.assertEqual(page.get_by_text('do these cards share one limit').count(), 0)
        self.assertEqual(self.groups(), [])

    def form(self, name, phone=False):
        page = self.new_page(self.user, phone=phone)
        self.open(page, reverse('account-edit', args=[self.cards[name].uuid]))
        page.click('#nextBtn')
        return page

    def test_the_form_adds_up_as_cards_are_ticked_and_changes_the_limit_of_all(self):
        from expenses.models import Account
        for phone in (False, True):
            with self.subTest(phone=phone):
                page = self.form('ICICI Coral', phone)
                if not phone:
                    self.assertFalse(page.locator('[data-limit-cards]').is_visible())
                    page.click('#id_shares_limit')
                    page.click('[data-limit-card]:has-text("Amazon")')
                    page.click('[data-limit-card]:has-text("MakeMyTrip")')
                self.assertEqual(self.text(page, '[data-limit-sum]'), '₹5,00,000 of ₹10,00,000 used by these cards. ₹5,00,000 available.' if phone
                                 else '₹5,00,000 of ₹9,40,000 used by these cards. ₹4,40,000 available.')
                self.assertTrue(page.get_by_text('Shared credit limit').is_visible())
                self.assertFalse(page.evaluate('document.documentElement.scrollWidth > innerWidth'))
                page.fill('#id_credit_limit', '940000' if phone else '1000000')
                self.assertIn('of ₹9,40,000' if phone else 'of ₹10,00,000', self.text(page, '[data-limit-sum]'))
                page.click('#submitBtn')
                page.wait_for_url(lambda url: '/edit/' not in url)
                self.assertEqual(set(Account.objects.filter(name__startswith='ICICI').values_list('credit_limit', flat=True)), {940000 if phone else 1000000})
        self.assertEqual(Account.objects.get(name='ICICI Coral').balance, -100000)
        page = self.form('ICICI MakeMyTrip')
        page.click('#id_shares_limit')
        page.click('#submitBtn')
        page.wait_for_url(lambda url: '/edit/' not in url)
        self.assertEqual(self.groups(), [{'ICICI Amazon Pay', 'ICICI Coral'}])

    def test_the_switch_with_no_card_ticked_is_refused_where_it_can_be_seen(self):
        page = self.form('ICICI Coral')
        page.click('#id_shares_limit')
        page.click('#submitBtn')
        page.wait_for_selector('#sharedLimit .text-danger')
        self.assertTrue(page.locator('#sharedLimit .text-danger').is_visible())

    def test_a_new_card_takes_the_limit_of_the_card_it_joins(self):
        page = self.new_page(self.user)
        self.open(page, reverse('account-create') + '?type=CREDIT_CARD')
        page.fill('#id_name', 'ICICI New')
        page.fill('#id_balance', '5000')
        page.click('#nextBtn')
        page.click('#id_shares_limit')
        page.click('[data-limit-card]:has-text("Amazon")')
        self.assertEqual(self.text(page, '[data-limit-sum]'), '₹4,05,000 of ₹9,40,000 used by these cards. ₹5,35,000 available.')
        page.click('#submitBtn')
        page.wait_for_url(lambda url: '/create' not in url and '/add' not in url)
        self.assertEqual(self.groups(), [{'ICICI New', 'ICICI Amazon Pay'}])

    def test_on_a_computer_the_bars_are_all_one_length(self):
        from expenses import shared_limits
        shared_limits.share(self.cards['ICICI Coral'], [self.cards['ICICI Amazon Pay'], self.cards['ICICI MakeMyTrip']])
        page = self.new_page(self.user)
        for width in (1440, 1024):
            page.set_viewport_size({'width': width, 'height': 1000})
            self.open(page, reverse('account-list'))
            bars = page.locator('.acx-util .progress')
            self.assertEqual(bars.count(), 4)
            self.assertEqual({round(bars.nth(i).bounding_box()['width']) for i in range(4)}, {110}, width)
            self.assertEqual(page.get_by_text('53.2% used by 3 cards').count(), 3)

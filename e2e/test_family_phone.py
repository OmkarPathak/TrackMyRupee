"""The Family pages on a phone: one page to start from, one sheet for each person, account and part of the emergency sheet."""
from django.test import override_settings
from django.urls import reverse

from .base import E2ETestCase, make_account, make_user


@override_settings(FAMILY_ENABLED=True)
class FamilyPhoneTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.family import households
        from expenses.models import FamilyShare
        self.asha, self.priya = self.person('asha'), self.person('priya')
        self.home = households.create_household(self.asha)
        invitation, _token = households.invite(self.home, self.asha)
        households.accept_invitation(invitation, self.priya)
        self.bank = make_account(self.asha, 'HDFC Bank', balance=50000)
        self.cash = make_account(self.asha, 'Cash', 'CASH_WALLET', 2000)
        hers = make_account(self.priya, 'ICICI Bank', balance=30000)
        for owner, account in ((self.asha, self.bank), (self.priya, hers)):
            FamilyShare.objects.create(household=self.home, owner=owner, account=account)
        self.page = self.new_page(self.asha, phone=True)

    def person(self, name):
        from expenses.models import UserProfile
        user = make_user(name)
        type(user).objects.filter(pk=user.pk).update(first_name=name.title())
        UserProfile.objects.filter(user=user).update(tier='PRO', is_lifetime=True)
        return type(user).objects.get(pk=user.pk)

    def tap_row(self, name, page=None):
        """Tap a row, wait for its sheet, and return the sheet."""
        page = page or self.page
        page.locator(f'.fp .tx-row__hit[aria-label="{name}"]').tap()
        sheet = page.locator('#txSheet.show:not(.showing)')
        sheet.wait_for()
        return sheet

    def confirm(self, label):
        with self.page.expect_navigation():
            self.page.locator('#deleteModal.show').get_by_role('button', name=label).tap()

    def send(self, button):
        with self.page.expect_navigation():
            button.tap()

    # -- Family --------------------------------------------------------
    def test_the_first_page_adds_up_the_family_and_leads_everywhere(self):
        page = self.page
        self.open(page, reverse('family-home'))
        self.assertEqual(page.locator('.fp-figure__amount').inner_text(), '₹80,000')
        self.assertFalse(page.locator('.tmr-tabs').first.is_visible())
        for row, name in (('Who holds what', 'family-inventory'), ('What I share', 'family-share'), ('Emergency sheet', 'family-emergency')):
            page.locator(f'.fp .tx-row__hit[aria-label="{row}"]').tap()
            page.wait_for_url(f'**{reverse(name)}')
            page.tap('.phone-bar__back')
            page.wait_for_url(f'**{reverse("family-home")}')
        page.tap('.fp-figure')
        page.wait_for_url(f'**{reverse("family-networth")}')

    def test_inviting_someone_and_taking_it_back(self):
        page = self.page
        self.open(page, reverse('family-home'))
        page.tap('.fp-headrow [data-tx-open]')
        page.locator('#txSheet.show:not(.showing)').wait_for()
        page.fill('#fp-invite-email', 'ravi@example.com')
        self.send(page.locator('#txSheet').get_by_role('button', name='Send invite'))
        link = page.input_value('[data-fp-link]')
        self.assertIn('/family/', link)
        self.send(self.tap_row('ravi@example.com').get_by_role('button', name='Get a new link'))
        self.assertNotEqual(page.input_value('[data-fp-link]'), link)
        self.send(self.tap_row('ravi@example.com').get_by_role('button', name='Cancel invitation'))
        self.assertEqual(page.locator('.fp .tx-row__hit[aria-label="ravi@example.com"]').count(), 0)

    def test_a_person_opens_what_can_be_done_about_them(self):
        page = self.page
        self.open(page, reverse('family-home'))
        self.tap_row('Priya').get_by_text('What Priya shares').tap()
        page.wait_for_url('**?who=*')
        self.assertTrue(page.locator('.fp .tx-row__hit[aria-label="ICICI Bank"]').is_visible())
        self.assertFalse(page.locator('.fp .tx-row__hit[aria-label="HDFC Bank"]').is_visible())
        self.open(page, reverse('family-home'))
        self.tap_row('Priya').get_by_role('button', name='Make owner').tap()
        self.confirm('Make owner')
        self.home.refresh_from_db()
        self.assertEqual(self.home.owner_id, self.priya.pk)
        self.assertEqual(page.locator('.fp .tx-row__hit[aria-label="Delete family"]').count(), 0)

    def test_removing_someone_and_deleting_the_family(self):
        page = self.page
        self.open(page, reverse('family-home'))
        self.tap_row('Priya').get_by_role('button', name='Remove from family').tap()
        self.confirm('Remove')
        self.assertEqual(self.home.members.count(), 1)
        button = self.tap_row('Delete family').get_by_role('button', name='Delete family for everyone')
        self.assertTrue(button.is_disabled())
        page.fill('#fp-delete-name', self.home.name.upper())
        self.send(button)
        self.assertEqual(type(self.home).objects.count(), 0)
        self.assertTrue(page.locator('.fp').get_by_role('button', name='Create your family').is_visible())

    # -- Who holds what --------------------------------------------------
    def test_choosing_a_person_narrows_the_list_and_its_total(self):
        page = self.page
        self.open(page, reverse('family-inventory'))
        total = page.locator('#holdings-phone [data-fp-total]:visible')
        self.assertEqual(total.inner_text(), '₹80,000')
        page.locator('[data-fp-who]', has_text='Priya').tap()
        self.assertEqual(total.inner_text(), '₹30,000')
        self.assertEqual(page.locator('#holdings-phone .tx-row:visible').count(), 1)
        page.locator('[data-fp-who="0"]').tap()
        self.assertEqual(page.locator('#holdings-phone .tx-row:visible').count(), 2)
        self.assertIn('Held by', self.tap_row('ICICI Bank').inner_text())

    # -- What I share ----------------------------------------------------
    def test_switching_an_account_on_asks_how_and_switching_it_off_is_one_tap(self):
        from expenses.models import FamilyShare
        page = self.page
        self.open(page, reverse('family-share'))
        page.locator('.fp .fam-switch[aria-label="Share Cash"]').tap()
        sheet = page.locator('#txSheet.show:not(.showing)')
        sheet.wait_for()
        self.assertFalse(FamilyShare.objects.filter(account=self.cash).exists())        # (nothing is shared before they say so)
        sheet.get_by_text('Name only').tap()
        page.fill('#fp-alias', 'Wallet')
        self.send(sheet.get_by_role('button', name='Share with family'))
        share = FamilyShare.objects.get(account=self.cash)
        self.assertEqual((share.level, share.alias), ('LIST', 'Wallet'))
        self.send(page.locator('.fp .fam-switch[aria-label="Share Cash"]'))
        self.assertFalse(FamilyShare.objects.filter(account=self.cash).exists())
        self.send(self.tap_row('HDFC Bank').get_by_role('button', name='Stop sharing'))
        self.assertFalse(FamilyShare.objects.filter(owner=self.asha).exists())

    def test_sharing_a_whole_group_asks_first(self):
        from expenses.models import FamilyShare
        page = self.page
        self.open(page, reverse('family-share'))
        page.locator('.fp').get_by_role('button', name='Share all in Bank and cash').tap()
        self.confirm('Share all')
        self.assertEqual(FamilyShare.objects.filter(owner=self.asha).count(), 2)
        page.locator('.fp').get_by_role('button', name='Stop sharing all in Bank and cash').tap()
        self.confirm('Stop sharing all')
        self.assertEqual(FamilyShare.objects.filter(owner=self.asha).count(), 0)

    # -- Emergency sheet ---------------------------------------------------
    def test_each_part_of_the_emergency_sheet_is_saved_on_its_own(self):
        from expenses.models import EmergencySheet
        page = self.page
        self.open(page, reverse('family-emergency'))
        sheet = self.tap_row('Where my documents are')
        sheet.locator('textarea').fill('Second drawer')
        self.send(sheet.get_by_role('button', name='Save'))
        sheet = self.tap_row('People')
        sheet.locator('label', has_text='Priya').tap()
        self.send(sheet.get_by_role('button', name='Save'))
        sheet = self.tap_row('How they get it')
        sheet.get_by_text('Always visible to them').tap()
        self.send(sheet.get_by_role('button', name='Save'))
        self.send(page.locator('.fp .fam-switch'))
        page.locator('.fp .tx-row__hit[aria-label="Accounts and nominees"]').tap()
        page.wait_for_url('**?part=accounts')
        sheet = self.tap_row('HDFC Bank')
        page.fill('#fp-nominee', 'Priya')
        self.send(sheet.get_by_role('button', name='Add to the sheet'))
        self.assertIn('part=accounts', page.url)
        saved = EmergencySheet.objects.get(owner=self.asha)
        self.assertEqual((saved.documents_note, saved.mode, saved.use_nicknames), ('Second drawer', 'ALWAYS', True))
        self.assertEqual(list(saved.allowed.values_list('user_id', flat=True)), [self.priya.pk])
        self.assertEqual(list(saved.items.values_list('account_id', 'nominee')), [(self.bank.pk, 'Priya')])
        hers = self.new_page(self.priya, phone=True)
        self.open(hers, reverse('family-emergency'))
        hers.locator('.fp .tx-row__hit[aria-label="Asha"]').tap()
        hers.locator('.fp-text', has_text='Second drawer').wait_for()

    def test_asking_for_a_sheet_and_answering(self):
        from expenses.family import emergency
        emergency.save_sheet(self.asha, 'REQUEST', {self.bank.pk: 'Priya'}, [self.priya.pk], 'Second drawer', '')
        hers = self.new_page(self.priya, phone=True)
        path = reverse('family-emergency-sheet', args=[self.asha.household_membership.pk])
        self.open(hers, path)
        with hers.expect_navigation():
            hers.locator('.fp').get_by_role('button', name='Ask for the sheet').tap()
        self.assertTrue(hers.locator('.fp').get_by_role('button', name='Cancel request').is_visible())
        self.open(self.page, reverse('family-emergency'))
        self.send(self.page.locator('.fp-ask').get_by_role('button', name='Approve now'))
        self.open(hers, path)
        self.assertTrue(hers.locator('.fp-text', has_text='Second drawer').is_visible())
        self.send(self.tap_row('Priya').get_by_role('button', name='Withdraw access'))
        self.open(hers, path)
        self.assertFalse(hers.locator('.fp').get_by_text('Second drawer').is_visible())

    # -- The rest --------------------------------------------------------
    def test_the_bar_at_the_top_darkens_with_the_page_behind_a_sheet(self):
        page = self.page
        self.open(page, reverse('family-share'))
        self.tap_row('HDFC Bank')
        same = '''() => getComputedStyle(document.querySelector('.phone-bar'), '::after').opacity
            === getComputedStyle(document.querySelector('.offcanvas-backdrop')).opacity'''
        page.wait_for_function(same)

    def test_a_desktop_screen_keeps_its_own_pages(self):
        page = self.new_page(self.asha)
        for name in ('family-home', 'family-networth', 'family-inventory', 'family-share', 'family-emergency', 'family-preview'):
            with self.subTest(page=name):
                self.open(page, reverse(name))
                self.assertFalse(page.locator('.fp').first.is_visible())
                self.assertEqual(page.locator('main h1:visible').count(), 1)

    def test_after_a_switch_the_page_is_where_it_was(self):
        for n in range(8):
            make_account(self.asha, f'Bank {n}', balance=100)
        page = self.page
        self.open(page, reverse('family-emergency') + '?part=accounts')
        page.evaluate('window.scrollTo({top: 300, behavior: "instant"})')
        at = page.evaluate('window.scrollY')
        self.send(self.tap_row('Bank 5').get_by_role('button', name='Add to the sheet'))
        self.wait_until(lambda: abs(page.evaluate('window.scrollY') - at) < 3, 'the page moved')

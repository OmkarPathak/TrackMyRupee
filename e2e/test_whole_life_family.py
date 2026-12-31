"""A family, on two phones, over a few months: see test_whole_life.py for how these journeys work.

Asha and Priya each see exactly what the other chose to show, and for as long as they chose.
"""
from datetime import timedelta

from django.test import override_settings
from django.urls import reverse

from e2e.base import make_account, make_user
from e2e.test_whole_life import D, Person
from expenses.models import EmergencyRequest, FamilyShare, Household, Notification, UserProfile

NOTE = 'Second drawer of the desk'


@override_settings(FAMILY_ENABLED=True, FAMILY_EMERGENCY_DELAY_DAYS=7, FAMILY_EMERGENCY_RETRY_DAYS=7)
class FamilyTests(Person):
    phone = True
    STEPS = ('invited_twice_and_joined', 'worth_together', 'the_sheet_is_written', 'asked_and_refused', 'asked_and_not_answered', 'extended_and_ended',
             'approved_and_withdrawn', 'handed_over_and_left', 'back_again_and_removed')

    def test_a_family_over_the_months(self):
        self.hold_the_clock()
        self.settle_in('PRO', HDFC_Bank=50000)
        self.priya = make_user('priya')
        type(self.priya).objects.filter(pk=self.priya.pk).update(first_name='Priya')
        UserProfile.objects.filter(user=self.priya).update(tier='PRO', is_lifetime=True)
        make_account(self.priya, 'ICICI Bank', balance=30000)
        self.new_account('CASH_WALLET', 'Pocket Cash', balance='2000')
        self.new_account('CREDIT_CARD', 'My Card', dict(credit_limit='50000'), balance='4000')
        self.live()

    # -- the two phones ------------------------------------------------------------
    def hers(self, path=None):
        """Priya's phone, opened now."""
        if getattr(self, 'her_page', None):
            self.her_page.context.close()
        self.her_page = self.new_page(self.priya, phone=True)
        self.her_page.clock.install(time=self.now)
        self.her_page.on('dialog', lambda d: d.accept())
        self.open(self.her_page, path or reverse('family-home'))
        return self.her_page

    @property
    def now(self):
        from django.utils import timezone
        return timezone.now()

    def send(self, button):
        with button.page.expect_navigation():
            button.tap()

    def row(self, name, page=None):
        """Tap a row and return the sheet it opens."""
        page = page or self.page
        page.locator(f'.fp .tx-row__hit[aria-label="{name}"]').tap()
        sheet = page.locator('#txSheet.show:not(.showing)')
        sheet.wait_for()
        return sheet

    def confirmed(self, label, page=None):
        self.send((page or self.page).locator('#deleteModal.show').get_by_role('button', name=label))

    def told(self, user, words):
        self.assertTrue(Notification.objects.filter(user=user, title__contains=words).exists(),
                        f'{words!r} is not in {list(Notification.objects.filter(user=user).values_list("title", flat=True))}')

    def figure(self, page, name='family-home'):
        self.open(page, reverse(name))
        return D(page.locator('.fp-figure__amount').inner_text().replace('₹', '').replace(',', '').replace('−', '-'))

    # -- 1. Together ------------------------------------------------------------------
    def invite(self):
        self.go('family-home')
        self.page.tap('.fp-headrow [data-tx-open]')
        self.page.locator('#txSheet.show:not(.showing)').wait_for()
        self.page.fill('#fp-invite-email', self.priya.email)
        self.send(self.page.locator('#txSheet').get_by_role('button', name='Send invite'))
        return self.link()

    def link(self):
        return '/family/' + self.page.input_value('[data-fp-link]').split('/family/')[1]

    def join(self, link):
        page = self.hers(link)
        page.check('#fam-consent')
        self.send(page.get_by_role('button', name='Join family'))
        self.assertEqual(Household.objects.get().members.count(), 2)

    def cannot_join(self, link):
        page = self.hers(link)
        self.assertEqual(page.get_by_role('button', name='Join family').count(), 0)

    def invited_twice_and_joined(self):
        """The first invitation is taken back, the second is replaced by a new link, which runs out: only the last one works."""
        page = self.page
        self.go('family-home')
        self.send(page.get_by_role('button', name='Create your family').locator('visible=true'))
        first = self.invite()
        self.send(self.row(self.priya.email).get_by_role('button', name='Cancel invitation'))
        self.cannot_join(first)
        second = self.invite()
        self.send(self.row(self.priya.email).get_by_role('button', name='Get a new link'))
        renewed = self.link()
        self.cannot_join(second)
        self.move_to(self.today + timedelta(days=9))
        self.cannot_join(renewed)
        third = self.invite()
        self.join(third)

    def share_everything(self, page):
        self.open(page, reverse('family-share'))
        while (button := page.locator('.fp').get_by_role('button', name='Share all in').locator('visible=true')).count():
            button.first.tap()
            self.confirmed('Share all', page)
            self.open(page, reverse('family-share'))

    def worth_together(self):
        """All of both: the family's figure is what the two of them see at home, added up. What stays private is not in it, and cannot be told."""
        her_page = self.hers()
        self.assertEqual(her_page.locator('.fp-figure__amount').count(), 0)       # nothing is shared by joining
        self.share_everything(self.page)
        self.assertEqual(self.figure(her_page), self.net_worth())
        self.share_everything(her_page)
        together = self.net_worth() + 30000
        for page in (self.page, her_page):
            for name in ('family-home', 'family-networth'):
                self.assertEqual(self.figure(page, name), together, name)
        self.go('family-share')
        self.send(self.page.locator('.fp .fam-switch[aria-label="Share Pocket Cash"]'))
        self.assertEqual(self.figure(her_page), together - 2000)
        self.open(her_page, reverse('family-inventory'))
        self.assertNotIn('Pocket Cash', her_page.content())
        self.assertEqual(self.figure(self.page), together - 2000)
        self.add_expense('food 1000 hdfc', 1000)                     # what is spent shows in the figure, not what it was spent on
        self.move_to(self.today + timedelta(days=1))                 # (balances are read again after a minute)
        self.assertEqual(self.figure(self.hers()), together - 3000)

    # -- 2. If something happens -----------------------------------------------------------
    def the_sheet_is_written(self):
        page = self.page
        self.go('family-emergency')
        sheet = self.row('Where my documents are')
        sheet.locator('textarea').fill(NOTE)
        self.send(sheet.get_by_role('button', name='Save'))
        sheet = self.row('People')
        sheet.locator('label', has_text='Priya').tap()
        self.send(sheet.get_by_role('button', name='Save'))
        sheet = self.row('Access lasts')
        sheet.get_by_text('30 days', exact=True).tap()
        self.send(sheet.get_by_role('button', name='Save'))
        page.locator('.fp .tx-row__hit[aria-label="Accounts and nominees"]').tap()
        page.wait_for_url('**?part=accounts')
        sheet = self.row(self.bank)
        page.fill('#fp-nominee', 'Priya')
        self.send(sheet.get_by_role('button', name='Add to the sheet'))

    def sheet(self):
        return self.hers(reverse('family-emergency-sheet', args=[self.me.household_membership.pk]))

    def ask(self):
        page = self.sheet()
        self.assertNotIn(NOTE, page.content())
        self.send(page.locator('.fp').get_by_role('button', name='Ask for the sheet'))
        page.locator('.fp').get_by_role('button', name='Cancel request').wait_for()
        self.told(self.me, 'Priya asked for your emergency sheet')

    def can_read(self, yes=True):
        page = self.sheet()
        self.assertEqual(NOTE in page.content(), yes)
        self.assertEqual(self.bank in page.locator('.fp').first.inner_text(), yes)

    def asked_and_refused(self):
        self.ask()
        self.go('family-emergency')
        self.send(self.page.locator('.fp-ask').get_by_role('button', name='Deny'))
        self.can_read(False)
        self.assertEqual(self.her_page.get_by_role('button', name='Ask for the sheet').count(), 0)       # not again straight away
        self.move_to(self.today + timedelta(days=8))

    def asked_and_not_answered(self):
        """Nobody answers for a week: that is what the sheet is for."""
        self.ask()
        self.move_to(self.today + timedelta(days=6))
        self.nightly()
        self.can_read(False)
        self.move_to(self.today + timedelta(days=2))
        self.nightly()
        self.told(self.me, 'Priya can now open your emergency sheet')
        self.can_read()

    def extended_and_ended(self):
        self.move_to(self.today + timedelta(days=24))
        self.nightly()
        self.told(self.me, 'access to your emergency sheet ends soon')
        self.go('family-emergency')
        self.send(self.row('Priya').get_by_role('button', name='Extend'))
        self.move_to(self.today + timedelta(days=20))                # past the first end
        self.can_read()
        self.move_to(self.today + timedelta(days=11))
        self.can_read(False)

    def approved_and_withdrawn(self):
        self.ask()
        self.go('family-emergency')
        self.send(self.page.locator('.fp-ask').get_by_role('button', name='Approve now'))
        self.can_read()
        self.go('family-emergency')
        self.send(self.row('Priya').get_by_role('button', name='Withdraw access'))
        self.can_read(False)

    # -- 3. Apart ------------------------------------------------------------------------------
    def handed_over_and_left(self):
        self.go('family-home')
        self.row('Priya').get_by_role('button', name='Make owner').tap()
        self.confirmed('Make owner')
        self.assertEqual(Household.objects.get().owner, self.priya)
        self.go('family-home')
        self.page.locator('.fp .tx-row__hit[aria-label="Leave family"]').tap()
        self.confirmed('Leave family')
        self.assertFalse(FamilyShare.objects.filter(owner=self.me).exists())
        her_page = self.hers()
        self.assertEqual(self.figure(her_page), 30000)               # hers alone again
        self.assertNotIn(self.bank, her_page.content())
        self.assertFalse(EmergencyRequest.objects.filter(requester=self.priya, status__in=('PENDING', 'APPROVED')).exists())

    def back_again_and_removed(self):
        her_page = self.hers()
        her_page.tap('.fp-headrow [data-tx-open]')
        her_page.locator('#txSheet.show:not(.showing)').wait_for()
        self.send(her_page.locator('#txSheet').get_by_role('button', name='Get a link to send myself'))
        self.open(self.page, '/family/' + her_page.input_value('[data-fp-link]').split('/family/')[1])
        self.page.check('#fam-consent')
        self.send(self.page.get_by_role('button', name='Join family'))
        self.assertEqual(self.figure(self.page), 30000)
        self.share_everything(self.page)
        her_page = self.hers()
        self.row('Asha', her_page).get_by_role('button', name='Remove from family').tap()
        self.confirmed('Remove', her_page)
        self.assertEqual(Household.objects.get().members.count(), 1)
        self.assertEqual(self.figure(her_page), 30000)
        self.go('family-inventory')
        self.assertNotIn('ICICI Bank', self.page.content())

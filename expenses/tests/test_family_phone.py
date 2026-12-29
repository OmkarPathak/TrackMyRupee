"""The phone's Family pages: the figure on the first page, holdings by person, and the emergency sheet saved part by part."""
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse

from expenses.family import emergency, phone, shares, summary
from expenses.models import EmergencySheet

from .family_base import FamilyTestCase, add_account, end_pro, make_family

D = Decimal


@override_settings(FAMILY_SUMMARY_CACHE_SECONDS=0)
class FamilyPhoneTests(FamilyTestCase):
    def setUp(self):
        super().setUp()
        self.household = make_family(self.owner, self.partner)
        self.bank = add_account(self.owner, 'HDFC', balance='5000')
        self.card = add_account(self.owner, 'Regalia', 'CREDIT_CARD', balance='-700')
        self.hers = add_account(self.partner, 'ICICI', balance='3000')
        self.client.force_login(self.owner)

    def share_all(self):
        for user, account in ((self.owner, self.bank), (self.owner, self.card), (self.partner, self.hers)):
            shares.set_share(user, account, 'AMOUNTS')

    def part(self, **data):
        return self.client.post(reverse('family-emergency-save'), data)

    # -- the first page
    def test_the_first_page_shows_the_family_figure_and_each_persons(self):
        self.share_all()
        response = self.client.get(reverse('family-home'))
        self.assertEqual(response.context['data'].net_worth, D('7300.00'))
        self.assertEqual([r['summary'].net for r in response.context['rows']], [D('4300.00'), D('3000.00')])
        self.assertContains(response, '₹7,300')

    def test_nothing_is_added_up_while_the_family_view_is_paused(self):
        self.share_all()
        end_pro(self.partner, days_from_now=-30)
        response = self.client.get(reverse('family-home'))
        self.assertIsNone(response.context['data'])
        self.assertNotContains(response, 'class="fp-figure"')
        self.assertNotContains(response, '₹7,300')

    def test_a_member_is_not_offered_what_only_the_owner_can_do(self):
        self.client.force_login(self.partner)
        response = self.client.get(reverse('family-home'))
        for label in ('Invite someone', 'Make owner', 'Remove from family', 'Delete family'):
            self.assertNotContains(response, label)
        self.assertContains(response, 'Leave family')

    def test_counts_are_in_the_readers_language(self):
        self.share_all()
        self.owner.profile.language = 'hi'
        self.owner.profile.save()
        self.assertContains(self.client.get(reverse('family-home')), '3 साझा आइटम')
        self.assertContains(self.client.get(reverse('family-networth')), '2 सदस्यों')

    # -- who holds what
    def test_holdings_are_totalled_for_everyone_and_for_each_person(self):
        self.share_all()
        groups = {g['kind']: g for g in phone.holdings(summary.family_summary(self.household, self.owner), self.partner.pk)}
        self.assertEqual(dict(groups['bank']['totals']), {0: D('8000.00'), self.owner.pk: D('5000.00'), self.partner.pk: D('3000.00')})
        self.assertEqual(dict(groups['card']['totals']), {0: D('700.00'), self.owner.pk: D('700.00')})
        self.assertEqual((groups['bank']['shown'], groups['card']['shown']), (True, False))

    def test_an_item_shared_by_name_only_has_no_amount_anywhere(self):
        shares.set_share(self.partner, self.hers, 'LIST')
        response = self.client.get(reverse('family-inventory'))
        self.assertEqual(response.context['holdings'][0]['totals'], [])
        self.assertContains(response, 'Amount not shared')
        self.assertNotContains(response, '3,000')

    def test_only_a_member_can_be_chosen_in_the_address(self):
        self.share_all()
        for who, expected in ((self.partner.pk, self.partner.pk), (self.parent.pk, 0), ('x', 0)):
            self.assertEqual(self.client.get(reverse('family-inventory'), {'who': who}).context['who'], expected)

    # -- the emergency sheet
    def test_a_part_changes_only_itself(self):
        emergency.save_sheet(self.owner, 'REQUEST', {self.bank.pk: 'Priya'}, [self.partner.pk], 'Second drawer', 'Meera', access_days=30)
        self.part(part='contacts', contacts='Rohit')
        self.part(part='mode', mode='ALWAYS')
        self.part(part='nicknames', on='1')
        self.part(part='account', account=self.card.uuid, on='1')
        sheet = EmergencySheet.objects.get(owner=self.owner)
        self.assertEqual((sheet.documents_note, sheet.contacts_note, sheet.mode, sheet.use_nicknames, sheet.access_days),
                         ('Second drawer', 'Rohit', 'ALWAYS', True, 30))
        self.assertEqual(dict(sheet.items.values_list('account_id', 'nominee')), {self.bank.pk: 'Priya', self.card.pk: ''})
        self.assertEqual(list(sheet.allowed.values_list('user_id', flat=True)), [self.partner.pk])
        self.part(part='people')
        self.assertFalse(sheet.allowed.exists())

    def test_adding_a_whole_group_keeps_the_nominees_already_written(self):
        second = add_account(self.owner, 'SBI')
        self.part(part='account', account=self.bank.uuid, on='1', nominee='Priya')
        self.part(part='group', group='bank', on='1')
        items = EmergencySheet.objects.get(owner=self.owner).items
        self.assertEqual(dict(items.values_list('account_id', 'nominee')), {self.bank.pk: 'Priya', second.pk: ''})
        self.part(part='account', account=self.bank.uuid, on='0')
        self.assertEqual(list(items.values_list('account_id', flat=True)), [second.pk])

    def test_someone_elses_account_or_an_unknown_part_is_refused(self):
        self.assertEqual(self.part(part='account', account=self.hers.uuid, on='1').status_code, 404)
        self.assertEqual(self.part(part='everything').status_code, 404)
        self.assertFalse(EmergencySheet.objects.filter(owner=self.owner).exists())

    def test_a_long_number_in_a_note_is_refused_there_too(self):
        response = self.part(part='documents', documents='Account 123456789012')
        self.assertFalse(EmergencySheet.objects.filter(owner=self.owner, documents_note__contains='1234').exists())
        self.assertRedirects(response, reverse('family-emergency'))

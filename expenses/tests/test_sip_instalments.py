"""A SIP's page lists the instalments it has posted, and says in one sentence what the schedule does."""
from datetime import date
from decimal import Decimal

from django.urls import reverse

from expenses import holdings_service as hs
from expenses.models import Transfer
from expenses.tests.test_recurring_fund import Base
from expenses.views.mixins import process_user_recurring_transactions

D = Decimal


class InstalmentTests(Base):
    def setUp(self):
        super().setUp()
        self.rt = self.schedule(start_date=date(2026, 8, 5))
        process_user_recurring_transactions(self.user, force=True)

    def test_each_posted_instalment_is_listed_newest_first_with_what_it_bought(self):
        rows = hs.sip_instalments(self.rt)
        self.assertEqual([r['transfer'].date for r in rows], [date(2026, 10, 5), date(2026, 9, 5), date(2026, 8, 5)])
        self.assertEqual(hs.sip_instalment_count(self.rt), 3)
        self.assertEqual([p.holding.instrument_name for p in rows[0]['purchases']], ['Alpha Fund', 'Beta Fund', 'Gamma Fund'])
        self.assertTrue(all(p.units for p in rows[0]['purchases']))

    def test_other_transfers_are_not_instalments(self):
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.funds, amount=D('1234'),
                                date=date(2026, 10, 6))
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.funds, amount=D('45000'),
                                date=date(2026, 7, 1))                   # before the schedule started
        self.assertEqual(len(hs.sip_instalments(self.rt)), 3)

    def test_a_schedule_that_is_not_a_transfer_has_none(self):
        self.rt.transaction_type = 'EXPENSE'
        self.assertEqual(hs.sip_instalments(self.rt), [])

    def test_the_edit_page_shows_them(self):
        response = self.client.get(reverse('recurring-edit', args=[self.rt.uuid]))
        self.assertContains(response, 'Instalments so far')
        self.assertContains(response, '05 Oct 2026')
        self.assertContains(response, 'Alpha Fund')

    def test_instalments_belong_to_the_schedule_that_posted_them(self):
        self.assertEqual(Transfer.objects.filter(recurring_schedule=self.rt).count(), 3)

    def test_history_survives_editing_the_schedule(self):
        self.rt.amount = D('50000')
        self.rt.save()
        self.assertEqual(hs.sip_instalment_count(self.rt), 3)               # not lost because the amount no longer matches

    def test_two_sips_with_the_same_accounts_and_amount_keep_their_own_instalments(self):
        other = self.schedule(splits=[(self.a, '45000')], description='Second SIP', start_date=date(2026, 9, 5))
        process_user_recurring_transactions(self.user, force=True)
        self.assertEqual(hs.sip_instalment_count(self.rt), 3)
        self.assertEqual(hs.sip_instalment_count(other), 2)

    def test_the_migration_links_what_a_lone_schedule_already_posted(self):
        from importlib import import_module

        from django.apps import apps
        migration = import_module('expenses.migrations.0157_transfer_recurring_schedule')
        Transfer.objects.update(recurring_schedule=None)
        migration.link_existing_instalments(apps, None)
        self.assertEqual(hs.sip_instalment_count(self.rt), 3)

    def test_a_sip_split_over_three_funds_counts_as_one_schedule(self):
        response = self.client.get(reverse('holding-list'))
        self.assertContains(response, '1 schedule')
        self.assertNotContains(response, '3 schedules')

    def test_a_purchase_waiting_for_its_nav_says_so(self):
        tx = hs.sip_instalments(self.rt)[0]['purchases'][0]
        tx.units, tx.price, tx.status = None, None, 'PENDING'
        tx.save()
        self.assertContains(self.client.get(reverse('recurring-edit', args=[self.rt.uuid])), 'Waiting for NAV')

    def test_a_schedule_without_funds_shows_no_list(self):
        plain = self.schedule(splits=[], description='Plain', amount=D('500'))
        self.assertNotContains(self.client.get(reverse('recurring-edit', args=[plain.uuid])), 'Instalments so far')

    def test_the_sentence_is_on_the_form(self):
        self.assertContains(self.client.get(reverse('recurring-create')), 'id="sipSentence"')

    def test_only_the_latest_few_are_shown_with_a_note_about_the_rest(self):
        for month in range(1, 8):
            Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.funds, amount=D('45000'),
                                    date=date(2026, 9, 10 + month), recurring_schedule=self.rt)
        self.assertEqual(len(hs.sip_instalments(self.rt)), 5)
        response = self.client.get(reverse('recurring-edit', args=[self.rt.uuid]))
        self.assertContains(response, 'Showing the latest 5 of 10 instalments.')
        self.assertContains(response, '₹45,000')

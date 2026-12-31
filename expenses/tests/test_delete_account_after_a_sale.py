"""Someone who has sold a share can still delete their account (the sale's own clean-up used to stop it)."""
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from expenses import holdings_service
from expenses.models import Account, HoldingTransaction, JournalEntry, LedgerAccount
from expenses.views.settings import delete_user_account


class DeleteAccountAfterASaleTests(TestCase):
    def test_everything_goes_and_nothing_is_left_without_an_owner(self):
        for moved in (False, True):
            with self.subTest(moved=moved):
                user = User.objects.create_user(f'seller-{moved}', password='x')
                bank = Account.objects.create(user=user, name='Bank', account_type='SAVINGS_ACCOUNT', balance=D('500'))
                demat = Account.objects.create(user=user, name='Shares', account_type='DEMAT', balance=D('20000'))
                infosys = holdings_service.create_holding(demat, name='Infosys', units=D('10'), price=D('1500'))
                holdings_service.sell(infosys, units=D('4'), price=D('1700'), date=timezone.localdate(), move_to=bank if moved else None)
                self.assertTrue(delete_user_account(user.pk))
                self.assertFalse(User.objects.filter(pk=user.pk).exists())
                for model in (HoldingTransaction, JournalEntry, LedgerAccount):
                    self.assertEqual(model.objects.count(), 0, model.__name__)
                connection.check_constraints()                       # (the database refuses the deletion otherwise)

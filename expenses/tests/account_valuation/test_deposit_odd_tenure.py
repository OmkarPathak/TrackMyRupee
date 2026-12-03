"""An FD is not tied to whole months or years: any number of days (181, 91, 400) accrues from its dates."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from expenses.account_valuation import get_current, get_maturity_value
from expenses.models import Account, UserProfile


class OddTenureTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('oddfd', password='pw')
        UserProfile.objects.get_or_create(user=self.user)
        self.start = date(2026, 1, 10)

    def fd(self, days, compounding):
        return Account.objects.create(
            user=self.user, name=f'FD {days}d {compounding}', account_type='FD', currency='₹', balance=Decimal('100000.00'),
            deposit_principal=Decimal('100000.00'), deposit_rate=Decimal('7.00'), deposit_start_date=self.start,
            deposit_maturity_date=self.start + timedelta(days=days), deposit_compounding=compounding, show_accrued_balance=True)

    def test_a_181_day_fd_matures_for_the_amount_its_terms_give(self):
        # 181 days = 181 / 365 of a year, 7% a year
        expected = {'SIMPLE': '103471.23', 'QUARTERLY': '103501.10', 'MONTHLY': '103521.74', 'ANNUAL': '103412.05'}
        for compounding, amount in expected.items():
            fd = self.fd(181, compounding)
            self.assertEqual(get_maturity_value(fd), Decimal(amount), compounding)

    def test_it_accrues_day_by_day_and_stops_at_maturity(self):
        fd = self.fd(181, 'SIMPLE')
        halfway = get_current(fd, today=self.start + timedelta(days=90))
        self.assertEqual(halfway, Decimal('101726.03'))   # 100000 * (1 + 0.07 * 90 / 365)
        at_end = get_current(fd, today=self.start + timedelta(days=181))
        self.assertEqual(get_current(fd, today=self.start + timedelta(days=300)), at_end)

    def test_other_odd_lengths_work_too(self):
        for days in (31, 91, 181, 400):
            fd = self.fd(days, 'SIMPLE')
            self.assertGreater(get_maturity_value(fd), Decimal('100000.00'), days)

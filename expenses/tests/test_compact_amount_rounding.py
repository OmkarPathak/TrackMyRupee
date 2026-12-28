"""Compact amounts keep two decimals, so 1,75,953 reads 1.76L and not 1.8L (which was about 4,000 off); a zero at the end is dropped."""
import pathlib

from django.test import SimpleTestCase

from expenses.templatetags.currency_filters import humanize_currency
from expenses.templatetags.digit_filters import compact_amount, compact_money


class IndianUnitsTests(SimpleTestCase):
    def test_the_example_that_was_off_by_four_thousand(self):
        self.assertEqual(compact_amount(175953, '₹'), '1.76L')

    def test_two_decimals_for_lakhs_and_crores(self):
        self.assertEqual(compact_amount(231233, '₹'), '2.31L')
        self.assertEqual(compact_amount(1234567, '₹'), '12.35L')
        self.assertEqual(compact_amount(12345678, '₹'), '1.23Cr')
        self.assertEqual(compact_amount(12500000, '₹'), '1.25Cr')

    def test_a_zero_at_the_end_is_dropped(self):
        self.assertEqual(compact_amount(150000, '₹'), '1.5L')
        self.assertEqual(compact_amount(200000, '₹'), '2L')
        self.assertEqual(compact_amount(10000000, '₹'), '1Cr')
        self.assertEqual(compact_amount(1000000, '₹'), '10L')

    def test_a_negative_amount_and_the_symbol(self):
        self.assertEqual(compact_amount(-175953, '₹'), '-1.76L')
        self.assertEqual(compact_money(-175953, '₹'), '-₹1.76L')

    def test_just_below_a_crore_it_moves_up_only_when_it_rounds_to_one(self):
        self.assertEqual(compact_amount(9996000, '₹'), '99.96L')
        self.assertEqual(compact_amount(9999600, '₹'), '1Cr')

    def test_below_a_lakh_the_whole_amount_is_shown(self):
        self.assertEqual(compact_amount(99999, '₹'), '99,999')


class InternationalUnitsTests(SimpleTestCase):
    def test_millions_and_billions_have_two_decimals(self):
        self.assertEqual(compact_amount(2567000, '$'), '2.57M')
        self.assertEqual(compact_amount(2500000, '$'), '2.5M')
        self.assertEqual(compact_amount(1234000000, '$'), '1.23B')

    def test_thousands_keep_their_decimals_too(self):
        self.assertEqual(compact_amount(175953, '$'), '175.95k')
        self.assertEqual(compact_amount(150000, '$'), '150k')

    def test_below_a_hundred_thousand_the_whole_amount_is_shown(self):
        self.assertEqual(compact_amount(99999, '$'), '99,999')

    def test_a_thousand_thousands_is_a_million(self):
        self.assertEqual(compact_amount(999996, '$'), '1M')


class JavascriptMirrorTests(SimpleTestCase):
    def test_the_chart_helper_in_the_base_template_uses_the_same_rule(self):
        base = pathlib.Path('templates/base.html').read_text()
        self.assertIn("(num / 100000).toFixed(2) + amountUnit('L')", base)
        self.assertIn("(num / 10000000).toFixed(2) + amountUnit('Cr')", base)
        self.assertNotIn("(num / 100000).toFixed(1)", base)


class DashboardFilterTests(SimpleTestCase):
    """humanize_currency (the dashboard's spent and budget, and Year in Review) follows the same rule."""

    def test_two_decimals_and_no_zero_at_the_end(self):
        self.assertEqual(humanize_currency(175953, '₹'), '1.76L')
        self.assertEqual(humanize_currency(150000, '₹'), '1.5L')
        self.assertEqual(humanize_currency(200000, '₹'), '2L')
        self.assertEqual(humanize_currency(12500000, '₹'), '1.25Cr')
        self.assertEqual(humanize_currency(2567000, '$'), '2.57M')

    def test_the_two_filters_agree(self):
        for value in (100000, 175953, 231233, 999600, 9996000, 9999600, 12345678):
            self.assertEqual(humanize_currency(value, '₹'), compact_amount(value, '₹'), value)

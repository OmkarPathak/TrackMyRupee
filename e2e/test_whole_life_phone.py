"""The same whole life as test_whole_life.py, and the journeys beside it, lived on a phone (the family one always is)."""
from django.test import tag

from e2e import test_whole_life, test_whole_life_plans, test_whole_life_records, test_whole_life_settings, test_whole_life_year


@tag('again')
class WholeLifeOnAPhoneTests(test_whole_life.WholeLifeTests):
    phone = True


@tag('again')
class RecordsOnAPhoneTests(test_whole_life_records.RecordsTests):
    phone = True


@tag('again')
class PlansOnAPhoneTests(test_whole_life_plans.PlansAndPaymentsTests):
    phone = True


@tag('again')
class SettingsOnAPhoneTests(test_whole_life_settings.SettingsTests):
    phone = True


@tag('again')
class AYearOnAPhoneTests(test_whole_life_year.AYearPassesTests):
    phone = True

"""The same whole life as test_whole_life.py, lived on a phone."""
from e2e import test_whole_life


class WholeLifeOnAPhoneTests(test_whole_life.WholeLifeTests):
    phone = True

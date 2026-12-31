"""For the test files that check the Detailed dashboard: new accounts start on the Simple one, so in these files they start on the
Detailed one instead. Use: ``from expenses.tests.detailed import setUpModule, tearDownModule  # noqa: F401``."""
from expenses.models import UserProfile


def _start_on(view):
    field = UserProfile._meta.get_field('dashboard_view')
    field.default = view
    field.__dict__.pop('_get_default', None)            # (Django keeps the default it worked out)


def setUpModule():
    _start_on(UserProfile.DETAILED_DASHBOARD)


def tearDownModule():
    _start_on(UserProfile.SIMPLE_DASHBOARD)

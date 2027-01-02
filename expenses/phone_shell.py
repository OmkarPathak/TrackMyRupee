"""What a phone shows around a page: which tab is lit, the link back to the page above, and whether it is a full-screen form.

Everything is decided from the name of the page's URL, so a new page needs one line here at most. A page that is not listed is a
top-level page: its title joins the bar at the top once it has scrolled away. Used by templates/base.html, static/css/phone_shell.css
and static/js/phone_shell.js; nothing here changes a desktop screen.
"""
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

# Forms take the whole screen: a close button, the title, and the main button always in reach
FORMS = frozenset({
    'expense-edit', 'income-create', 'income-edit', 'transfer-create', 'transfer-edit', 'account-create', 'account-edit',
    'recurring-create', 'recurring-edit', 'goal-create', 'goal-edit', 'loan-create', 'loan-edit', 'category-create',
    'category-edit', 'capital-event-create', 'capital-event-edit', 'pay-emi', 'goal-contribution-edit',
    'account-reconcile', 'upload',
})

_ACCOUNTS = ('account-list', _('Accounts'))
_SETTINGS = ('settings-home', _('Settings'))
_INVESTMENTS = ('holding-list', _('Investments'))
_FAMILY = ('family-home', _('Family'))
_SHARING = ('family-share', _('What I share'))

# Pages inside another one: the page above, and its name on the link back
PARENTS = {
    'account-detail': _ACCOUNTS, 'portfolio-summary': _ACCOUNTS,
    'account-reconcile-confirm': _ACCOUNTS, 'account-reconciliation-history': _ACCOUNTS, 'account-delete': _ACCOUNTS,
    'account-close': _ACCOUNTS,
    'expense-create': ('expense-list', _('Expenses')),
    'goal-detail': ('goal-list', _('Savings goals')),
    'loan-detail': ('loan-list', _('Loans')),
    'holding-detail': _INVESTMENTS, 'holding-create-global': _INVESTMENTS,
    'flow-landing': ('tmr-flows', _('Guided Setup')), 'flow-detail': ('tmr-flows', _('Guided Setup')),
    'family-networth': _FAMILY, 'family-inventory': _FAMILY, 'family-emergency': _FAMILY, 'family-share': _FAMILY,
    'family-emergency-sheet': ('family-emergency', _('Emergency sheet')),
    'family-share-edit': _SHARING, 'family-preview': _SHARING, 'family-preview-member': _SHARING,
    **dict.fromkeys(('category-list', 'currency-settings', 'language-settings', 'profile-settings', 'payment-history',
                     'export-data', 'activity', 'upload-preview', 'import-history', 'connected-apps', 'withdraw-consent', 'user-delete'), _SETTINGS),
    'pricing': _SETTINGS,
    'account_change_password': ('profile-settings', _('Profile')), 'account_set_password': ('profile-settings', _('Profile')),
}

# Pages whose heading is a greeting or a sentence, too long for the bar
TITLES = {'home': _('Home'), 'pricing': _('Pricing')}

# Pages with their own full-screen look
BARE = frozenset({'onboarding', 'year_in_review', 'year_in_review_default', 'offline'})


def _tab(name):
    if name == 'home':
        return 'home'
    if name == 'all-transactions':
        return 'transactions'
    if 'account' in name and not name.startswith('account_') or 'transfer' in name or name == 'portfolio-summary':
        return 'accounts'
    return 'more'


def phone_shell(request):
    """Context processor: ``phone_page`` with kind ('tab', 'sub' or 'form'), tab, back_url, back_label and title (when the page's own
    heading is not its name)."""
    match = getattr(request, 'resolver_match', None)
    user = getattr(request, 'user', None)
    if match is None or user is None or not user.is_authenticated:
        return {}
    name = match.url_name or ''
    phone = {'kind': 'tab', 'tab': _tab(name), 'title': TITLES.get(name, '')}
    if name in BARE:
        phone['kind'] = 'bare'
    elif name in FORMS:
        phone['kind'] = 'form'
    elif name in PARENTS:
        view, label = PARENTS[name]
        phone.update(kind='sub', back_url=reverse(view), back_label=label)
    return {'phone_page': phone}

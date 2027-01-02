"""Settings, Activity: the lines activity.py has kept, as words in the person's language."""
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext

from .activity import ADDED, CHANGED, CLOSED, DELETED, REOPENED, SIGNED_IN, UNSAID
from .templatetags.digit_filters import _exact_money


@dataclass(frozen=True)
class Kind:
    label: str
    icon: str
    group: str
    model: str = ''             # what has to be there for the line to open something
    url: str = ''
    by: str = 'uuid'
    plain: bool = False         # a page with no entry of its own to open


KINDS = {
    'expense': Kind(gettext_lazy('Expense'), 'bi-tag', 'entries', 'Expense', 'expense-edit'),
    'income': Kind(gettext_lazy('Income'), 'bi-cash-coin', 'entries', 'Income', 'income-edit'),
    'transfer': Kind(gettext_lazy('Transfer'), 'bi-arrow-left-right', 'entries', 'Transfer', 'transfer-edit'),
    'purchase': Kind(gettext_lazy('Big purchase'), 'bi-gem', 'entries', 'CapitalEvent', 'capital-event-edit'),
    'import': Kind(gettext_lazy('Import'), 'bi-cloud-arrow-up', 'entries', url='import-history', plain=True),
    'account': Kind(gettext_lazy('Account'), 'bi-bank', 'accounts', 'Account', 'account-detail'),
    'check': Kind(gettext_lazy('Account'), 'bi-bank', 'accounts', 'Account', 'account-detail'),
    'holding': Kind(gettext_lazy('Investment'), 'bi-graph-up-arrow', 'accounts', 'Holding', 'holding-detail', 'pk'),
    'holding_entry': Kind(gettext_lazy('Investment'), 'bi-graph-up-arrow', 'accounts', 'Holding', 'holding-detail', 'pk'),
    'asset': Kind(gettext_lazy('Asset'), 'bi-house', 'accounts'),
    'loan': Kind(gettext_lazy('Loan'), 'bi-shield-lock', 'loans', 'Loan', 'loan-detail'),
    'loan_payment': Kind(gettext_lazy('Loan'), 'bi-shield-lock', 'loans', 'Loan', 'loan-detail'),
    'loan_rate': Kind(gettext_lazy('Loan'), 'bi-shield-lock', 'loans', 'Loan', 'loan-detail'),
    'loan_topup': Kind(gettext_lazy('Loan'), 'bi-shield-lock', 'loans', 'Loan', 'loan-detail'),
    'category': Kind(gettext_lazy('Category'), 'bi-tags', 'budgets', url='category-list', plain=True),
    'budget': Kind(gettext_lazy('Budget'), 'bi-wallet2', 'budgets', url='budget', plain=True),
    'schedule': Kind(gettext_lazy('Subscription'), 'bi-arrow-repeat', 'schedules', 'RecurringTransaction', 'recurring-edit'),
    'goal': Kind(gettext_lazy('Goal'), 'bi-bullseye', 'goals', 'SavingsGoal', 'goal-detail'),
    'goal_money': Kind(gettext_lazy('Goal'), 'bi-bullseye', 'goals', 'SavingsGoal', 'goal-detail'),
    'share': Kind(gettext_lazy('Family'), 'bi-people', 'settings', url='family-home', plain=True),
    'family': Kind(gettext_lazy('Family'), 'bi-people', 'settings', url='family-home', plain=True),
    'settings': Kind(gettext_lazy('Settings'), 'bi-gear', 'settings', plain=True),
    'signin': Kind(gettext_lazy('Signed in'), 'bi-box-arrow-in-right', 'settings'),
}
GROUPS = (
    ('entries', gettext_lazy('Entries')), ('accounts', gettext_lazy('Accounts')), ('loans', gettext_lazy('Loans')),
    ('budgets', gettext_lazy('Budgets and categories')), ('schedules', gettext_lazy('Subscriptions')), ('goals', gettext_lazy('Goals')),
    ('settings', gettext_lazy('Settings and sign-ins')),
)
SETTINGS = {
    'currency': (gettext_lazy('Currency'), 'currency-settings'), 'language': (gettext_lazy('Language'), 'language-settings'),
    'daily_reminder': (gettext_lazy('Daily reminder'), 'profile-settings'),
    'reminder_amounts': (gettext_lazy('Show amounts in the reminder'), 'profile-settings'),
    'dashboard_view': (gettext_lazy('Dashboard'), 'profile-settings'), 'colour_theme': (gettext_lazy('Colours'), 'profile-settings'),
    'simple_layout': (gettext_lazy('Home page'), 'profile-settings'),
    'wallet_animations': (gettext_lazy('Wallet animations'), 'profile-settings'),
    'count_loan_payments_as_spending': (gettext_lazy('Count all loan payments as spending'), 'profile-settings'),
    'salary_date': (gettext_lazy('Salary day'), 'profile-settings'), 'alert_prefs': (gettext_lazy('Alerts'), 'profile-settings'),
    'tier': (gettext_lazy('Plan'), 'payment-history'), 'password': (gettext_lazy('Password'), 'profile-settings'),
    'username': (gettext_lazy('Username'), 'profile-settings'), 'first_name': (gettext_lazy('First name'), 'profile-settings'),
    'last_name': (gettext_lazy('Last name'), 'profile-settings'), 'email': (gettext_lazy('Email'), 'profile-settings'),
}
# the part of the Profile page a setting is on (its tab, on a computer)
SETTING_TAB = {'daily_reminder': '#alerts', 'reminder_amounts': '#alerts', 'alert_prefs': '#alerts', 'dashboard_view': '#dashboard-view-setting',
               'colour_theme': '#appearance', 'wallet_animations': '#appearance', 'simple_layout': '#home'}

MONEY = frozenset({'amount', 'balance', 'credit_limit', 'rd_installment_amount', 'acquisition_cost', 'premium_amount', 'initial_principal',
                   'target_amount', 'limit', 'statement_balance', 'paid_as_principal', 'paid_as_new'})
PERCENT = frozenset({'interest_rate', 'deposit_rate'})
DATES = frozenset({'date', 'start_date', 'end_date', 'target_date', 'effective_date', 'deposit_maturity_date', 'closed_on'})
# A change is named when the values alone would not say what they are
LABELS = {
    'balance': gettext_lazy('Balance'), 'credit_limit': gettext_lazy('Credit limit'), 'rd_installment_amount': gettext_lazy('Monthly installment'),
    'premium_amount': gettext_lazy('Premium'), 'date': gettext_lazy('Date'), 'start_date': gettext_lazy('Start date'),
    'end_date': gettext_lazy('End date'), 'target_date': gettext_lazy('Target date'), 'effective_date': gettext_lazy('From'),
    'deposit_maturity_date': gettext_lazy('Maturity date'), 'closed_on': gettext_lazy('Closed on'), 'interest_rate': gettext_lazy('Interest rate'),
    'deposit_rate': gettext_lazy('Interest rate'), 'duration_months': gettext_lazy('Months'), 'account__name': gettext_lazy('Account'),
    'shares_limit_with': gettext_lazy('Shares its limit with'),
    'paid_as_principal': gettext_lazy('Part of the principal:'), 'paid_as_new': gettext_lazy('New money:'),
    'from_account__name': gettext_lazy('From'), 'to_account__name': gettext_lazy('To'),
}
# What switching it off and on is called, where the line does not say it already
SWITCHED_TO = {'schedule': (gettext_lazy('Cancelled'), gettext_lazy('Reactivated'))}
HOLDING_KINDS = {'BUY': gettext_lazy('Bought'), 'SELL': gettext_lazy('Sold'), 'ADJ': gettext_lazy('Correction')}


@lru_cache(maxsize=None)
def _choices():
    """{field: {stored value: its label}}, for the fields that hold a code."""
    from . import models as m

    def flat(model, name):
        found = {}
        for value, label in model._meta.get_field(name).flatchoices:
            found[value] = label
        return found
    return {
        'account_type': flat(m.Account, 'account_type'), 'frequency': flat(m.RecurringTransaction, 'frequency'),
        'payment_method': flat(m.Expense, 'payment_method'), 'source_type': flat(m.Income, 'source_type'), 'level': flat(m.FamilyShare, 'level'),
        'kind': HOLDING_KINDS, **{name: flat(m.UserProfile, name) for name in ('language', 'dashboard_view', 'colour_theme', 'tier')},
    }


def _value(name, value, currency):
    if name in MONEY:
        return _exact_money(value, currency)
    if name in PERCENT:
        return f'{value}%'
    if name in DATES:
        try:
            return date_format(date.fromisoformat(value), 'j M Y')
        except (TypeError, ValueError):
            return str(value)
    if isinstance(value, bool):
        return _('On') if value else _('Off')
    label = _choices().get(name, {}).get(value, value)
    return _(str(label)) if label != value else str(value)


def _many(line, facts, currency):
    """A line for more things than are listed one by one: what all of them were changed to, and the first few names."""
    said = _changes(line, {k: v for k, v in (facts.get('all') or {}).items() if v not in (None, '')}, {}, currency)
    names = facts.get('names') or []
    more = facts['count'] - len(names)
    if names:
        listed = ', '.join(names)
        said.append(_('%(names)s and %(count)s more') % {'names': listed, 'count': more} if more > 0 else listed)
    return said


def _changes(line, facts, was, currency):
    said = []
    for name, now in facts.items():
        before = was.get(name)
        if name == 'only':
            continue
        if name == 'is_active':
            if line.kind in SWITCHED_TO:
                said.append(str(SWITCHED_TO[line.kind][bool(now)]))
            elif line.kind == 'asset':              # (a policy, which goes with its account)
                said.append(_('Reopened') if now else _('Closed'))
        elif name == 'closed_on' and (not now or now == line.date.isoformat()):
            continue                                # (reopened, or closed on the day of the line)
        elif name == 'icon':
            said.append(_('Icon'))
        elif name in UNSAID or name == 'password':
            continue
        else:
            label = str(LABELS.get(name, ''))
            empty = lambda value: value in (None, '') and value is not False
            if empty(now):
                text = _('%(before)s removed') % {'before': _value(name, before, currency)}
            elif empty(before):
                text = _value(name, now, currency)
            else:
                text = f'{_value(name, before, currency)} → {_value(name, now, currency)}'
            said.append(f'{label} {text}'.strip())
    return said


def _facts(line, facts, currency):
    if line.kind == 'transfer':
        ends = [facts.get('from_account__name') or '', facts.get('to_account__name') or '']
        return [_value('amount', facts['amount'], currency), ' → '.join(ends)] if 'amount' in facts else []
    if line.kind == 'check' and 'statement_balance' in facts:
        return [_('Checked against the statement: %(amount)s') % {'amount': _value('balance', facts['statement_balance'], currency)}]
    said = []
    for name, value in facts.items():
        if value in (None, '') or name in ('only', 'is_active') or name == 'balance' and value == '0':
            continue
        text = _value(name, value, currency)
        said.append(f'{LABELS[name]} {text}' if name in PERCENT else text)
    return said


def _name(line, kind, facts):
    if line.kind == 'signin':
        return _('Your account')
    if line.kind == 'settings':
        return str(SETTINGS[line.target][0]) if line.target in SETTINGS else str(kind.label)
    if 'count' in facts:
        count = facts['count']
        if kind.group == 'entries':
            return ngettext('%(count)s entry', '%(count)s entries', count) % {'count': count}
        return ngettext('%(count)s item', '%(count)s items', count) % {'count': count}
    if line.kind == 'budget':
        return _('%(name)s limit') % {'name': line.title}
    return line.title or str(kind.label)


def setting_label(name):
    return str(SETTINGS[name][0]) if name in SETTINGS else ''


def _still_there(lines):
    """{(model, target)} of what the lines tell of and can still be opened: one short query for each sort of thing on the page."""
    from . import models
    wanted = {}
    for line in lines:
        kind = KINDS.get(line.kind)
        if kind and kind.model and line.target and line.action != DELETED:
            wanted.setdefault((kind.model, kind.by), {})[line.target] = line.user_id
    there = set()
    for (model_name, by), targets in wanted.items():
        model = getattr(models, model_name)
        names = {f.name for f in model._meta.fields}
        rows = model._base_manager.filter(**{f'{by}__in': list(targets)})
        owner = next(iter(targets.values()))
        rows = rows.filter(user_id=owner) if 'user' in names else rows.filter(account__user_id=owner)
        if 'is_deleted' in names:
            rows = rows.filter(is_deleted=False)
        elif model_name == 'Holding':               # (a closed account still opens)
            rows = rows.filter(is_active=True)
        there.update((model_name, str(value)) for value in rows.values_list(by, flat=True))
    return there


def _url(line, kind, there):
    if line.action == DELETED:
        return ''
    if line.kind == 'settings':
        return reverse(SETTINGS[line.target][1]) + SETTING_TAB.get(line.target, '') if line.target in SETTINGS else ''
    if kind.plain:
        return reverse(kind.url)
    return reverse(kind.url, args=[line.target]) if kind.model and (kind.model, line.target) in there else ''


SAID_ON_A_PHONE = {ADDED: gettext_lazy('%(name)s added'), CHANGED: gettext_lazy('%(name)s changed'), DELETED: gettext_lazy('%(name)s deleted'),
                   CLOSED: gettext_lazy('%(name)s closed'), REOPENED: gettext_lazy('%(name)s reopened')}
BADGES = {ADDED: 'type-income', CHANGED: 'type-loan', DELETED: 'type-expense', SIGNED_IN: 'type-transfer',
          CLOSED: 'type-expense', REOPENED: 'type-income'}
PHONE_ICONS = {ADDED: 'bi-plus-circle', CHANGED: 'bi-pencil'}


def dress(lines):
    """The page's rows."""
    lines = list(lines)
    there = _still_there(lines)
    rows = []
    for line in lines:
        kind = KINDS.get(line.kind) or KINDS['settings']
        facts, was, currency = line.facts.get('set', {}), line.facts.get('was', {}), line.facts.get('currency') or '₹'
        if 'count' in facts:
            details = _many(line, facts, currency)
        else:
            details = _changes(line, facts, was, currency) if line.action in (CHANGED, CLOSED, REOPENED) else _facts(line, facts, currency)
        if line.kind == 'budget' and facts.get('only'):
            details.append(_('%(month)s only') % {'month': date_format(date.fromisoformat(facts['only']), 'F')})
        if line.kind == 'import' and line.title:
            details = [_('From %(file)s') % {'file': line.title}] if 'count' in facts else [_('Import undone')]
        if line.kind == 'signin':
            details = [_('New device')] if facts.get('new_device') else []
        name = _name(line, kind, facts)
        if line.action == DELETED:
            phone_icon = 'bi-trash'
        else:
            phone_icon = PHONE_ICONS.get(line.action, kind.icon) if kind.group == 'entries' and line.kind != 'import' else kind.icon
        rows.append({
            'at': line.created_at, 'date': line.date, 'action': line.get_action_display(), 'badge': BADGES.get(line.action, ''), 'name': name,
            'icon': kind.icon, 'phone_icon': phone_icon, 'details': details, 'device': line.device, 'by': line.by,
            'said': _('Signed in') if line.action == SIGNED_IN else SAID_ON_A_PHONE[line.action] % {'name': name},
            'url': _url(line, kind, there),
        })
    return rows

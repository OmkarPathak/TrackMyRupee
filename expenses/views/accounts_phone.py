"""The Accounts page on a phone: everyday accounts in full, one row for every other kind, and a kind's own page (?kind=)."""
from decimal import Decimal
from urllib.parse import urlencode

from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from .. import shared_limits
from ..models import Loan, SavingsGoal

CASH, CARDS, LOANS, INVESTMENTS = 'CASH___BANK', 'SHORT_TERM_CREDIT', 'LONG_TERM_LOANS', 'INVESTMENTS'
EVERYDAY = (CASH, CARDS)
OWED = (CARDS, LOANS)
GROUP_ORDER = (INVESTMENTS, 'FIXED_INCOME', 'PHYSICAL_ASSETS', 'INSURANCE')      # then any other kind, goals and loans

GROUP_ICONS = {
    CASH: 'bi-bank', CARDS: 'bi-credit-card', INVESTMENTS: 'bi-graph-up-arrow', 'FIXED_INCOME': 'bi-safe',
    'PHYSICAL_ASSETS': 'bi-house', 'INSURANCE': 'bi-shield-check', LOANS: 'bi-cash-coin',
}
TYPE_ICONS = {
    'CASH_WALLET': 'bi-wallet2', 'DIGITAL_WALLET': 'bi-wallet2', 'CASH': 'bi-wallet2', 'MUTUAL_FUND': 'bi-pie-chart',
    'PPF': 'bi-piggy-bank', 'EPF': 'bi-piggy-bank', 'VPF': 'bi-piggy-bank', 'NPS': 'bi-piggy-bank', 'APY': 'bi-piggy-bank',
    'VEHICLE': 'bi-car-front', 'VEHICLE_LOAN': 'bi-car-front', 'HOME_LOAN': 'bi-house',
}


def kind_url(group_type):
    # (the sort is written out so the page opens as linked, not with the filters remembered from the last visit)
    return f"{reverse('account-list')}?{urlencode({'kind': group_type, 'sort': 'balance_desc'})}"


def _state(group_type, total):
    """'owed' or 'credit' for what is said after a card or loan total; money held says nothing."""
    if group_type not in OWED or not total:
        return ''
    return 'owed' if total < 0 else 'credit'


def active_loans_without_account(user, linked_loan_ids):
    return Loan.objects.filter(user=user, is_active=True).exclude(id__in=linked_loan_ids)


def _counted(group_type, count):
    if group_type == 'INSURANCE':
        return ngettext('%(n)s policy', '%(n)s policies', count) % {'n': count}
    if group_type == LOANS:
        return ngettext('%(n)s loan', '%(n)s loans', count) % {'n': count}
    if group_type == CARDS:
        return ngettext('%(count)s card', '%(count)s cards', count) % {'count': count}
    return ngettext('%(count)s account', '%(count)s accounts', count) % {'count': count}


def _side_by_side(rows, sort_by):
    """Cards that share one limit stand together, where the first of them was, under a row that says how much of it is used. In the
    usual order the one that owes most leads them (it would be last, as the lowest balance); any other order is kept."""
    placed, done = [], set()
    for row in rows:
        if row.pk in done:
            continue
        together = [row]
        if row.phone_limit and row.limit_mates:
            everyone = {row.pk, *(mate.pk for mate in row.limit_mates)}
            together = [r for r in rows if r.pk in everyone]
            if len(together) == len(everyone):          # (a search can leave some of them out: then each is a card like the others)
                if sort_by == 'balance_desc':
                    together.sort(key=lambda r: (not r.is_pinned, r.shown_balance))
                together[0].phone_shared = {'name': shared_limits.group_name(together), 'count': len(together)}
                for card in together:
                    card.phone_kid, card.phone_ring = True, False
            else:
                together = [row]
        placed += together
        done.update(r.pk for r in together)
    return placed


def phone_accounts(user, groups, rows, *, kind, filtered, unlinked_loans_owed, loans_without_account, goal_savings, sort_by='balance_desc'):
    """What the phone's page shows. `groups` are _overview_groups, `rows` the accounts in the order asked for."""
    by_type = {g['type']: g for g in groups}
    for row in rows:
        row.phone_group = getattr(row, 'group_type', '')         # (none for a type the app no longer knows)
        row.phone_icon = TYPE_ICONS.get(row.account_type) or GROUP_ICONS.get(row.phone_group, 'bi-bank')
        row.phone_card = row.phone_group == CARDS
        # (under "Cards" a credit card need not say it is one; in search results, among other kinds, it does)
        row.phone_limit = row.phone_card and row.has_credit_limit
        row.phone_ring = row.phone_limit and row.shown_balance <= 0 and not row.is_locked
        row.phone_says_bill_only = row.account_type == 'CREDIT_CARD' and (kind in by_type or not filtered)

    if kind in by_type:
        group = by_type[kind]
        page = {'mode': 'kind', 'label': _('Cards') if kind == CARDS else _(group['label']), 'total': group['total'], 'state': _state(kind, group['total']), 'limits': group.get('limits'),
                'note': _counted(kind, group['count']), 'pct': group['pct_int'], 'rows': _side_by_side([r for r in rows if r.in_view], sort_by)}
        if kind == LOANS:
            page['more_url'], page['more_label'] = reverse('loan-list'), _('See all your loans')
        return page
    if filtered:
        return {'mode': 'list', 'rows': [r for r in rows if r.in_view]}

    everyday = []
    for code in EVERYDAY:
        group = by_type.get(code)
        if group:
            # (pinned ones first, otherwise in the order asked for)
            mine = sorted((r for r in rows if r.phone_group == code), key=lambda r: not r.is_pinned)
            everyday.append({'type': code, 'label': _('Cards') if code == CARDS else _(group['label']), 'color': group['color'],
                             'total': group['total'], 'state': _state(code, group['total']), 'limits': group.get('limits'), 'rows': _side_by_side(mine, sort_by)})

    unknown = [r for r in rows if not r.phone_group]
    if unknown:
        everyday.append({'type': '', 'label': _('Other'), 'color': 'var(--bs-secondary-color)', 'total': sum((r.base_value for r in unknown), Decimal('0.00')),
                         'state': '', 'rows': unknown})

    others = []
    order = [c for c in GROUP_ORDER if c in by_type] + [c for c in by_type if c not in GROUP_ORDER + EVERYDAY + (LOANS,)]
    for code in order:
        group = by_type[code]
        others.append({'label': _(group['label']), 'icon': GROUP_ICONS.get(code, 'bi-bank'), 'note': _counted(code, group['count']),
                       'total': group['total'], 'state': '',
                       'url': reverse('holding-list') if code == INVESTMENTS else kind_url(code)})
    if goal_savings > 0:
        count = SavingsGoal.objects.filter(user=user).count()
        others.append({'label': _('Saved in goals'), 'icon': 'bi-bullseye', 'note': ngettext('%(n)s goal', '%(n)s goals', count) % {'n': count},
                       'total': goal_savings, 'state': '', 'url': reverse('goal-list')})

    # Every loan, whether or not an account stands for it: the figure the Loans page gives
    group = by_type.get(LOANS)
    if group or unlinked_loans_owed > 0:
        total = (group['total'] if group else Decimal('0.00')) - unlinked_loans_owed
        count = (group['count'] if group else 0) + loans_without_account
        # (a loan account that names no loan is not on the Loans page, so its own list is opened instead)
        only_here = bool(group) and any(not a.linked_loan_id for a in group['accounts'])
        others.append({'label': _('Loans'), 'icon': GROUP_ICONS[LOANS], 'note': _counted(LOANS, count), 'total': total,
                       'state': _state(LOANS, total), 'url': kind_url(LOANS) if only_here else reverse('loan-list')})

    pinned = [r for r in rows if r.is_pinned and r.phone_group and r.phone_group not in EVERYDAY]
    return {'mode': 'home', 'everyday': everyday, 'others': others, 'pinned': pinned}

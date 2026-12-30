"""What the Family pages show on a phone, beyond what the wider page already works out: one list of who holds what that can be
narrowed to a person, and how far each part of the emergency sheet has come."""
from decimal import Decimal

from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy

from ..models import EmergencySheet
from . import catalog

ZERO = Decimal('0.00')

KIND_ICONS = {
    catalog.BANK: 'bi-bank', catalog.CARD: 'bi-credit-card', catalog.INSURANCE: 'bi-shield-check', catalog.LOAN: 'bi-cash-coin',
    catalog.PROPERTY: 'bi-house', catalog.INVESTMENT: 'bi-graph-up-arrow',
}
TYPE_ICONS = {
    'CASH_WALLET': 'bi-wallet2', 'DIGITAL_WALLET': 'bi-wallet2', 'CASH': 'bi-wallet2', 'PPF': 'bi-piggy-bank', 'EPF': 'bi-piggy-bank',
    'VPF': 'bi-piggy-bank', 'NPS': 'bi-piggy-bank', 'APY': 'bi-piggy-bank', 'VEHICLE': 'bi-car-front', 'VEHICLE_LOAN': 'bi-car-front',
    'HOME_LOAN': 'bi-house', 'MUTUAL_FUND': 'bi-pie-chart',
}

# (unlike the "What I share" headings, property and loans stand apart: one is owned, the other owed)
HOLDINGS = [
    (catalog.BANK, _lazy("Bank and cash")),
    (catalog.INVESTMENT, _lazy("Investments")),
    (catalog.PROPERTY, _lazy("Property and vehicles")),
    (catalog.INSURANCE, _lazy("Insurance")),
    (catalog.CARD, _lazy("Credit cards")),
    (catalog.LOAN, _lazy("Loans")),
]
OWED = (catalog.CARD, catalog.LOAN)


def icon_for(item):
    return TYPE_ICONS.get(item.type_code) or KIND_ICONS.get(item.kind, 'bi-bank')


def holdings(data, who=None):
    """[{'label', 'kind', 'owed', 'rows', 'totals', 'shown'}] of a FamilySummary, one per kind of thing the family holds.

    ``totals`` holds (whose, amount) for everyone (whose = 0) and for each person who has something there, so choosing a person
    needs no other request (of cards and loans it is what is owed: below zero when the cards are in credit). ``who`` is the person the page opens on."""
    out = []
    for kind, label in HOLDINGS:
        items = [i for i in data.items if i.kind == kind]
        if not items:
            continue
        totals = {}
        for item in items:
            amount = item.premium_yearly if kind == catalog.INSURANCE else item.value
            if amount is None or item.currency != data.currency:
                continue
            for whose in (0, item.owner_id):
                totals[whose] = totals.get(whose, ZERO) + (-amount if kind in OWED else amount)
        out.append({
            'kind': kind, 'label': label, 'owed': kind in OWED, 'yearly': kind == catalog.INSURANCE,
            'rows': [{'item': i, 'icon': icon_for(i)} for i in items],
            'totals': list(totals.items()), 'shown': not who or any(i.owner_id == who for i in items),
        })
    return out


def sheet_progress(sheet, rows, others):
    """One line for each part of the emergency sheet: {'accounts': {'text', 'todo'}, 'people': ...}. ``rows`` are the page's
    account rows (``on``, ``nominee``, ``liability``) and ``others`` the other members (``allowed``)."""
    on = [r for r in rows if r['on']]
    unnamed = sum(1 for r in on if not r['liability'] and not r['nominee'])
    counts = {'on': len(on), 'total': len(rows), 'n': unnamed}
    if not rows:
        accounts = _("No accounts yet")
    elif not on:
        accounts = _("None of %(total)d added") % counts
    elif unnamed:
        accounts = _("%(on)d of %(total)d added, %(n)d without a nominee") % counts
    else:
        accounts = _("%(on)d of %(total)d added") % counts
    allowed = [r['name'] for r in others if r['allowed']]
    documents = sheet.documents_note.strip() if sheet else ''
    contacts = sheet.contacts_note.strip() if sheet else ''
    return {
        'accounts': {'text': accounts, 'todo': not on or bool(unnamed)},
        'documents': {'text': documents or _("Not written yet"), 'todo': not documents},
        'contacts': {'text': contacts or _("Not written yet"), 'todo': not contacts},
        'people': {'text': ', '.join(allowed) or _("Nobody yet"), 'todo': not allowed},
    }


def merge_part(user, sheet, post):
    """The arguments emergency.save_sheet needs when only one part of the sheet was sent (post['part']): everything else stays as
    it was saved. None for a part that does not exist."""
    included = dict(sheet.items.values_list('account_id', 'nominee')) if sheet else {}
    values = {
        'mode': sheet.mode if sheet else EmergencySheet.REQUEST,
        'allowed_ids': list(sheet.allowed.values_list('user_id', flat=True)) if sheet else [],
        'documents': sheet.documents_note if sheet else '', 'contacts': sheet.contacts_note if sheet else '',
        'access_days': sheet.access_days if sheet else None, 'use_nicknames': sheet.use_nicknames if sheet else False,
    }
    part = post.get('part')
    if part == 'account':
        account = next((a for a in user.accounts.filter(is_active=True) if str(a.uuid) == post.get('account')), None)
        if account is None:
            return None
        if post.get('on') == '1':
            included[account.pk] = post.get('nominee', included.get(account.pk, ''))
        else:
            included.pop(account.pk, None)
    elif part == 'group':
        accounts = [a for a in user.accounts.filter(is_active=True)
                    if catalog.section_of(catalog.kind_of(a.account_type)) == post.get('group')]
        for account in accounts:
            if post.get('on') == '1':
                included.setdefault(account.pk, '')
            else:
                included.pop(account.pk, None)
    elif part in ('documents', 'contacts', 'access_days'):
        values[part] = post.get(part, '')
    elif part == 'mode':
        values['mode'] = post.get('mode', '')
    elif part == 'nicknames':
        values['use_nicknames'] = post.get('on') == '1'
    elif part == 'people':
        household = user.household_membership.household
        values['allowed_ids'] = [m.user_id for m in household.members.exclude(user=user) if post.get(f'ask_{m.pk}') == 'on']
    else:
        return None
    return {'included': included, **values}

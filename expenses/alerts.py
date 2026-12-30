"""What the app tells a person in Notifications, on their phone's lock screen and in the morning email.

The rules here only decide what is worth saying and how it reads, in the language that is active. The nightly
``send_notifications`` command loads everybody's data once, runs them and saves the result, so no page does this work.

An alert either needs the person ("Needs you": there is a button for the next step) or is only good to know. The same alert is
said once: its slug names what it is about, and one alert can stand for several (``covers``), so those are not said again.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from django.core import signing
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext, pgettext

from .templatetags.digit_filters import money_exact, money_whole
from .utils import get_safe_date, translate_digits

ZERO = Decimal('0')
PAYMENT_DAYS = 1                # a payment is mentioned the day before
SHORT_DAYS = 5                  # an account that will not cover its payments is mentioned earlier: there is something to do
CARD_DAYS = 3
MATURITY_DAYS = 7
EMI_GRACE_DAYS = 3              # how long "did your EMI go out?" stays up
DUPLICATE_DAYS = 3
PRICE_DAYS = 7
PRICE_CHANGE = Decimal('0.05')
PACE_FROM_PERCENT = 70          # a budget this far used, and on course to run out, is mentioned before the warning level
PACE_FROM_DAY = 7
QUIET_FROM, QUIET_TO = 21, 8    # no push from 9 pm to 8 am (the 9 pm reminder has its own setting)
ANSWER_SALT = 'alert-answer'
ANSWER_MAX_AGE = 2 * 24 * 3600

# kind: (the switch in Settings, icon)
KINDS = {
    'short': ('bills', 'bi-bank'),
    'bills': ('bills', 'bi-arrow-repeat'),
    'emi': ('bills', 'bi-bank'),
    'card': ('cards', 'bi-credit-card'),
    'budget': ('budgets', 'bi-pie-chart'),
    'price': ('checks', 'bi-graph-up-arrow'),
    'duplicate': ('checks', 'bi-files'),
    'deposit': ('savings', 'bi-safe'),
    'goal': ('savings', 'bi-trophy'),
    'newyear': ('tips', 'bi-stars'),            # these six are in expenses/occasions.py
    'festival': ('tips', 'bi-gift'),
    'season': ('tips', 'bi-calendar-event'),
    'spendlook': ('tips', 'bi-bar-chart'),
    'calendarlook': ('tips', 'bi-calendar3'),
    'networthlook': ('tips', 'bi-graph-up'),
    'assistant': ('', 'bi-stars'),              # what a connected AI added (connector/added.py): not one to switch off
    'plan': ('', 'bi-bell'),
}
PAUSED = 'paused-'
GREETINGS = ('newyear', 'festival', 'season')
LOOKS = ('spendlook', 'calendarlook', 'networthlook')
GROUPS = ('bills', 'cards', 'budgets', 'checks', 'savings', 'tips')
DEFAULT_PREFS = {**{group: True for group in GROUPS}, 'push': True, 'amounts': False}
SETTLES = ('short', 'card', 'emi', 'duplicate')      # these stop being true once the person has dealt with them


@dataclass
class Alert:
    kind: str
    slug: str
    title: str
    message: str
    link: str
    type: str = 'RECURRING'
    needs_you: bool = False
    expires: date | None = None         # the last day it is still about something ahead
    do: str = ''                        # the button: a key of button_label
    later: str = ''                     # the quiet choice beside it: 'tomorrow' or 'fine'
    quiet: tuple = ()                   # (title, text) for a lock screen, with no figures and no names
    covers: tuple = ()
    related: object = None
    extra: dict = field(default_factory=dict)

    @property
    def metadata(self) -> dict:
        return {'do': self.do, 'later': self.later, 'quiet': list(self.quiet), 'covers': list(self.covers), **self.extra}


# ── Settings ─────────────────────────────────────────────────────────────────────────────────

def prefs(profile) -> dict:
    saved = profile.alert_prefs if isinstance(profile.alert_prefs, dict) else {}
    return {key: bool(saved.get(key, default)) for key, default in DEFAULT_PREFS.items()}


def wanted(kind: str, chosen: dict) -> bool:
    group = KINDS[kind][0]
    return not group or chosen[group]


def push_order(notification) -> tuple:
    """Which one the phone gets when there are several: what needs the person, a greeting on its day, the rest, a monthly look."""
    kind = notification.kind
    return (not notification.needs_you, kind not in GREETINGS, kind in LOOKS, notification.created_at, notification.pk)


def in_quiet_hours(now=None) -> bool:
    hour = timezone.localtime(now or timezone.now()).hour
    return hour >= QUIET_FROM or hour < QUIET_TO


# ── Reading them ─────────────────────────────────────────────────────────────────────────────

def current(user, today: date | None = None):
    """The unread alerts that are up now: not put off until later, and not about a day that has passed."""
    from .models import Notification
    today = today or timezone.localdate()
    return Notification.objects.filter(
        Q(snoozed_until__isnull=True) | Q(snoozed_until__lte=today), Q(expires_on__isnull=True) | Q(expires_on__gte=today),
        user=user, is_read=False)


def button_label(do: str) -> str:
    return {'move': _('Move money'), 'pay': _('Pay now'), 'emi': _('Pay EMI'), 'check': _('Check'),
            'price': _('Update amount'), 'deposit': _('See options'),
            'add': _('Add an expense'), 'limit': _('Set a limit'), 'analytics': _('See analytics'), 'cashflow': _('See cash flow'),
            'calendar': _('Open calendar'), 'networth': _('See net worth')}.get(do, '')


def group_label(kind: str) -> str:
    return {'bills': _('Bills and EMIs'), 'cards': _('Cards'), 'budgets': _('Budgets'), 'checks': _('Things to check'),
            'savings': _('Deposits and goals'), 'tips': _('Greetings and reviews')}.get(KINDS[kind][0], _('Your plan'))


def later_label(kind: str, later: str) -> str:
    if later == 'tomorrow':
        return _('Remind me tomorrow')
    if later == 'fine':
        return _('It’s a one-off') if kind == 'price' else _('They’re both right')
    return ''


# ── Words ────────────────────────────────────────────────────────────────────────────────────

def _day(day: date, today: date) -> str:
    """Friday for the days just ahead, 5 Jan for later ones."""
    return translate_digits(date_format(day, 'l' if 0 <= (day - today).days <= 6 else 'j M'))


def _short_name(text, limit=40) -> str:
    text = ' '.join(str(text or '').split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _names(names: list[str]) -> str:
    """Rent and Netflix; Rent, Netflix and 2 more."""
    names = [_short_name(n, 28) for n in names]
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return _('%(first)s and %(second)s') % {'first': names[0], 'second': names[1]}
    more = translate_digits(str(len(names) - 2))
    return _('%(first)s, %(second)s and %(n)s more') % {'first': names[0], 'second': names[1], 'n': more}


def _due(day: date, today: date, on_day: str, on_today: str, on_tomorrow: str) -> str:
    return on_today if day == today else on_tomorrow if day == today + timedelta(days=1) else on_day


# ── Payments ─────────────────────────────────────────────────────────────────────────────────

def payment_slug(schedule, day: date) -> str:
    return f'recurring-{schedule.id}-{day.year}-{day.month}'


def _usable(schedule) -> bool:
    accounts = (schedule.account, schedule.from_account, schedule.to_account)
    return all(a is None or a.is_active for a in accounts)


def _in_account(schedule, account, base_currency):
    """What a payment takes from (or adds to) an account, in that account's currency. None when it cannot be told."""
    if schedule.currency == account.currency:
        return Decimal(str(schedule.amount))
    if account.currency == base_currency and schedule.base_amount:
        return Decimal(str(schedule.base_amount))
    return None


def paying_accounts(schedules) -> dict:
    """{id: account} of the cash and bank accounts that money is scheduled to leave."""
    from .account_types import available_cash_codes
    codes, found = available_cash_codes(), {}
    for rt in schedules:
        account = rt.from_account if rt.transaction_type == 'TRANSFER' else rt.account
        if rt.transaction_type != 'INCOME' and account and account.account_type in codes:
            found[account.id] = account
    return found


def short_accounts(schedules, balances: dict, currency: str, today: date) -> list[Alert]:
    """An account whose scheduled payments of the next days come to more than it will have by then."""
    from .calendar_data import occurrences
    last = today + timedelta(days=SHORT_DAYS)
    accounts, moves = paying_accounts(schedules), {}
    for rt in schedules:
        if not _usable(rt) or not rt.next_due_date or rt.next_due_date > last:
            continue
        leaves, enters = (rt.from_account, rt.to_account) if rt.transaction_type == 'TRANSFER' else (
            (None, rt.account) if rt.transaction_type == 'INCOME' else (rt.account, None))
        for day in occurrences(rt, min(rt.next_due_date, today), last):
            for account, sign in ((leaves, -1), (enters, 1)):
                if account and account.id in accounts:
                    amount = _in_account(rt, account, currency)
                    if amount:
                        moves.setdefault(account.id, []).append((max(day, today), -sign, amount, rt))   # money in comes first
    out = []
    for account_id, rows in moves.items():
        account = accounts[account_id]
        has = Decimal(str(balances.get(account_id, account.balance) or 0))
        if has <= 0:                    # not kept up to date: it would be "short" every day
            continue
        rows.sort(key=lambda row: row[:2])
        days = sorted({row[0] for row in rows})
        for day in days:
            until = [row for row in rows if row[0] <= day]
            comes = sum((row[2] for row in until if row[1] < 0), ZERO)
            goes = [row for row in until if row[1] > 0]
            needs = sum((row[2] for row in goes), ZERO)
            gap = needs - has - comes
            if gap > 0:
                out.append(_short_alert(account, day, today, gap, needs, has + comes, comes > 0, goes))
                break
    return out


def _short_alert(account, day, today, gap, needs, has, arriving, goes) -> Alert:
    own = account.currency
    args = {'account': _short_name(account.name), 'amount': money_exact(gap, own), 'day': _day(day, today)}
    title = _due(day, today, _('%(account)s is %(amount)s short for %(day)s'), _('%(account)s is %(amount)s short today'),
                 _('%(account)s is %(amount)s short for tomorrow')) % args
    n = len(goes)
    first = ngettext('%(n)s payment needs %(needs)s.', '%(n)s payments need %(needs)s.', n) % {
        'n': translate_digits(str(n)), 'needs': money_exact(needs, own)}
    second = (_('It will have %(has)s.') if arriving else _('It has %(has)s.')) % {'has': money_exact(has, own)}
    quiet = (_due(day, today, _('An account is short for %(day)s'), _('An account is short today'),
                  _('An account is short for tomorrow')) % args, _('There’s still time to move money.'))
    return Alert(
        'short', f'short-{account.id}-{day.isoformat()}', title, f'{first} {second}',
        f"{reverse('transfer-create')}?to_account={account.id}&amount={gap.quantize(Decimal('0.01'), ROUND_CEILING)}",
        needs_you=True, expires=day, do='move', later='tomorrow', quiet=quiet,
        covers=tuple(dict.fromkeys(payment_slug(row[3], row[0]) for row in goes)))


def _payment_link(rt) -> str:
    if rt.transaction_type == 'INSURANCE_PREMIUM':
        linked = rt.physical_asset.linked_accounts.first() if rt.physical_asset else None
        return reverse('account-detail', args=[linked.uuid]) if linked else reverse('account-list')
    if rt.transaction_type == 'LOAN' and rt.loan:
        return reverse('loan-detail', args=[rt.loan.uuid])
    return reverse({'EXPENSE': 'expense-list', 'INCOME': 'income-list', 'TRANSFER': 'transfer-list'}.get(
        rt.transaction_type, 'recurring-list'))


def _payment_name(rt) -> str:
    if rt.transaction_type == 'INSURANCE_PREMIUM' and rt.physical_asset:
        return rt.physical_asset.name
    return rt.description


def payments_ahead(schedules, today: date, said) -> list[Alert]:
    """What goes out (as one alert) and what comes in, the day before. ``said(slug)`` leaves out what was mentioned before."""
    day = today + timedelta(days=PAYMENT_DAYS)
    due = [rt for rt in schedules if rt.next_due_date == day and not said(payment_slug(rt, day))]
    out, when = [], {'day': _day(day, today)}
    goes = [rt for rt in due if rt.transaction_type != 'INCOME']
    for rt in due if len(goes) == 1 else [rt for rt in due if rt.transaction_type == 'INCOME']:
        name, coming = _short_name(_payment_name(rt)), rt.transaction_type == 'INCOME'
        account = rt.from_account if rt.transaction_type == 'TRANSFER' else rt.account
        args = {'name': name, **when, 'amount': money_exact(rt.amount, rt.currency), 'account': account.name if account else ''}
        if coming:
            title, text = _('%(name)s is expected on %(day)s'), _('%(amount)s, into %(account)s.')
            quiet = (_('Money is expected on %(day)s') % when, _('Open the app to see it.'))
        else:
            title, text = _('%(name)s is due on %(day)s'), _('%(amount)s, from %(account)s. We’ll add it for you.')
            quiet = (_('A payment is due on %(day)s') % when, _('Open the app to see it.'))
        out.append(Alert('bills', payment_slug(rt, day), title % args, text % args if account else f"{args['amount']}.",
                         _payment_link(rt), expires=day, quiet=quiet, related=rt))
    if len(goes) > 1:
        n = translate_digits(str(len(goes)))
        total = sum((Decimal(str(rt.base_amount or rt.amount)) for rt in goes), ZERO)
        title = _('%(n)s payments are due on %(day)s') % {'n': n, **when}
        out.append(Alert(
            'bills', f'payments-{day.isoformat()}-{min(rt.id for rt in goes)}', title,
            _('%(names)s: %(total)s in all. We’ll add them for you.') % {
                'names': _names([_payment_name(rt) for rt in goes]), 'total': money_exact(total, goes[0].user.profile.currency)},
            reverse('recurring-list'), expires=day, quiet=(title, _('Open the app to see them.')),
            covers=tuple(payment_slug(rt, day) for rt in goes)))
    return out


def next_day_of_month(day: int, today: date) -> date:
    this = get_safe_date(today.year, today.month, day)
    return this if this >= today else get_safe_date(today.year + today.month // 12, today.month % 12 + 1, day)


def cards(accounts, balances: dict, today: date) -> list[Alert]:
    """A card to pay in the next days, with what is owed; or, when we do not know its due day, a bill about to close."""
    out = []
    for card in accounts:
        owed = max(-Decimal(str(balances.get(card.id, card.balance) or 0)), ZERO)
        link, name, amount = reverse('account-detail', args=[card.uuid]), _short_name(card.name), money_exact(owed, card.currency)
        if card.credit_card_due_day:
            due = next_day_of_month(card.credit_card_due_day, today)
            if owed <= 0 or (due - today).days > CARD_DAYS:
                continue
            args = {'card': name, 'day': _day(due, today)}
            title = _due(due, today, _('Your %(card)s bill is due on %(day)s'), _('Your %(card)s bill is due today'),
                         _('Your %(card)s bill is due tomorrow')) % args
            quiet = _due(due, today, _('A card bill is due on %(day)s'), _('A card bill is due today'), _('A card bill is due tomorrow')) % args
            out.append(Alert(
                'card', f'card-due-{card.id}-{due.isoformat()}', title, _('You owe %(amount)s.') % {'amount': amount},
                f"{reverse('transfer-create')}?to_account={card.id}&amount={owed.quantize(Decimal('0.01'))}",
                needs_you=True, expires=due, do='pay', later='tomorrow', quiet=(quiet, _('Open the app to pay it.'))))
        elif card.credit_card_billing_day and next_day_of_month(card.credit_card_billing_day, today) == today + timedelta(days=CARD_DAYS):
            closes = today + timedelta(days=CARD_DAYS)
            args = {'card': name, 'day': _day(closes, today)}
            out.append(Alert(
                'card', f'billing-{card.id}-{closes.year}-{closes.month}', _('%(card)s closes its bill on %(day)s') % args,
                _('You owe %(amount)s so far.') % {'amount': amount} if owed else _('Nothing is owed so far.'), link, expires=closes,
                quiet=(_('A card closes its bill on %(day)s') % args, _('Open the app to see it.'))))
    return out


def emis(loans, today: date) -> list[Alert]:
    """Loans whose EMI the person records themselves: on the day a month after the last one, ask whether it went out.
    ``loans``: [(loan, its last repayment)]. (An EMI on a schedule is added by the app.)"""
    out = []
    for loan, last in loans:
        due = get_safe_date(last.date.year + last.date.month // 12, last.date.month % 12 + 1, last.date.day)
        if not due <= today <= due + timedelta(days=EMI_GRACE_DAYS):
            continue
        args = {'loan': _short_name(loan.name), 'day': translate_digits(date_format(due, 'l'))}
        late = today > due
        title = (_('Your %(loan)s EMI was due on %(day)s') if late else _('Your %(loan)s EMI is due today')) % args
        quiet = (_('An EMI was due on %(day)s') if late else _('An EMI is due today')) % args
        out.append(Alert(
            'emi', f'emi-{loan.id}-{due.isoformat()}', title,
            _('%(amount)s, like last time. Did it go out?') % {'amount': money_exact(last.amount, loan.currency)},
            f"{reverse('pay-emi')}?loan={loan.uuid}", needs_you=True, expires=due + timedelta(days=EMI_GRACE_DAYS), do='emi',
            later='tomorrow', quiet=(quiet, _('Did it go out?')), extra={'loan': loan.id, 'due': due.isoformat()}))
    return out


# ── Budgets ──────────────────────────────────────────────────────────────────────────────────

def budgets(rows, start: date, end: date, key: date, currency: str, today: date, said) -> list[Alert]:
    """``rows``: [(category id, name, spent, limit)] of the budget month ``start`` to ``end``."""
    from .budgets import budget_status, percent_used
    elapsed, length, left_days = (today - start).days + 1, (end - start).days + 1, (end - today).days + 1
    near, over = [], []
    for cat_id, name, spent, limit in rows:
        spent, limit = Decimal(str(spent or 0)), Decimal(str(limit))
        status, tail = budget_status(spent, limit), f'{cat_id}-{key.year}-{key.month}'
        early = (percent_used(spent, limit) >= PACE_FROM_PERCENT and elapsed >= PACE_FROM_DAY and spent / elapsed * length > limit)
        if status == 'over':
            over.append((f'budget-exceeded-{tail}', name, spent, limit))
        elif status == 'limit' or (status != 'nolimit' and early):
            near.append((f'budget-warning-{tail}', name, spent, limit))
    near, over = [r for r in near if not said(r[0])], [r for r in over if not said(r[0])]
    out, common = [], {'type': 'ANALYTICS', 'expires': end}
    for found, is_over in ((over, True), (near, False)):
        if len(found) == 1:
            slug, name, spent, limit = found[0]
            args = {'category': _short_name(name)}
            if is_over:
                title = _('%(category)s is over its limit') % args
                text = _('%(spent)s spent of %(limit)s.') % {'spent': money_exact(spent, currency), 'limit': money_exact(limit, currency)}
            else:
                title, left = _('%(category)s is close to its limit') % args, limit - spent
                a_day = (left / left_days).quantize(Decimal('1'), ROUND_FLOOR)
                if left <= 0:
                    text = _('All %(limit)s is used.') % {'limit': money_exact(limit, currency)}
                else:
                    text = ngettext('%(left)s left for %(n)s day.', '%(left)s left for %(n)s days.', left_days) % {
                        'left': money_exact(left, currency), 'n': translate_digits(str(left_days))}
                    if a_day >= 1 and left_days > 1:
                        text += ' ' + _('%(amount)s a day keeps you within it.') % {'amount': money_whole(a_day, currency)}
            out.append(Alert('budget', slug, title, text, reverse('expense-list') + '?' + _query(category=name), quiet=(
                _('A budget is over its limit') if is_over else _('A budget is close to its limit'), _('Open the app to see it.')), **common))
        elif found:
            title = (_('%(n)s budgets are over their limits') if is_over else _('%(n)s budgets are close to their limits')) % {
                'n': translate_digits(str(len(found)))}
            out.append(Alert('budget', f"budgets-{'over' if is_over else 'near'}-{today.isoformat()}", title,
                             _names([r[1] for r in found]) + '.', reverse('budget'), quiet=(title, _('Open the app to see them.')),
                             covers=tuple(r[0] for r in found), **common))
    return out


def _query(**params) -> str:
    from urllib.parse import quote, urlencode
    return urlencode(params, quote_via=quote)


# ── Things to check ──────────────────────────────────────────────────────────────────────────

def duplicates(rows, account_names: dict, currency: str) -> list[Alert]:
    """The same expense typed twice. ``rows`` are ExpenseRow, of the last few days."""
    from .analytics.links import EXPENSE, LinkBuilder
    from .insights.rules.expenses import duplicate_groups
    out = []
    for group in duplicate_groups(rows)[:2]:
        first, ids = group[0], sorted(r.id for r in group)
        args = {'what': _short_name(first.description or first.category), 'amount': money_exact(first.amount, currency),
                'day': date_format(first.date, 'l'), 'account': account_names.get(first.account_id, ''), 'n': translate_digits(str(len(group)))}
        text = _('%(day)s: %(amount)s from %(account)s, entered %(n)s times.') if args['account'] else _('%(day)s: %(amount)s, entered %(n)s times.')
        out.append(Alert(
            'duplicate', f'dup-{ids[0]}-{ids[-1]}', _('Did you add %(what)s twice?') % args if len(group) == 2 else
            _('Did you add %(what)s more than once?') % args, text % args,
            LinkBuilder().transactions(first.date, first.date, types=(EXPENSE,)), type='ANALYTICS', needs_you=True,
            expires=first.date + timedelta(days=7), do='check', later='fine',
            quiet=(_('Did you add something twice?'), _('Two entries look the same.'))))
    return out


def price_rises(schedules, postings: dict, today: date) -> list[Alert]:
    """A payment the app adds each time, whose last entry the person raised: offer to raise the schedule too.
    ``postings``: {description: (day, amount, currency)} of the latest entry the app added."""
    out, seen = [], set()
    for rt in schedules:
        found = postings.get(rt.description) if rt.transaction_type == 'EXPENSE' and rt.description not in seen else None
        if not found:
            continue
        seen.add(rt.description)
        day, now, currency = found
        before = Decimal(str(rt.amount))
        if currency != rt.currency or before <= 0 or (now - before) / before < PRICE_CHANGE:
            continue
        out.append(Alert(
            'price', f'price-{rt.id}-{day.isoformat()}', _('%(name)s went up by %(amount)s') % {
                'name': _short_name(rt.description), 'amount': money_exact(now - before, currency)},
            _('%(now)s this time, %(before)s before.') % {'now': money_exact(now, currency), 'before': money_exact(before, currency)},
            f"{reverse('recurring-edit', args=[rt.uuid])}?amount={now}", type='ANALYTICS', expires=day + timedelta(days=14), do='price', later='fine',
            quiet=(_('A payment went up'), _('Open the app to see it.'))))
    return out


# ── Deposits, goals, plan ────────────────────────────────────────────────────────────────────

def deposits(accounts, today: date) -> list[Alert]:
    from .account_valuation import get_maturity_value
    out = []
    for account in accounts:
        day = account.deposit_maturity_date
        if not 0 <= (day - today).days <= MATURITY_DAYS:
            continue
        value = get_maturity_value(account)
        args = {'name': _short_name(account.name), 'day': _day(day, today)}
        out.append(Alert(
            'deposit', f'deposit-{account.id}-{day.isoformat()}',
            _due(day, today, _('%(name)s matures on %(day)s'), _('%(name)s matures today'), _('%(name)s matures tomorrow')) % args,
            _('You’ll get about %(amount)s.') % {'amount': money_whole(value, account.currency)} if value else _('See what you can do with it next.'),
            reverse('account-detail', args=[account.uuid]), type='SYSTEM', expires=day, do='deposit',
            quiet=(_due(day, today, _('A deposit matures on %(day)s'), _('A deposit matures today'), _('A deposit matures tomorrow')) % args,
                   _('Open the app to see it.'))))
    return out


def goal(item, threshold: int) -> Alert:
    args = {'name': _short_name(item.name)}
    title = {100: _('%(name)s is complete'), 90: _('%(name)s is almost there'), 50: _('%(name)s is halfway there')}[threshold] % args
    return Alert('goal', f'milestone-{item.id}-{threshold}', title, _('%(saved)s saved of %(target)s.') % {
        'saved': money_exact(item.current_amount, item.currency), 'target': money_exact(item.target_amount, item.currency)},
        reverse('goal-detail', args=[item.id]), type='MILESTONE',
        quiet=(_('A goal moved forward'), _('Open the app to see it.')))


def plan_ending(profile, day: date, today: date) -> Alert:
    title = _('Your %(plan)s plan ends on %(day)s') % {'plan': profile.get_tier_display(), 'day': _day(day, today)}
    text = _('Renew to keep its features. Your entries stay with you either way.')
    return Alert('plan', f'plan-{day.isoformat()}', title, text, reverse('pricing'), type='SYSTEM', expires=day, quiet=(title, text))


def paused_schedules(waiting, today: date) -> list[Alert]:
    """Schedules the plan has locked, or whose account it has, once a date of theirs has passed with nothing recorded."""
    missed = [rt for rt in waiting if rt.next_due_date and rt.next_due_date <= today]
    if not missed:
        return []
    since, n = min(rt.next_due_date for rt in missed), len(missed)
    title = ngettext('A schedule is paused', '%(n)s schedules are paused', n) % {'n': translate_digits(str(n))}
    text = _('%(names)s: nothing is added while your plan has them locked. If you upgrade, the dates missed since %(day)s are added then.') % {
        'names': _names([_payment_name(rt) for rt in missed]), 'day': _day(since, today)}
    # (one alert for each time this happens: the first missed date stays the same for as long as they are locked)
    return [Alert('plan', f'{PAUSED}{since.isoformat()}', title, text, reverse('recurring-list'), quiet=(title, _('Open the app to see them.')),
                  extra={'schedules': [rt.pk for rt in missed]})]


def tell_caught_up(user, added: dict) -> None:
    """The missed dates of schedules that were paused have just been recorded, all at once: say so. ``added``: {schedule id: how many}."""
    from .models import Notification
    told = [note for note in Notification.objects.filter(user=user, slug__startswith=PAUSED)
            if set((note.metadata or {}).get('schedules') or ()) & set(added)]
    if not told:
        return                                      # (never paused: its own start date was in the past, which the person chose)
    paused = {pk for note in told for pk in note.metadata['schedules']}
    n = sum(count for pk, count in added.items() if pk in paused)
    with translation.override(user.profile.language or 'en'):
        title = ngettext('%(n)s entry was added for a date your plan had paused', '%(n)s entries were added for dates your plan had paused', n) % {
            'n': translate_digits(str(n))}
        Notification.objects.create(
            user=user, kind='plan', notification_type='RECURRING', slug=f'caught-up-{told[0].slug[len(PAUSED):]}', title=title[:255], link=reverse('all-transactions'),
            message=_('Your schedules are open again, and what they missed is recorded on its own dates. Delete any that did not happen.'),
            metadata={'quiet': [title[:255], _('Open the app to see them.')]})
    for note in told:
        note.is_read, note.metadata = True, {**note.metadata, 'schedules': [pk for pk in note.metadata['schedules'] if pk not in added]}
        note.save(update_fields=['is_read', 'metadata'])


# ── The lock screen ──────────────────────────────────────────────────────────────────────────

def answer_token(notification) -> str:
    """Lets the buttons on the notification itself answer for this one alert, from the service worker, signed in or not."""
    return signing.dumps({'n': notification.pk, 'u': notification.user_id, 't': int(time.time())}, salt=ANSWER_SALT, compress=True)


def read_answer_token(token: str):
    from .models import Notification
    try:
        data = signing.loads(token, salt=ANSWER_SALT, max_age=ANSWER_MAX_AGE)
        return Notification.objects.select_related('user__profile').filter(pk=data['n'], user_id=data['u'], user__is_active=True).first()
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        return None


def push_payload(notification, chosen: dict) -> dict:
    """What the phone shows. Figures and names only for someone who asked for them. (iPhone shows no buttons: a tap opens the
    app at the right page.)"""
    meta = notification.metadata or {}
    quiet = meta.get('quiet') or ()
    show = chosen['amounts'] or len(quiet) != 2
    head, body = (notification.title, notification.message) if show else quiet
    payload = {'head': head, 'body': body, 'url': reverse('notification-redirect', args=[notification.uuid]), 'tag': f'alert-{notification.pk}'}
    do = meta.get('do')
    if notification.needs_you and do:
        first = ({'action': 'record', 'title': pgettext('EMI', 'Yes, record it')} if do == 'emi' else {'action': 'open', 'title': button_label(do)})
        payload['actions'] = [first]
        if meta.get('later') == 'tomorrow':
            payload['actions'].append({'action': 'tomorrow', 'title': _('Tomorrow')})
        payload['alert'] = {'answer_url': reverse('alert-answer'), 'token': answer_token(notification),
                            'failed': {'head': _("We couldn't save that"), 'body': _('Tap to open the app and answer there.')}}
    return payload


def answer(notification, do: str, today: date | None = None) -> bool:
    """Tomorrow: put it off. Fine: it is as it should be. Undo: take either back."""
    today = today or timezone.localdate()
    if do == 'tomorrow':
        notification.snoozed_until, notification.pushed_at = today + timedelta(days=1), None
        if notification.expires_on and notification.expires_on <= today:
            notification.expires_on = notification.snoozed_until        # asked for on its last day: it still comes back
    elif do == 'fine':
        notification.is_read = True
    elif do == 'undo':
        notification.is_read, notification.snoozed_until = False, None
    else:
        return False
    notification.save(update_fields=['snoozed_until', 'pushed_at', 'is_read', 'expires_on'])
    return True


def record_emi(notification) -> bool:
    """"Yes, record it" on the lock screen: the same amount from the same account as last time, on the day it was due. Tapped
    twice, or already entered by hand, it is recorded once."""
    from django.db import transaction

    from .forms import LoanRepaymentForm
    from .models import Loan
    meta = notification.metadata or {}
    if meta.get('do') != 'emi':
        return False
    with transaction.atomic():
        loan = Loan.objects.select_for_update().filter(pk=meta.get('loan'), user_id=notification.user_id, is_active=True).first()
        due = date.fromisoformat(meta['due'])
        last = loan.repayments.filter(is_deleted=False).order_by('-date', '-id').first() if loan else None
        if last is None or notification.user.profile.is_loan_locked(loan):
            return False
        if last.date < due - timedelta(days=EMI_GRACE_DAYS):
            form = LoanRepaymentForm({'from_account': last.from_account_id or '', 'amount': str(last.amount), 'date': due.isoformat(),
                                      'principal_portion': '', 'interest_portion': ''}, user=notification.user, loan=loan)
            if not form.is_valid():
                return False
            repayment = form.save(commit=False)
            repayment.loan = loan
            repayment.save()
    notification.is_read = True
    notification.save(update_fields=['is_read'])
    return True

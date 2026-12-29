"""Purchases of holdings.

A holding's units and average cost are worked out from its HoldingTransaction rows (weighted-average cost), so
every rupee that went into a fund is on record, and a transfer into an investment account can say how much of
it went to which fund.

Rules:
  * A purchase needs any two of units, price per unit and amount; the third is worked out.
  * A purchase may be tied to the Transfer that paid for it; the purchases of one transfer never add up to
    more than the transfer (same currency only).
  * A holding that has units but no purchase rows (made before this existed, or by a flow) gets an opening
    purchase from its current units and cost the first time it changes.
  * Only accounts valued from their holdings take holdings (account_types.holdings_codes()).
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from .account_types import holdings_codes
from .fund_search import fund_name_filter, fund_search_words

D2 = Decimal('0.01')
D6 = Decimal('0.000001')
MAX_UNITS = Decimal('10') ** 9
MAX_AMOUNT = Decimal('10') ** 13
MAX_ALLOCATION_ROWS = 20

INSTRUMENT_TYPES = {
    'MUTUAL_FUND': 'MF', 'INVESTMENT': 'MF', 'ULIP': 'MF',
    'DEMAT': 'STOCK', 'ETF': 'STOCK',
}


class HoldingError(ValueError):
    """A purchase that cannot be recorded; str() is a translated message for the user."""


def instrument_type_for(account) -> str:
    return INSTRUMENT_TYPES.get(account.account_type, 'OTHER')


SCHEME_CODE = re.compile(r'[0-9]{1,12}')           # ASCII digits only (\d would also accept Devanagari or Arabic digits)


def clean_scheme_code(value) -> str:
    """The AMFI scheme code as typed ('' when none was given). Codes are plain numbers (101234); anything else is
    refused here because the code is later put into a request URL to the NAV service."""
    code = str(value or '').strip()
    if code and not SCHEME_CODE.fullmatch(code):
        raise HoldingError(_('A fund code is a number, for example 101234.'))
    return code


def _positive(value, label):
    if value is None or str(value).strip() == '':
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise HoldingError(_('Enter a valid number for %(field)s.') % {'field': label}) from None
    if not number.is_finite() or number <= 0:
        raise HoldingError(_('%(field)s must be greater than zero.') % {'field': label})
    return number


def derive_purchase(units=None, price=None, amount=None):
    """(units, price, amount) from any two of them. Units are kept to 6 places, amount to 2, price to 6."""
    u, p, a = _positive(units, _('Units')), _positive(price, _('Price per unit')), _positive(amount, _('Amount'))
    if sum(x is not None for x in (u, p, a)) < 2:
        raise HoldingError(_('Enter any two of units, price per unit and amount.'))
    if u is not None and a is not None:
        p = a / u
    elif u is not None:
        a = u * p
    else:
        u = a / p
    if u >= MAX_UNITS or a >= MAX_AMOUNT or p >= MAX_UNITS:
        raise HoldingError(_('That amount is too large.'))
    u, a, p = u.quantize(D6), a.quantize(D2), p.quantize(D6)
    if u <= 0 or a <= 0 or p <= 0:
        raise HoldingError(_('That purchase is too small to record.'))
    return u, p, a


def resolve_scheme_code(name, instrument_type):
    """AMFI scheme code for a fund name ('' if none). Only mutual funds are looked up: a stock's name must
    never be matched to a fund.

    A name is matched only when it points to one scheme: the full name, or a part of a name that exactly one scheme has. A part
    several schemes share ("UTI Nifty 50": direct or regular?) matches none, so the person picks from the search results instead
    of the first of several being chosen for them."""
    name = (name or '').strip()
    if instrument_type != 'MF' or not name:
        return ''
    from .models import AMFIScheme

    exact = list(AMFIScheme.objects.filter(scheme_name__iexact=name)[:2])
    if len(exact) == 1:
        return exact[0].scheme_code
    known = list(AMFIScheme.objects.filter(scheme_name__icontains=name)[:2])
    if len(known) == 1:
        return known[0].scheme_code
    if known:
        return ''                      # (several: not for the network to guess between either)
    # Written the way investment apps write it ("X Fund Direct Growth"), which is not how AMFI does
    words = fund_search_words(name)
    if 'direct' in words or 'regular' in words:
        worded = list(AMFIScheme.objects.filter(fund_name_filter(words))[:2])
        if len(worded) == 1:
            return worded[0].scheme_code
        if worded:
            return ''
    try:
        import urllib.parse

        import requests
        resp = requests.get(f"https://api.mfapi.in/mf/search?q={urllib.parse.quote(name)}",
                            headers={'User-Agent': 'TrackMyRupee/1.0'}, timeout=5)
        if resp.status_code == 200:
            data = resp.json() or []
            if len(data) == 1:
                return str(data[0].get('schemeCode'))
            same = [row for row in data if str(row.get('schemeName', '')).strip().lower() == name.lower()]
            if len(same) == 1:
                return str(same[0].get('schemeCode'))
    except Exception:
        pass
    return ''


def money(value, currency):
    """An amount for a sentence, grouped the way the currency is written (₹1,23,456.50, $123,456.50)."""
    from .templatetags.digit_filters import _exact_money

    return _exact_money(value, currency)


def _check_date(date):
    if date is None:
        return timezone.localdate()
    if date > timezone.localdate():
        raise HoldingError(_('The date cannot be in the future.'))
    return date


def unallocated_amount(transfer, exclude_id=None) -> Decimal:
    """What is left of a transfer after the purchases tied to it."""
    rows = transfer.holding_allocations.all()
    if exclude_id:
        rows = rows.exclude(pk=exclude_id)
    return transfer.amount - (rows.aggregate(t=Sum('amount'))['t'] or Decimal('0'))


def _check_transfer(holding, transfer, amount, exclude_id=None):
    if transfer is None:
        return
    account = holding.account
    if transfer.user_id != account.user_id or transfer.to_account_id != account.id:
        raise HoldingError(_('That transfer did not go into this account.'))
    if transfer.from_account.currency != account.currency:
        raise HoldingError(_('A transfer between accounts in different currencies cannot be allocated to funds.'))
    if amount > unallocated_amount(transfer, exclude_id):
        raise HoldingError(_('Only %(left)s of that transfer is left to allocate.') % {
            'left': money(unallocated_amount(transfer, exclude_id), account.currency)})


def recompute(holding_id, removed=False):
    """Set a holding's units and average cost from its purchases and sales (weighted-average cost), and keep the
    ledger entry of each sale's profit or loss in step. Called whenever a purchase is saved or deleted. With no
    rows left (``removed``: its last one just went) the holding is closed. A sale that brings the units to zero
    closes it too."""
    from .models import Holding, HoldingTransaction
    from .signals import invalidate_dashboard_cache

    holding = Holding.objects.select_related('account').filter(pk=holding_id).first()
    if holding is None:
        return
    rows = list(HoldingTransaction.objects.filter(holding_id=holding_id, units__isnull=False)
                .order_by('date', 'id').values('id', 'kind', 'date', 'units', 'amount',
                                               'realized_income_id', 'realized_loss_id'))
    if not rows:
        if removed and not HoldingTransaction.objects.filter(holding_id=holding_id).exists():
            Holding.objects.filter(pk=holding_id).update(units=Decimal('0'), avg_cost=None, is_active=False,
                                                         updated_at=timezone.now())
            invalidate_dashboard_cache(user_id=holding.account.user_id)
        return
    units, cost = Decimal('0'), Decimal('0')
    for row in rows:
        if row['kind'] == 'SELL':
            sold = min(row['units'], units) if units > 0 else Decimal('0')
            cost_out = cost / units * sold if units > 0 else Decimal('0')
            # what came in minus what the sold units cost; a sale of more than was held is counted as held
            proceeds = row['amount'] * (sold / row['units']) if row['units'] else Decimal('0')
            cost -= cost_out
            units -= sold
            _sync_realized(holding, row, (proceeds - cost_out).quantize(D2))
        else:
            units += row['units']
            cost += row['amount']
    units = units.quantize(D6)
    changes = {'units': units, 'avg_cost': (cost / units).quantize(D6) if units > 0 else None,
               'updated_at': timezone.now()}
    if units <= 0:
        changes['is_active'] = False
    Holding.objects.filter(pk=holding_id).update(**changes)
    invalidate_dashboard_cache(user_id=holding.account.user_id)


def reopen_if_sold_out(holding_id):
    """A sold-out holding whose sale was deleted or reduced holds units again: bring it back to the list. Call it only
    for a holding that was sold out before the change (a holding the person removed stays removed)."""
    from .models import Holding
    from .signals import invalidate_dashboard_cache

    holding = Holding.objects.select_related('account').filter(pk=holding_id, is_active=False, units__gt=0).first()
    if holding is None:
        return False
    Holding.objects.filter(pk=holding_id).update(is_active=True, updated_at=timezone.now())
    invalidate_dashboard_cache(user_id=holding.account.user_id)
    return True


def _sync_realized(holding, row, realized):
    """Make the account's ledger carry the profit or loss of one sale: Investment Returns income for a profit, a
    capital event for a loss, nothing for break-even. What already exists is updated, never duplicated."""
    from .models import CapitalEvent, HoldingTransaction, Income

    account = holding.account
    name = holding.instrument_name
    income = Income.objects.filter(pk=row['realized_income_id']).first() if row['realized_income_id'] else None
    event = CapitalEvent.objects.filter(pk=row['realized_loss_id']).first() if row['realized_loss_id'] else None
    if realized > 0:
        if event:
            event.delete()
            event = None
        if income is None:
            income = Income.objects.create(
                user_id=account.user_id, date=row['date'], amount=realized, account=account, currency=account.currency,
                source='Investment Returns', source_type='Investment Returns',
                description=_('Profit on selling %(name)s') % {'name': name})
        elif income.amount != realized or income.date != row['date']:
            income.amount, income.date = realized, row['date']
            income.save()
    elif realized < 0:
        if income:
            income.delete()
            income = None
        loss = -realized
        if event is None:
            event = CapitalEvent.objects.create(
                user_id=account.user_id, date=row['date'], amount=loss, account=account, currency=account.currency,
                subtype='investment_loss', note=_('Loss on selling %(name)s') % {'name': name})
        elif event.amount != loss or event.date != row['date']:
            event.amount, event.date = loss, row['date']
            event.save()
    else:
        if income:
            income.delete()
            income = None
        if event:
            event.delete()
            event = None
    wanted = (income.pk if income else None, event.pk if event else None)
    if wanted != (row['realized_income_id'], row['realized_loss_id']):
        HoldingTransaction.objects.filter(pk=row['id']).update(realized_income_id=wanted[0], realized_loss_id=wanted[1])


def remove_realized(tx):
    """Take a sale's profit or loss out of the account's ledger (the links are read fresh from the database)."""
    from .models import CapitalEvent, HoldingTransaction, Income

    links = HoldingTransaction.objects.filter(pk=tx.pk).values('realized_income_id', 'realized_loss_id').first()
    if not links:
        return
    for model, key in ((Income, 'realized_income_id'), (CapitalEvent, 'realized_loss_id')):
        if links[key]:
            for linked in model.objects.filter(pk=links[key]):
                try:
                    linked.delete()
                except Exception:       # the account itself may be going away
                    pass


def _check_units_never_negative(holding, *, replace=None, drop_id=None, add=None):
    """Raise unless the holding's purchases and sales, in date order, never sell more than is held at that point,
    and no correction is left taking away more than was paid.
    ``replace`` = (id, date, kind, units, amount) swaps one row; ``add`` = (date, kind, units) is a row not saved yet."""
    from .models import HoldingTransaction

    rows = [(r['date'], r['id'], r['kind'], r['units'], r['amount'])
            for r in HoldingTransaction.objects.filter(holding=holding, units__isnull=False)
            .values('id', 'kind', 'date', 'units', 'amount')
            if r['id'] != drop_id and not (replace and r['id'] == replace[0])]
    if replace:
        rows.append((replace[1], replace[0], replace[2], replace[3], replace[4]))
    if add:
        rows.append((add[0], 10 ** 12, add[1], add[2], Decimal('0')))
    held, cost = Decimal('0'), Decimal('0')
    for _date, _id, kind, units, amount in sorted(rows, key=lambda r: (r[0], r[1])):
        if kind == 'SELL':
            cost -= cost / held * min(units, held) if held > 0 else Decimal('0')
            held -= units
        else:                                                   # (a correction carries its own sign)
            held += units
            cost += amount
        if held < Decimal('-0.0000005'):
            raise HoldingError(_('You cannot sell more units than you hold on that date.'))
        if cost < Decimal('-0.005'):
            raise HoldingError(_('A correction depends on this. Delete the correction first.'))


def opening_notes():
    """'Opening position' in every language the app speaks: the note is saved in the language that was active when the
    row was made, so a row is recognised whatever language is active now."""
    from django.conf import settings
    from django.utils import translation

    notes = set()
    for code, _name in settings.LANGUAGES:
        with translation.override(code):
            notes.add(str(_('Opening position')))
    return notes


def ensure_opening(holding):
    """Give a holding that has units but no purchase rows one opening purchase from what it holds now."""
    from .models import HoldingTransaction

    if holding.transactions.exists() or not holding.units or holding.units <= 0 or holding.avg_cost is None:
        return
    HoldingTransaction.objects.create(
        holding=holding, kind='BUY', date=timezone.localdate(holding.created_at), units=holding.units,
        price=holding.avg_cost, amount=holding.cost_basis, note=_('Opening position'),
    )


def wants_estimate(units, price, amount) -> bool:
    """Only an amount was given: find the NAV and work the units out."""
    blank = lambda v: v is None or str(v).strip() == ''
    return not blank(amount) and blank(units) and blank(price)


def estimate_purchase_terms(scheme_code, scheme_name, order_date, amount, before_cutoff=True, *, fetch=True):
    """Price an amount put into a fund on ``order_date`` at the NAV the AMFI rules give: the units, or
    PENDING while that NAV is not published yet. See nav_rules."""
    from . import nav_provider, nav_rules

    if not scheme_code:
        raise HoldingError(_('Enter the units, or choose a mutual fund so its NAV can be found.'))
    a = _positive(amount, _('Amount'))
    if a is None:
        raise HoldingError(_('Enter the amount.'))
    a = a.quantize(D2)
    category = nav_rules.fund_category(scheme_name)
    holidays = nav_rules.load_holidays(order_date - timedelta(days=15), order_date + timedelta(days=20))
    how, target = nav_rules.nav_target(order_date, before_cutoff=before_cutoff, category=category, holidays=holidays)
    duty = nav_rules.stamp_duty(a)
    if how == nav_rules.BEFORE:
        # a liquid fund looks back: the last NAV it published before the day, which needs no list of holidays
        hit = nav_provider.nav_before(scheme_code, target, fetch=fetch,
                                      skip=lambda day: not nav_rules.is_business_day(day, holidays))
        target = nav_rules.applicable_nav_date(order_date, before_cutoff=before_cutoff, category=category, holidays=holidays)
    else:
        hit = nav_provider.nav_on_or_after(scheme_code, target, fetch=fetch)
    if hit is None:
        return {'status': 'PENDING', 'units': None, 'price': None, 'nav_date': target, 'stamp_duty': duty,
                'amount': a, 'before_cutoff': before_cutoff}
    nav_date, nav = hit
    units = nav_rules.units_for(a, nav, duty)
    if units <= 0:
        raise HoldingError(_('That purchase is too small to record.'))
    return {'status': 'ESTIMATED', 'units': units, 'price': nav.quantize(D6), 'nav_date': nav_date,
            'stamp_duty': duty, 'amount': a, 'before_cutoff': before_cutoff}


def resolve_pending(*, scheme_code=None, holding=None, fetch=True):
    """Fill in the units of purchases that were waiting for a NAV, as far as it is now published."""
    from .models import HoldingTransaction

    pending = HoldingTransaction.objects.filter(status='PENDING', kind='BUY').select_related('holding')
    if scheme_code:
        pending = pending.filter(holding__scheme_code=scheme_code)
    if holding is not None:
        pending = pending.filter(holding=holding)
    done = 0
    for tx in pending:
        try:
            terms = estimate_purchase_terms(tx.holding.scheme_code, tx.holding.instrument_name, tx.date, tx.amount,
                                            tx.before_cutoff, fetch=fetch)
        except HoldingError:
            continue
        if terms['status'] == 'PENDING':
            continue
        tx.units, tx.price, tx.nav_date, tx.stamp_duty = terms['units'], terms['price'], terms['nav_date'], terms['stamp_duty']
        tx.status = 'ESTIMATED'
        tx.save(update_fields=['units', 'price', 'nav_date', 'stamp_duty', 'status'])
        done += 1
    return done


def add_purchase(holding, *, date=None, units=None, price=None, amount=None, transfer=None, note='',
                 estimate=None, before_cutoff=True):
    from .models import HoldingTransaction

    date = _check_date(date)
    extra = {}
    if estimate is None and wants_estimate(units, price, amount):
        estimate = estimate_purchase_terms(holding.scheme_code, holding.instrument_name, date, amount, before_cutoff)
    if estimate is not None:                     # priced from the NAV, outside any database transaction
        u, p, a = estimate['units'], estimate['price'], estimate['amount']
        extra = {'status': estimate['status'], 'nav_date': estimate['nav_date'],
                 'stamp_duty': estimate['stamp_duty'], 'before_cutoff': estimate['before_cutoff']}
    else:
        u, p, a = derive_purchase(units, price, amount)
    with transaction.atomic():
        _check_transfer(holding, transfer, a)
        ensure_opening(holding)
        _check_units_never_negative(holding, add=(date, 'BUY', u if u is not None else Decimal('0')))
        return HoldingTransaction.objects.create(
            holding=holding, kind='BUY', date=date, units=u, price=p, amount=a, transfer=transfer,
            note=(note or '')[:120], **extra,
        )


def update_purchase(tx, *, date=None, units=None, price=None, amount=None, note=None, before_cutoff=None):
    """Change a purchase or a sale. For a purchase, giving units (or a price) confirms it as you know it from
    your statement; giving only the amount prices it from the NAV again. A sale always needs two of units,
    price and amount."""
    if tx.kind == 'ADJ':
        raise HoldingError(_('A correction cannot be edited. Delete it and correct the totals again.'))
    date = _check_date(date or tx.date)
    cutoff = tx.before_cutoff if before_cutoff is None else before_cutoff
    changes = {}
    if tx.kind == 'BUY' and wants_estimate(units, price, amount):
        est = estimate_purchase_terms(tx.holding.scheme_code, tx.holding.instrument_name, date, amount, cutoff)
        u, p, a = est['units'], est['price'], est['amount']
        changes = {'status': est['status'], 'nav_date': est['nav_date'], 'stamp_duty': est['stamp_duty']}
    else:
        u, p, a = derive_purchase(units, price, amount)
        changes = {'status': 'CONFIRMED'}
    with transaction.atomic():
        if tx.kind == 'BUY':
            _check_transfer(tx.holding, tx.transfer, a, exclude_id=tx.pk)
        _check_units_never_negative(tx.holding, replace=(tx.pk, date, tx.kind, u if u is not None else Decimal('0'),
                                              a if u is not None else Decimal('0')))
        tx.date, tx.units, tx.price, tx.amount, tx.before_cutoff = date, u, p, a, cutoff
        for key, value in changes.items():
            setattr(tx, key, value)
        if note is not None:
            tx.note = note[:120]
        # not the realised profit/loss links: recompute owns them, and a stale copy here would orphan them
        tx.save(update_fields=['date', 'units', 'price', 'amount', 'before_cutoff', 'status', 'nav_date',
                               'stamp_duty', 'note'])
    return tx


def add_sale(holding, *, date=None, units=None, price=None, amount=None, note=''):
    """Sell units of a holding. Needs two of units, price per unit and amount received. The money becomes cash
    in the same account; the profit or loss against the average cost is recorded in the account's ledger."""
    from .models import HoldingTransaction

    u, p, a = derive_purchase(units, price, amount)
    date = _check_date(date)
    with transaction.atomic():
        ensure_opening(holding)
        _check_units_never_negative(holding, add=(date, 'SELL', u))
        return HoldingTransaction.objects.create(
            holding=holding, kind='SELL', date=date, units=u, price=p, amount=a, note=(note or '')[:120])


def correct_totals(holding, *, units, invested):
    """Make a holding's totals match a statement: one dated entry for the difference in units and in the amount
    invested. Earlier purchases stay as they are, no money moves, and deleting the entry undoes it."""
    from .models import HoldingTransaction

    u, a = _positive(units, _('Total units')), _positive(invested, _('Total invested'))
    if u is None or a is None:
        raise HoldingError(_('Enter the total units and the total invested.'))
    if u >= MAX_UNITS or a >= MAX_AMOUNT:
        raise HoldingError(_('That amount is too large.'))
    with transaction.atomic():
        if holding.transactions.filter(units__isnull=True).exists():
            raise HoldingError(_('A purchase is still waiting for its NAV. Correct the totals once it has arrived.'))
        ensure_opening(holding)
        holding.refresh_from_db()
        more_units = u.quantize(D6) - holding.units
        more_amount = a.quantize(D2) - holding.cost_basis.quantize(D2)
        if abs(more_units) < Decimal('0.000001') and abs(more_amount) < Decimal('0.01'):
            raise HoldingError(_('Those are already the totals.'))
        return HoldingTransaction.objects.create(
            holding=holding, kind=HoldingTransaction.ADJUST, date=timezone.localdate(),
            units=more_units, price=None, amount=more_amount)


def invest_sources(holding):
    """Where the money for buying a holding can come from: the cash accounts in the holding's currency, and the cash
    already waiting in its own account. [{'value': 'cash' | 'account:<id>', 'label', 'balance'}], the waiting cash first."""
    from .account_types import available_cash_codes
    from .account_valuation import holdings_cash_summary
    from .ledger_read_service import LedgerReadService
    from .models import Account

    account = holding.account
    out = []
    waiting = holdings_cash_summary([account]).get(account.id, {}).get('uninvested', Decimal('0'))
    if waiting > 0:
        out.append({'value': 'cash', 'label': _('Cash already in %(account)s') % {'account': account.name},
                    'balance': waiting})
    cash = list(Account.objects.filter(user_id=account.user_id, is_active=True, currency=account.currency,
                                       account_type__in=available_cash_codes()).exclude(pk=account.pk).order_by('name'))
    balances = LedgerReadService.get_account_balances(cash) if cash else {}
    for a in cash:
        out.append({'value': f'account:{a.pk}', 'label': a.name, 'balance': Decimal(str(balances.get(a.id, a.balance)))})
    return out


def invest(holding, *, amount, date, source=None, before_cutoff=True):
    """Put an amount into a fund in one step: when the money comes from another account the transfer is recorded too,
    and the units are worked out from the NAV. ``source`` is the paying account, or None to use the cash already waiting
    in the fund's account. Returns (purchase, transfer or None)."""
    from django.core.exceptions import ValidationError

    from .account_types import available_cash_codes
    from .account_valuation import holdings_cash_summary
    from .models import Transfer

    account = holding.account
    a = _positive(amount, _('Amount'))
    if a is None:
        raise HoldingError(_('Enter the amount.'))
    a = a.quantize(D2)
    date = _check_date(date)
    estimate = estimate_purchase_terms(holding.scheme_code, holding.instrument_name, date, a, before_cutoff)
    if source is None:
        waiting = holdings_cash_summary([account]).get(account.id, {}).get('uninvested', Decimal('0'))
        if a > waiting:
            raise HoldingError(_('Only %(left)s is waiting as cash in %(account)s. Choose an account to pay from.') % {
                'left': money(waiting, account.currency), 'account': account.name})
    elif (source.user_id != account.user_id or not source.is_active or source.pk == account.pk
          or source.account_type not in available_cash_codes()):
        raise HoldingError(_('Choose one of your cash or bank accounts to pay from.'))
    elif source.currency != account.currency:
        raise HoldingError(_('Pay from an account in %(currency)s, the currency of this fund.') % {'currency': account.currency})
    with transaction.atomic():
        transfer = None
        if source is not None:
            try:
                transfer = Transfer.objects.create(
                    user_id=account.user_id, from_account=source, to_account=account, amount=a, date=date,
                    description=_('Invested in %(name)s') % {'name': holding.instrument_name})
            except ValidationError as exc:
                raise HoldingError('; '.join(exc.messages)) from None
        purchase = add_purchase(holding, date=date, amount=a, transfer=transfer, estimate=estimate,
                                before_cutoff=before_cutoff)
    return purchase, transfer


def sell_destinations(holding):
    """Where the money of a sale can be moved to: the cash and bank accounts in the holding's currency, and which one it
    most likely belongs in (the account that paid for the latest purchase). ([{'id', 'name'}], default id or None)."""
    from .account_types import available_cash_codes
    from .models import Account

    account = holding.account
    accounts = list(Account.objects.filter(user_id=account.user_id, is_active=True, currency=account.currency,
                                           account_type__in=available_cash_codes()).exclude(pk=account.pk).order_by('name'))
    last = (holding.transactions.filter(kind='BUY', transfer__isnull=False).select_related('transfer')
            .order_by('-date', '-id').first())
    wanted = last.transfer.from_account_id if last else None
    default = wanted if any(a.pk == wanted for a in accounts) else (accounts[0].pk if accounts else None)
    return [{'id': a.pk, 'name': a.name} for a in accounts], default


def sell(holding, *, date=None, units=None, price=None, amount=None, note='', move_to=None):
    """Sell units of a holding (see add_sale). With ``move_to`` (a cash or bank account in the same currency) the money
    is moved there in the same step, as a transfer from the fund's account. Returns (sale, transfer or None)."""
    from django.core.exceptions import ValidationError

    from .account_types import available_cash_codes
    from .models import Transfer

    account = holding.account
    if move_to is not None and (move_to.user_id != account.user_id or not move_to.is_active or move_to.pk == account.pk
                                or move_to.account_type not in available_cash_codes()):
        raise HoldingError(_('Choose one of your cash or bank accounts to move the money to.'))
    if move_to is not None and move_to.currency != account.currency:
        raise HoldingError(_('Move the money to an account in %(currency)s, the currency of this fund.') % {
            'currency': account.currency})
    with transaction.atomic():
        sale = add_sale(holding, date=date, units=units, price=price, amount=amount, note=note)
        transfer = None
        if move_to is not None:
            try:
                transfer = Transfer.objects.create(
                    user_id=account.user_id, from_account=account, to_account=move_to, amount=sale.amount, date=sale.date,
                    description=_('Sold %(name)s') % {'name': holding.instrument_name})
            except ValidationError as exc:
                raise HoldingError('; '.join(exc.messages)) from None
    return sale, transfer


def move_purchases_to_date(transfer, new_date):
    """A transfer was moved to another day: move the fund purchases it paid for with it. A purchase still waiting on
    the NAV, or priced from it (Estimated), is priced again with that day's NAV; one whose units you confirmed from your
    statement keeps its units and price and only changes its date. Returns how many purchases moved."""
    moved = 0
    for tx in list(transfer.holding_allocations.select_related('holding__account', 'transfer__from_account')):
        if tx.date == new_date:
            continue
        if tx.status == 'CONFIRMED' and tx.units is not None:
            update_purchase(tx, date=new_date, units=tx.units, amount=tx.amount)
        else:
            update_purchase(tx, date=new_date, amount=tx.amount)
        moved += 1
    return moved


def delete_purchase(tx):
    """Remove one purchase. A holding keeps at least one; to drop the holding itself, remove the holding."""
    if tx.holding.transactions.count() <= 1:
        raise HoldingError(_('A holding needs at least one purchase. Remove the holding instead.'))
    if tx.kind != 'SELL' and tx.units is not None:
        _check_units_never_negative(tx.holding, drop_id=tx.pk)       # a later sale may depend on it
    tx.delete()


def create_holding(account, *, name, units=None, price=None, amount=None, date=None, scheme_code='', isin='',
                   transfer=None, estimate=None, before_cutoff=True):
    """A new holding with its first purchase. Give units and price/amount, or just an amount for a mutual fund
    to have it priced from the NAV. Returns the holding (its NAV is fetched by the caller)."""
    from .models import Holding

    name = (name or '').strip()
    if not name:
        raise HoldingError(_('Holding name is required.'))
    if account.account_type not in holdings_codes():
        raise HoldingError(_('Holdings can only be added to Mutual Fund, Demat, ETF, SGB, ULIP or Gold accounts.'))
    instrument_type = instrument_type_for(account)
    scheme_code = clean_scheme_code(scheme_code) or resolve_scheme_code(name, instrument_type)
    purchase_date = _check_date(date)
    if estimate is None and wants_estimate(units, price, amount):
        estimate = estimate_purchase_terms(scheme_code, name, purchase_date, amount, before_cutoff)
    elif estimate is None:
        derive_purchase(units, price, amount)      # fail before anything is created
    with transaction.atomic():
        holding = Holding.objects.create(
            account=account, instrument_name=name[:255], instrument_type=instrument_type, units=Decimal('0'),
            avg_cost=None, currency=account.currency, scheme_code=scheme_code or None,
            isin=(isin or '').strip() or None, is_active=True,
        )
        add_purchase(holding, date=purchase_date, units=units, price=price, amount=amount, transfer=transfer,
                     estimate=estimate, before_cutoff=before_cutoff)
    holding.refresh_from_db()
    return holding


def parse_new_funds(raw):
    """The funds typed while a mutual fund account is being added. ``raw`` is the JSON the page sends:
    [{"name": "", "scheme_code": "", "units": "12.5", "price": "525.66"}]. Returns (rows, what was paid for them);
    raises HoldingError, so nothing is created when a row is incomplete."""
    if raw in (None, '', '[]'):
        return [], Decimal('0.00')
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        data = None
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise HoldingError(_('The funds could not be read. Please try again.'))
    if len(data) > MAX_ALLOCATION_ROWS:
        raise HoldingError(_('You can add at most %(n)d funds at once.') % {'n': MAX_ALLOCATION_ROWS})
    rows, total = [], Decimal('0.00')
    for item in data:
        name, units, price = (str(item.get(key) or '').strip() for key in ('name', 'units', 'price'))
        if not (name or units or price):
            continue
        if not (name and units and price):
            raise HoldingError(_('Enter the fund name, units and average price for each fund.'))
        _units, _price, paid = derive_purchase(units=units, price=price)
        total += paid
        rows.append({'name': name, 'scheme_code': clean_scheme_code(item.get('scheme_code')),
                     'units': units, 'price': price})
    return rows, total


def parse_allocations(raw, *, user, to_account, from_currency, transfer_amount, transfer=None, order_date=None):
    """Validate the 'allocate to funds' rows posted with a transfer. ``raw`` is the JSON the page sends:
    [{"holding_id": 3 | null, "name": "", "scheme_code": "", "amount": "6000", "units": "12.5",
      "cutoff": "before" | "after"}]. A row with no units is priced from the NAV (estimate_purchase_terms),
    which is looked up here, before anything is saved. Returns a list of cleaned rows; raises HoldingError."""
    from .models import Holding

    if raw in (None, '', '[]'):
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise HoldingError(_('The fund allocation could not be read. Please try again.')) from None
    if not isinstance(data, list) or not data:
        return []
    if len(data) > MAX_ALLOCATION_ROWS:
        raise HoldingError(_('You can allocate to at most %(n)d funds at once.') % {'n': MAX_ALLOCATION_ROWS})
    if to_account is None or to_account.user_id != user.id or to_account.account_type not in holdings_codes():
        raise HoldingError(_('Only a transfer into a Mutual Fund, Demat, ETF, SGB, ULIP or Gold account can be allocated to funds.'))
    if from_currency != to_account.currency:
        raise HoldingError(_('A transfer between accounts in different currencies cannot be allocated to funds.'))
    order_date = _check_date(order_date)
    instrument_type = instrument_type_for(to_account)
    rows, total = [], Decimal('0')
    for item in data:
        if not isinstance(item, dict):
            raise HoldingError(_('The fund allocation could not be read. Please try again.'))
        holding = None
        if item.get('holding_id') not in (None, '', 'new'):
            try:
                holding = Holding.objects.select_related('account').get(
                    pk=int(item['holding_id']), account=to_account, is_active=True)
            except (Holding.DoesNotExist, ValueError, TypeError):
                raise HoldingError(_('Choose a fund from the account you are transferring to.')) from None
        elif not (item.get('name') or '').strip():
            raise HoldingError(_('Choose a fund or enter the name of a new one.'))
        name = holding.instrument_name if holding else (item.get('name') or '').strip()
        scheme_code = holding.scheme_code if holding else clean_scheme_code(item.get('scheme_code'))
        before = item.get('cutoff') != 'after'
        row = {'holding': holding, 'name': name, 'scheme_code': scheme_code, 'isin': (item.get('isin') or '').strip(),
               'units': None, 'estimate': None}
        if wants_estimate(item.get('units'), None, item.get('amount')):
            if not scheme_code and holding is None:
                scheme_code = resolve_scheme_code(name, instrument_type)
                row['scheme_code'] = scheme_code
            if not scheme_code:
                raise HoldingError(_('Enter the units for %(name)s: no NAV can be found for it.') % {'name': name})
            row['estimate'] = estimate_purchase_terms(scheme_code, name, order_date, item.get('amount'), before)
            amount = row['estimate']['amount']
        else:
            units, _price, amount = derive_purchase(units=item.get('units'), amount=item.get('amount'))
            row['units'] = units
        row['amount'] = amount
        row['before_cutoff'] = before
        total += amount
        rows.append(row)
    already = transfer_amount
    if transfer is not None and transfer.pk:
        already -= transfer.holding_allocations.aggregate(t=Sum('amount'))['t'] or Decimal('0')
    if total > already:
        raise HoldingError(_('The funds add up to %(total)s, but only %(left)s of this transfer is not already in a fund. '
                             'Lower an amount, or raise the transfer amount.') % {
            'total': money(total, to_account.currency), 'left': money(already, to_account.currency)})
    return rows


def allocate_transfer(transfer, rows):
    """Record the cleaned rows from parse_allocations against a saved transfer. Returns (purchases,
    new_holdings); the caller fetches NAVs for the new holdings."""
    purchases, created = [], []
    with transaction.atomic():
        for row in rows:
            terms = dict(date=transfer.date, amount=row['amount'], transfer=transfer, estimate=row['estimate'],
                         before_cutoff=row['before_cutoff'])
            if row['units'] is not None:
                terms['units'] = row['units']
            if row['holding'] is not None:
                purchases.append(add_purchase(row['holding'], **terms))
            else:
                holding = create_holding(transfer.to_account, name=row['name'], scheme_code=row['scheme_code'],
                                         isin=row['isin'], **terms)
                created.append(holding)
                purchases.append(holding.transactions.get(transfer=transfer))
    return purchases, created


def create_empty_holding(account, *, name, scheme_code='', isin=''):
    """A holding with no purchases yet, for a SIP whose first instalment has not been posted. Its first
    purchase makes it real; until then it has no units and no cost."""
    from .models import Holding

    name = (name or '').strip()
    if not name:
        raise HoldingError(_('Holding name is required.'))
    if account.account_type not in holdings_codes():
        raise HoldingError(_('Holdings can only be added to Mutual Fund, Demat, ETF, SGB, ULIP or Gold accounts.'))
    return Holding.objects.create(
        account=account, instrument_name=name[:255], instrument_type=instrument_type_for(account),
        units=Decimal('0'), avg_cost=None, currency=account.currency, scheme_code=clean_scheme_code(scheme_code) or None,
        isin=(isin or '').strip() or None, is_active=True,
    )


def parse_fund_splits(raw, *, user, from_account, to_account, amount, recurring=None):
    """Validate the 'buy these funds each time' rows posted with a recurring transfer: [{"holding_id": 3 | null,
    "name": "", "scheme_code": "", "amount": "15000"}]. Returns cleaned rows [{'holding', 'name', 'scheme_code',
    'amount'}] (empty list = no split); raises HoldingError. Nothing is created here."""
    from .models import Holding

    if raw in (None, '', '[]'):
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise HoldingError(_('The fund split could not be read. Please try again.')) from None
    if not isinstance(data, list) or not data:
        return []
    if len(data) > MAX_ALLOCATION_ROWS:
        raise HoldingError(_('You can split a transfer between at most %(n)d funds.') % {'n': MAX_ALLOCATION_ROWS})
    if to_account is None or from_account is None or to_account.user_id != user.id \
            or to_account.account_type not in holdings_codes():
        raise HoldingError(_('Funds can only be assigned when the money goes into a Mutual Fund, Demat, ETF, SGB, ULIP or Gold account.'))
    if from_account.currency != to_account.currency:
        raise HoldingError(_('A transfer between accounts in different currencies cannot be assigned to a fund.'))
    rows, seen, total = [], set(), Decimal('0')
    for item in data:
        if not isinstance(item, dict):
            raise HoldingError(_('The fund split could not be read. Please try again.'))
        part = _positive(item.get('amount'), _('Amount'))
        if part is None:
            raise HoldingError(_('Enter an amount for every fund.'))
        part = part.quantize(D2)
        holding, name, code = None, (item.get('name') or '').strip(), clean_scheme_code(item.get('scheme_code'))
        if item.get('holding_id') not in (None, '', 'new'):
            try:
                holding = Holding.objects.get(pk=int(item['holding_id']), account=to_account, is_active=True)
            except (Holding.DoesNotExist, ValueError, TypeError):
                raise HoldingError(_('Choose a fund from the account the money goes into.')) from None
            if not holding.scheme_code:
                raise HoldingError(_('%(name)s has no NAV feed, so it cannot be bought from a schedule.') % {'name': holding.instrument_name})
            key = ('h', holding.pk)
        else:
            if not name:
                raise HoldingError(_('Choose a fund or enter the name of a new one.'))
            code = code or resolve_scheme_code(name, 'MF')
            if not code:
                raise HoldingError(_('Pick %(name)s from the search results so its NAV can be tracked.') % {'name': name})
            key = ('c', code)
        if key in seen:
            raise HoldingError(_('Each fund can appear only once.'))
        seen.add(key)
        total += part
        rows.append({'holding': holding, 'name': name, 'scheme_code': code, 'amount': part})
    if total > amount:
        raise HoldingError(_('The funds add up to %(total)s, more than the %(left)s each instalment moves. '
                             'Lower an amount, or raise the SIP amount.') % {
            'total': money(total, to_account.currency), 'left': money(amount, to_account.currency)})
    return rows


def apply_fund_splits(recurring, rows):
    """Replace a recurring transfer's fund split with the cleaned rows; new funds are created empty."""
    from .models import RecurringFundSplit

    with transaction.atomic():
        recurring.fund_splits.all().delete()
        for row in rows:
            holding = row['holding'] or create_empty_holding(
                recurring.to_account, name=row['name'], scheme_code=row['scheme_code'])
            RecurringFundSplit.objects.create(recurring=recurring, holding=holding, amount=row['amount'])


def _sip_transfers(recurring):
    """The transfers this schedule has posted (linked when it posts them)."""
    from .models import Transfer

    if recurring.transaction_type != 'TRANSFER' or not recurring.pk:
        return Transfer.objects.none()
    return Transfer.objects.filter(recurring_schedule_id=recurring.pk)


def sip_instalments(recurring, limit=5):
    """The latest instalments a recurring transfer into a fund account has posted, newest first: [{'transfer', 'purchases'}],
    where the purchases are what each fund bought (units, or waiting for its NAV)."""
    transfers = (_sip_transfers(recurring).select_related('from_account')
                 .prefetch_related('holding_allocations__holding').order_by('-date', '-id')[:limit])
    return [{'transfer': t, 'purchases': sorted(t.holding_allocations.all(), key=lambda p: p.holding.instrument_name)}
            for t in transfers]


def sip_instalment_count(recurring):
    return _sip_transfers(recurring).count()


def record_instalment(recurring, transfer):
    """Buy each fund of a recurring transfer's split with this instalment. The transfer is already posted, so a
    purchase that cannot be recorded is logged and skipped rather than undoing it; the other funds still go
    through. Returns the purchases made."""
    import logging

    made = []
    for split in recurring.fund_splits.all():
        fund = split.holding
        if not fund.is_active or fund.account_id != transfer.to_account_id:
            continue
        try:
            made.append(add_purchase(fund, date=transfer.date, amount=split.amount, transfer=transfer,
                                     note=(recurring.description or '')[:120]))
        except Exception as exc:        # a NAV lookup that fails must never undo the transfer
            logging.getLogger(__name__).warning(
                "SIP instalment of recurring %s on %s for %s not recorded: %s", recurring.pk, transfer.date,
                fund.pk, exc, exc_info=not isinstance(exc, HoldingError))
    return made

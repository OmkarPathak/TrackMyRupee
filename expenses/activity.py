"""What a person did in their account: added, changed or deleted something, changed a setting, signed in.

Settings, Activity shows it for a year. How it is kept, so that the app stays as fast as it is:

* Only a request that changes something is listened to (``ActivityMiddleware``). Opening a page writes and reads nothing, and
  neither does anything the app does by itself: a schedule that posts, a nightly job, the seed of the demo.
* What was saved is noted as the save happens (Django's signals, for the models in ``WATCHED``) and written once, in one insert,
  after the view has answered. A save that was rolled back leaves no note, and a note that cannot be written never spoils a save.
* The words are put together when the page is shown (activity_page.py), so they follow the person's language.
"""
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.utils import timezone

logger = logging.getLogger(__name__)

KEEP_DAYS = 365
MANY = 10               # more of one kind than this in one request is one line: "30 entries"
NAMED = 3               # which says the names of the first few

ADDED, CHANGED, DELETED, SIGNED_IN = 'ADD', 'CHANGE', 'DELETE', 'SIGNIN'
CLOSED, REOPENED = 'CLOSE', 'REOPEN'
# Switching one of these off or on has a name of its own: {kind: {is_active: the action}}. (A schedule is cancelled, which its words say.)
SWITCHED = {'account': {False: CLOSED, True: REOPENED}, 'holding': {False: DELETED}}

_heard = ContextVar('activity_heard', default=None)


@dataclass
class Heard:
    """What one request has done so far."""
    request: object = None
    device: str = ''
    by: str = ''                    # the assistant that is acting for the person
    actor: int | None = None        # whose request it is, when the request itself does not say (an assistant's)
    muted: int = 0
    notes: list = field(default_factory=list)
    gone: set = field(default_factory=set)


@dataclass
class Watched:
    """A model whose changes are worth a line. ``fields``: what is compared on an edit; ``facts``: what an added or deleted one
    shows. Both are paths as the ORM writes them (``account__name``)."""
    kind: str
    title: str
    fields: tuple
    facts: tuple
    owner: str = 'user_id'
    currency: str = 'currency'
    skip_new: object = None         # a new one that is part of something else is not a line of its own
    edits: bool = True


def _watched():
    from . import models as m
    return {
        m.Expense: Watched('expense', 'description', ('description', 'amount', 'currency', 'category', 'date', 'account__name', 'payment_method'),
                           ('amount', 'category'), skip_new=lambda e: e.import_batch_id),
        m.Income: Watched('income', 'description', ('description', 'amount', 'currency', 'source_type', 'date', 'account__name'),
                          ('amount', 'source_type'), skip_new=lambda i: i.import_batch_id),
        m.Transfer: Watched('transfer', 'description', ('description', 'amount', 'date', 'from_account__name', 'to_account__name'),
                            ('amount', 'from_account__name', 'to_account__name'), currency='from_account__currency',
                            skip_new=lambda t: t.import_batch_id),
        m.CapitalEvent: Watched('purchase', 'note', ('note', 'amount', 'currency', 'date', 'account__name'), ('amount',)),
        m.ImportBatch: Watched('import', 'file_name', (), (), currency=''),
        m.Account: Watched('account', 'name', ('name', 'account_type', 'balance', 'currency', 'credit_limit', 'deposit_rate',
                                               'deposit_maturity_date', 'rd_installment_amount', 'is_active', 'closed_on'), ('account_type', 'balance')),
        m.AccountReconciliation: Watched('check', 'account__name', (), ('statement_balance',), currency='account__currency', edits=False),
        m.Holding: Watched('holding', 'instrument_name', ('instrument_name', 'is_active'), (), owner='account__user_id', currency=''),
        m.HoldingTransaction: Watched('holding_entry', 'holding__instrument_name', ('kind', 'amount', 'date'), ('kind', 'amount'),
                                      owner='holding__account__user_id', currency='holding__currency'),
        m.PhysicalAsset: Watched('asset', 'name', ('name', 'acquisition_cost', 'premium_amount', 'is_active'), ('acquisition_cost',)),
        m.Category: Watched('category', 'name', ('name', 'icon'), (), currency=''),
        m.RecurringTransaction: Watched('schedule', 'description', ('description', 'amount', 'currency', 'frequency', 'category', 'account__name',
                                                                    'start_date', 'end_date', 'is_active'), ('amount', 'frequency')),
        m.Loan: Watched('loan', 'name', ('name', 'initial_principal', 'duration_months', 'start_date'), ('initial_principal',)),
        m.LoanRepayment: Watched('loan_payment', 'loan__name', ('amount', 'date', 'from_account__name'), ('amount',),
                                 owner='loan__user_id', currency='loan__currency'),
        m.LoanInterestRate: Watched('loan_rate', 'loan__name', ('interest_rate', 'effective_date'), ('interest_rate',),
                                    owner='loan__user_id', currency=''),
        m.LoanTopUp: Watched('loan_topup', 'loan__name', ('amount', 'date'), ('amount',), owner='loan__user_id', currency='loan__currency'),
        m.SavingsGoal: Watched('goal', 'name', ('name', 'target_amount', 'target_date'), ('target_amount',)),
        m.GoalContribution: Watched('goal_money', 'goal__name', ('amount', 'date', 'account__name'), ('amount',),
                                    owner='goal__user_id', currency='goal__currency'),
        m.FamilyShare: Watched('share', 'account__name', ('level',), ('level',), owner='owner_id', currency=''),
        m.HouseholdMember: Watched('family', 'household__name', (), (), currency='', edits=False),
        m.UserProfile: Watched('settings', '', SETTINGS, (), currency='', skip_new=lambda p: True),
        User: Watched('settings', '', ('username', 'first_name', 'last_name', 'email'), (), owner='pk', currency='', skip_new=lambda u: True),
    }


SETTINGS = ('currency', 'language', 'daily_reminder', 'reminder_amounts', 'dashboard_view', 'colour_theme', 'wallet_animations', 'simple_layout',
            'count_loan_payments_as_spending', 'salary_date', 'alert_prefs', 'tier')
# That it changed is said, not what to: an address is not copied here, and a layout has no short name
UNSAID = frozenset({'simple_layout', 'alert_prefs', 'email', 'icon'})
# A part of something added in the same request: (kind of the part, kind of the whole)
PARTS = {'schedule': {'loan', 'account', 'asset'}, 'loan_rate': {'loan', 'loan_topup'}, 'loan_payment': set(), 'holding_entry': {'holding'},
         'account': {'asset'}, 'share': {'family'}}
# Taken along when this is deleted: its entries, payments and schedules
TAKES_ALONG = {'account', 'loan', 'goal', 'asset', 'holding'}
WATCHED = {}


# ── Listening ────────────────────────────────────────────────────────────────────────────────────

def device_name(agent, browser=False):
    """"iPhone", or "Chrome, Windows" on a computer. ``browser``: on a phone too ("Safari, iPhone"), for a sign-in."""
    agent = agent or ''
    system = next((name for mark, name in (('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('Windows', 'Windows'),
                                           ('CrOS', 'Chromebook'), ('Macintosh', 'Mac'), ('Linux', 'Linux')) if mark in agent), '')
    seen = next((name for mark, name in (('Edg', 'Edge'), ('OPR/', 'Opera'), ('SamsungBrowser', 'Samsung Internet'), ('Firefox', 'Firefox'),
                                         ('FxiOS', 'Firefox'), ('CriOS', 'Chrome'), ('Chrome', 'Chrome'), ('Safari', 'Safari')) if mark in agent), '')
    if system in ('iPhone', 'iPad', 'Android') and not browser:
        return system
    return ', '.join(part for part in (seen, system) if part)


class ActivityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        heard = Heard(request=request, device=device_name(request.META.get('HTTP_USER_AGENT')))
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            heard.muted = 1             # (a sign-in through Google ends in a GET: signed_in() is heard all the same)
        token = _heard.set(heard)
        try:
            return self.get_response(request)
        finally:
            _heard.reset(token)
            if heard.notes:
                _write(heard)


def _listening():
    heard = _heard.get()
    return heard if heard is not None and not heard.muted else None


def listening():
    return _listening() is not None


@contextmanager
def quiet():
    """What happens in here is the app's own doing, or is told in one line elsewhere."""
    heard = _heard.get()
    if heard is None:
        yield
        return
    heard.muted += 1
    try:
        yield
    finally:
        heard.muted -= 1


def acting(user, app=''):
    """The request is an assistant's, for this person."""
    heard = _heard.get()
    if heard is not None:
        heard.actor, heard.by, heard.device = user.pk, app[:100], ''


def note(owner, action, kind, title='', target='', facts=None, was=None, currency='', anyone=False):
    """One line for the person whose id is ``owner``, once the save it tells of is certain. ``anyone``: also when the request is not
    known to be theirs (a password reset comes from someone not signed in)."""
    heard = _listening()
    if heard is not None:
        _keep(heard, owner, action, kind, title, target, facts, was, currency, anyone)


def _keep(heard, owner, action, kind, title, target, facts, was, currency, anyone=False):
    said = {'owner': owner, 'action': action, 'kind': kind, 'title': str(title or '')[:200], 'target': str(target or ''), 'facts': facts or {},
            'was': was or {}, 'currency': currency or '', 'anyone': anyone}
    transaction.on_commit(lambda: heard.notes.append(said))


def signed_in(sender=None, request=None, user=None, **kwargs):
    heard = _heard.get()
    if heard is None or user is None or user.username == 'demo':
        return
    _keep(heard, user.pk, SIGNED_IN, 'signin', '', '', None, None, '', anyone=True)


def password_changed(sender=None, request=None, user=None, **kwargs):
    if user is not None:
        from .activity_page import setting_label
        note(user.pk, CHANGED, 'settings', setting_label('password'), 'password', facts={'password': None}, anyone=True)


# ── What was saved ───────────────────────────────────────────────────────────────────────────────

def _plain(value):
    if isinstance(value, Decimal):
        return format(value.normalize(), 'f') if value else '0'
    if isinstance(value, date):
        return value.isoformat()
    return value


def _read(instance, path):
    """The value at ``account__name`` of an unsaved or saved instance, as the database would give it."""
    first, _sep, rest = path.partition('__')
    if rest:
        there = getattr(instance, first, None)
        return _read(there, rest) if there is not None else None
    value = getattr(instance, first, None)
    try:
        column = instance._meta.get_field(first)
        value = column.to_python(value)
        if isinstance(value, Decimal):          # (as the column will round it)
            value = round(value, column.decimal_places)
    except Exception:           # (`pk`, `user_id`: not fields by that name)
        pass
    return value


def _title(instance, spec):
    return _read(instance, spec.title) if spec.title else ''


def remember(instance):
    """For one just read from the database and about to be changed: what it holds now is what it was."""
    knew(instance, **{path: _read(instance, path) for path in WATCHED[type(instance)].fields})


def knew(instance, **was):
    """For a caller that has the old values at hand: they are not looked up again when it saves."""
    instance._activity_knew = was


def _before(sender, instance, raw=False, update_fields=None, **kwargs):
    instance.__dict__.pop('_activity_was', None)
    spec = WATCHED[sender]
    if raw or instance.pk is None or instance._state.adding or not spec.edits or not listening():
        return
    paths = spec.fields
    if update_fields is not None:
        # (the app's own bookkeeping names its columns: the balance after an entry, the day a schedule last ran)
        named = set(update_fields) - {'balance'}
        paths = tuple(p for p in paths if p.partition('__')[0] in named or f"{p.partition('__')[0]}_id" in named)
    known = instance.__dict__.pop('_activity_knew', {})
    if paths and known.keys() >= set(paths):
        instance._activity_was = {path: known[path] for path in paths}
    elif paths:
        instance._activity_was = sender._base_manager.filter(pk=instance.pk).values(*paths).first()


def _after(sender, instance, created, raw=False, **kwargs):
    was = instance.__dict__.pop('_activity_was', None)
    if raw or not listening():
        return
    spec = WATCHED[sender]
    if sender.__name__ == 'ImportBatch':
        return None if created else _imported(instance)
    if created:
        if not (spec.skip_new and spec.skip_new(instance)):
            _tell(instance, spec, ADDED, {p: _plain(_read(instance, p)) for p in spec.facts})
        return
    if not was:
        return
    now = {path: _read(instance, path) for path in was}
    changed = [path for path in was if (now[path] or None) != (was[path] or None)]
    if not changed:
        return
    say = lambda path, value: None if path in UNSAID else _plain(value)
    facts, before = {p: say(p, now[p]) for p in changed}, {p: say(p, was[p]) for p in changed}
    if spec.kind == 'settings':             # each setting is a line of its own
        from .activity_page import setting_label
        for path in changed:
            note(_read(instance, spec.owner), CHANGED, 'settings', setting_label(path), path, facts={path: facts[path]}, was={path: before[path]})
        return
    _tell(instance, spec, CHANGED, facts, before)


def _gone(sender, instance, origin=None, **kwargs):
    if sender is User:
        heard = _heard.get()
        if heard is not None:
            heard.gone.add(instance.pk)
        return
    spec = WATCHED[sender]
    if not listening() or spec.kind in ('settings', 'import'):       # (an import is undone, not deleted: see _imported)
        return
    # What goes along with something else (an account's entries) is not a line of its own
    asked = origin is instance or getattr(origin, 'model', None) is sender
    if origin is not None and not asked:
        return
    _tell(instance, spec, DELETED, {p: _plain(_read(instance, p)) for p in spec.facts})


def _tell(instance, spec, action, facts, was=None):
    target = getattr(instance, 'uuid', None) or instance.pk
    if spec.kind == 'holding_entry':
        target = instance.holding_id
    elif spec.kind in ('loan_payment', 'loan_rate', 'loan_topup'):
        target = instance.loan.uuid
    elif spec.kind == 'goal_money':
        target = instance.goal.uuid
    elif spec.kind == 'check':
        target = instance.account.uuid
    note(_read(instance, spec.owner), action, spec.kind, _title(instance, spec), target, facts, was,
         _read(instance, spec.currency) if spec.currency else '')


def _imported(batch):
    # (A file is saved once for each time it is uploaded, with what was written that time: one cut short is a line too, as the
    # person may never come back to it. It is saved as undone once. See importing/service.py and undo.py.)
    wrote = getattr(batch, 'wrote_now', 0)
    if batch.status in (batch.ACTIVE, batch.IMPORTING) and wrote:
        note(batch.user_id, ADDED, 'import', batch.file_name, batch.uuid, {'count': wrote})
    elif batch.status == batch.UNDONE:
        note(batch.user_id, DELETED, 'import', batch.file_name, batch.uuid)


# ── Writing it down ──────────────────────────────────────────────────────────────────────────────

def _settle(notes):
    """One line for each thing: what was added and then touched again in the same request was added; added and taken back is nothing."""
    lines, by_thing = [], {}
    for said in notes:
        thing = (said['owner'], said['kind'], said['target'])
        first = by_thing.get(thing) if said['target'] and said['kind'] in OWN_TARGET else None
        if first is None or said['action'] == ADDED:
            lines.append(said)
            by_thing[thing] = said
        elif said['action'] == DELETED:
            lines.remove(first)
            del by_thing[thing]
            if first['action'] != ADDED:
                lines.append(said)
        elif first['action'] == ADDED:
            first['title'] = said['title'] or first['title']
            first['facts'].update({k: v for k, v in said['facts'].items() if k in first['facts']})
        else:
            first['title'] = said['title'] or first['title']
            first['was'] = {**said['was'], **first['was']}
            first['facts'].update(said['facts'])
    for said in lines:
        if said['action'] == CHANGED and said['was']:       # (changed and changed back)
            same = [k for k, v in said['facts'].items() if k not in UNSAID and v == said['was'].get(k)]
            for k in same:
                del said['facts'][k], said['was'][k]
    lines = [s for s in lines if s['action'] != CHANGED or s['facts']]
    whole = {s['kind'] for s in lines if s['action'] == ADDED}
    lines = [s for s in lines if not (s['action'] == ADDED and PARTS.get(s['kind'], set()) & whole)]
    if any(s['action'] == DELETED and s['kind'] in TAKES_ALONG for s in lines):
        lines = [s for s in lines if s['action'] != DELETED or s['kind'] in TAKES_ALONG]

    alike = {}
    for said in lines:
        alike.setdefault((said['owner'], said['action'], said['kind']), []).append(said)
    settled = []
    for (owner, action, kind), some in alike.items():
        if len(some) > MANY:
            names = [said['title'] for said in some if said['title']][:NAMED]
            facts = {'count': len(some), **({'names': names} if names else {})}
            if action == CHANGED:           # (what all of them were changed to)
                facts['all'] = {k: v for k, v in some[0]['facts'].items() if all(k in s['facts'] and s['facts'][k] == v for s in some)}
            currencies = {said['currency'] for said in some}
            settled.append({**some[0], 'title': '', 'target': '', 'facts': facts, 'was': {},
                            'currency': currencies.pop() if len(currencies) == 1 else ''})
        else:
            settled += some
    return settled


# (the others point at what they belong to: two payments of one loan are two lines)
OWN_TARGET = frozenset({'expense', 'income', 'transfer', 'purchase', 'import', 'account', 'holding', 'asset', 'category', 'schedule', 'loan',
                        'goal', 'share', 'family', 'budget', 'settings'})


def _write(heard):
    from .models import Activity
    try:
        user = getattr(heard.request, 'user', None)
        actor = heard.actor or (user.pk if user is not None and user.is_authenticated else None)
        notes = [n for n in heard.notes if n['owner'] and n['owner'] not in heard.gone and (n['anyone'] or n['owner'] == actor)]
        rows = []
        for said in _settle(notes):
            device = heard.device
            facts = said['facts']
            action = said['action']
            if action == CHANGED:
                action = SWITCHED.get(said['kind'], {}).get(facts.get('all', facts).get('is_active'), CHANGED)
            if action == SIGNED_IN:
                device = device_name(heard.request.META.get('HTTP_USER_AGENT'), browser=True)
                before = set(Activity.objects.filter(user_id=said['owner'], action=SIGNED_IN).values_list('device', flat=True).distinct())
                facts = {'new_device': True} if before and device not in before else {}
            rows.append(Activity(
                user_id=said['owner'], action=action, kind=said['kind'], title=said['title'], target=said['target'],
                facts={'set': facts, **({'was': said['was']} if said['was'] else {}), **({'currency': said['currency']} if said['currency'] else {})},
                device=device[:60], by=heard.by, date=timezone.localdate()))
        with transaction.atomic():
            Activity.objects.bulk_create(rows)
        purge()
    except Exception:
        logger.warning('activity: could not be written', exc_info=True)


def purge():
    """Once a day, by whoever comes first: what is older than a year goes."""
    if cache.add('activity:purged', True, 60 * 60 * 24):
        from .models import Activity
        Activity.objects.filter(created_at__lt=timezone.now() - timedelta(days=KEEP_DAYS)).delete()


def connect():
    """From ExpensesConfig.ready()."""
    from allauth.account import signals as account_signals
    from django.contrib.auth.signals import user_logged_in

    WATCHED.update(_watched())
    for model in WATCHED:
        name = model.__name__
        pre_save.connect(_before, sender=model, dispatch_uid=f'activity_before_{name}')
        post_save.connect(_after, sender=model, dispatch_uid=f'activity_after_{name}')
        post_delete.connect(_gone, sender=model, dispatch_uid=f'activity_gone_{name}')
    user_logged_in.connect(signed_in, dispatch_uid='activity_signed_in')
    for signal in (account_signals.password_changed, account_signals.password_set, account_signals.password_reset):
        signal.connect(password_changed, dispatch_uid=f'activity_password_{id(signal)}')

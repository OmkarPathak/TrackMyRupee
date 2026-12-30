"""Emergency access: "if something happens to me".

A sheet lists what exists and where to look, never account numbers or passwords. The owner chooses what goes on
it and who may ask. By default a request is told to the owner, who can deny; if they do not answer within the
delay the requester gets a read-only view of the sheet. Nothing here depends on a plan: it must still open when
a subscription has lapsed. Only people in the owner's household, and only those the owner allowed, can ever ask.
"""
import logging
import re
from dataclasses import replace
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from ..models import (
    Account,
    EmergencyAllowed,
    EmergencyRequest,
    EmergencySheet,
    EmergencySheetItem,
    FamilyShare,
    FinancialAuditLog,
    Notification,
)
from . import catalog, households, summary
from .households import FamilyError
from .phone import icon_for
from .presenters import display_name

logger = logging.getLogger(__name__)

NOTE_MAX = 1000
NOMINEE_MAX = 100
# A run this long looks like an account, card or Aadhaar number, which must never be written on the sheet
NUMBER_RUN = re.compile(r'\d[\d \-]{7,}\d')

NONE, ASK, PENDING, DENIED, GRANTED, EXPIRED = 'none', 'ask', 'pending', 'denied', 'granted', 'expired'
ACCESS_CHOICES = (30, 90, 365)         # how long access given by a request can last; none chosen means until withdrawn
EXPIRY_WARNING_DAYS = 7


def _audit(user, action, obj_id, diff):
    FinancialAuditLog.objects.create(user=user, model_name='EmergencySheet', object_id=obj_id, action=action, diff=diff)


def sheet_of(user):
    return EmergencySheet.objects.filter(owner=user).first()


def _same_household(a, b):
    household = households.household_for(a)
    other = households.household_for(b)
    return household is not None and other is not None and household.pk == other.pk


# ---- the owner's side -------------------------------------------------------------------------------------------

def check_notes(*notes):
    for note in notes:
        if len(note) > NOTE_MAX:
            raise FamilyError('notes', _("Keep each note under %(max)d characters.") % {'max': NOTE_MAX})
        if NUMBER_RUN.search(note):
            raise FamilyError('notes', _("That looks like an account or card number. Please leave numbers out: "
                                         "say where to look, not what the number is."))


@transaction.atomic
def save_sheet(owner, mode, included, allowed_ids, documents, contacts, access_days=None, use_nicknames=False):
    """Save ``owner``'s sheet. ``included`` maps account id -> nominee for what is on it; ``allowed_ids`` are the
    users who may ask."""
    household = households.household_for(owner)
    if household is None:
        raise FamilyError('not_member', _("You are not in a family."))
    if mode not in (EmergencySheet.REQUEST, EmergencySheet.ALWAYS):
        raise FamilyError('mode', _("Choose how they get access."))
    documents, contacts = (documents or '').strip(), (contacts or '').strip()
    check_notes(documents, contacts)
    if access_days in ('', None, 0, '0'):
        access_days = None
    else:
        try:
            access_days = int(access_days)
        except (TypeError, ValueError):
            access_days = -1
        if access_days not in ACCESS_CHOICES:
            raise FamilyError('access', _("Choose how long access lasts."))

    sheet, _created = EmergencySheet.objects.get_or_create(owner=owner)
    sheet.mode, sheet.documents_note, sheet.contacts_note = mode, documents, contacts
    sheet.access_days, sheet.use_nicknames = access_days, bool(use_nicknames)
    sheet.save()

    own_ids = set(Account.objects.filter(user=owner, is_active=True, pk__in=list(included)).values_list('pk', flat=True))
    sheet.items.exclude(account_id__in=own_ids).delete()
    for account_id in own_ids:
        EmergencySheetItem.objects.update_or_create(
            sheet=sheet, account_id=account_id, defaults={'nominee': ' '.join((included[account_id] or '').split())[:NOMINEE_MAX]})

    member_ids = set(household.members.exclude(user=owner).values_list('user_id', flat=True))
    wanted = set(allowed_ids) & member_ids
    removed = sheet.allowed.exclude(user_id__in=wanted)
    removed_users = list(removed.values_list('user_id', flat=True))
    removed.delete()
    for user_id in wanted:
        EmergencyAllowed.objects.get_or_create(sheet=sheet, user_id=user_id)
    now = timezone.now()
    sheet.requests.filter(requester_id__in=removed_users, status__in=[EmergencyRequest.PENDING, EmergencyRequest.APPROVED]) \
        .update(status=EmergencyRequest.DENIED, decided_at=now)
    _audit(owner, 'UPDATE', sheet.pk, {'mode': mode, 'items': len(own_ids), 'allowed': len(wanted)})
    return sheet


# ---- state of a request -----------------------------------------------------------------------------------------

def _latest_request(sheet, viewer):
    return sheet.requests.filter(requester=viewer).first()


def state_for(viewer, sheet, now=None):
    """What ``viewer`` can do with ``sheet``: (state, request). The only place access is decided."""
    now = now or timezone.now()
    if sheet is None or viewer.pk == sheet.owner_id:
        return NONE, None
    if not sheet.allowed.filter(user=viewer).exists() or not _same_household(viewer, sheet.owner):
        return NONE, None
    if sheet.mode == EmergencySheet.ALWAYS:
        return GRANTED, None
    request = _latest_request(sheet, viewer)
    if request is None or request.status == EmergencyRequest.CANCELLED:
        return ASK, request
    if request.status == EmergencyRequest.APPROVED:
        return (EXPIRED, request) if _expired(request, now) else (GRANTED, request)
    if request.status == EmergencyRequest.DENIED:
        retry = timedelta(days=settings.FAMILY_EMERGENCY_RETRY_DAYS)
        return (DENIED, request) if request.decided_at and request.decided_at + retry > now else (ASK, request)
    if request.release_at <= now:
        return (EXPIRED, request) if _expired(request, now) else (GRANTED, request)
    return PENDING, request


def _expired(request, now):
    return request.expires_at is not None and request.expires_at <= now


def _expiry_for(sheet, start):
    return start + timedelta(days=sheet.access_days) if sheet.access_days else None


def notify_due_releases(owner=None, now=None):
    """Tell owners, once, that a delay ran out with no answer. Reading a sheet never writes; this runs from the
    notification job and when an owner opens their own emergency page. Returns how many owners were told."""
    now = now or timezone.now()
    due = EmergencyRequest.objects.filter(status=EmergencyRequest.PENDING, release_noted=False, release_at__lte=now)
    if owner is not None:
        due = due.filter(sheet__owner=owner)
    told = 0
    for request in due.select_related('sheet__owner__profile', 'requester__profile'):
        # the conditional update is the claim: only one caller wins it, so the owner is told exactly once
        if not EmergencyRequest.objects.filter(pk=request.pk, release_noted=False).update(release_noted=True):
            continue
        owner_user = request.sheet.owner
        with translation.override(getattr(owner_user.profile, 'language', None) or settings.LANGUAGE_CODE):
            _notify(owner_user, _("%(name)s can now open your emergency sheet") % {'name': display_name(request.requester)},
                    _("You did not answer within the delay, so they now have a read-only copy. You can withdraw access at any time."))
        told += 1
    return told


def _notify(user, title, message):
    link = reverse('family-emergency')
    language = getattr(getattr(user, 'profile', None), 'language', None) or settings.LANGUAGE_CODE
    Notification.objects.create(user=user, title=title[:255], message=message, link=link, notification_type='SYSTEM')
    if user.email:
        try:
            send_mail(subject=title, message=f"{message}\n", from_email=settings.DEFAULT_FROM_EMAIL,
                      recipient_list=[user.email])
        except Exception:
            logger.exception('Emergency email failed for user %s (%s)', user.pk, language)


def time_left(request, now=None):
    """(days, hours) until the request is released."""
    seconds = max(0, int((request.release_at - (now or timezone.now())).total_seconds()))
    return seconds // 86400, (seconds % 86400) // 3600


# ---- the requester's side ---------------------------------------------------------------------------------------

@transaction.atomic
def ask(viewer, sheet):
    EmergencySheet.objects.select_for_update().get(pk=sheet.pk)     # one request at a time per sheet
    state, _request = state_for(viewer, sheet)
    if state not in (ASK, EXPIRED) or sheet.mode != EmergencySheet.REQUEST:
        raise FamilyError('not_allowed', _("You cannot ask for this sheet right now."))
    now = timezone.now()
    release_at = now + timedelta(days=settings.FAMILY_EMERGENCY_DELAY_DAYS)
    request = EmergencyRequest.objects.create(
        sheet=sheet, requester=viewer, release_at=release_at, expires_at=_expiry_for(sheet, release_at))
    _audit(viewer, 'CREATE', sheet.pk, {'request': request.pk})
    with translation.override(getattr(sheet.owner.profile, 'language', None) or settings.LANGUAGE_CODE):
        _notify(sheet.owner, _("%(name)s asked for your emergency sheet") % {'name': display_name(viewer)},
                _("If you do nothing, they get a read-only copy in %(days)d days. You can deny or approve now.")
                % {'days': settings.FAMILY_EMERGENCY_DELAY_DAYS})
    return request


def cancel(viewer, request):
    if request.requester_id != viewer.pk or request.status != EmergencyRequest.PENDING:
        raise FamilyError('not_allowed', _("That request cannot be cancelled."))
    request.status, request.decided_at = EmergencyRequest.CANCELLED, timezone.now()
    request.save(update_fields=['status', 'decided_at'])
    _audit(viewer, 'UPDATE', request.sheet_id, {'request': request.pk, 'status': 'CANCELLED'})


def decide(owner, request, approve):
    """The owner approves now or denies (or withdraws access that was given)."""
    if request.sheet.owner_id != owner.pk:
        raise FamilyError('not_owner', _("Only the owner of the sheet can answer."))
    if request.status not in (EmergencyRequest.PENDING, EmergencyRequest.APPROVED):
        raise FamilyError('closed', _("That request is already closed."))
    if approve and request.status == EmergencyRequest.APPROVED:
        return request
    request.status = EmergencyRequest.APPROVED if approve else EmergencyRequest.DENIED
    request.decided_at = timezone.now()
    if approve:
        request.expires_at = _expiry_for(request.sheet, request.decided_at)
        request.expiry_noted = False
    request.save(update_fields=['status', 'decided_at', 'expires_at', 'expiry_noted'])
    _audit(owner, 'UPDATE', request.sheet_id, {'request': request.pk, 'status': request.status})
    with translation.override(getattr(request.requester.profile, 'language', None) or settings.LANGUAGE_CODE):
        if approve:
            _notify(request.requester, _("%(name)s approved your request") % {'name': display_name(owner)},
                    _("You can now open their emergency sheet. It is read-only."))
        else:
            _notify(request.requester, _("%(name)s has not shared their emergency sheet") % {'name': display_name(owner)},
                    _("Their sheet stays closed for now."))
    return request


def open_requests(sheet, now=None):
    """Pending requests still inside the delay, for the owner to answer."""
    now = now or timezone.now()
    return list(sheet.requests.filter(status=EmergencyRequest.PENDING, release_at__gt=now).select_related('requester'))


def people_with_access(sheet, now=None):
    """Requests that currently give someone the sheet (approved, or the delay ran out), in request mode."""
    now = now or timezone.now()
    out = []
    for request in sheet.requests.filter(status__in=[EmergencyRequest.APPROVED, EmergencyRequest.PENDING]) \
            .select_related('requester'):
        if request.status == EmergencyRequest.APPROVED or request.release_at <= now:
            if not _expired(request, now) and sheet.allowed.filter(user=request.requester).exists():
                out.append(request)
    return out


def extend(owner, request):
    """Give a person who has access another full period from today (only when access has a limit)."""
    sheet = request.sheet
    if sheet.owner_id != owner.pk:
        raise FamilyError('not_owner', _("Only the owner of the sheet can answer."))
    now = timezone.now()
    granted = request.status == EmergencyRequest.APPROVED or (
        request.status == EmergencyRequest.PENDING and request.release_at <= now)
    if not granted or not sheet.access_days or _expired(request, now):
        raise FamilyError('closed', _("That access has no end date to extend."))
    request.expires_at, request.expiry_noted = _expiry_for(sheet, now), False
    request.save(update_fields=['expires_at', 'expiry_noted'])
    _audit(owner, 'UPDATE', sheet.pk, {'request': request.pk, 'extended': True})


def notify_expiring_access(owner=None, now=None):
    """Tell owners, once, that someone's access to their sheet is about to end, so they can extend it."""
    now = now or timezone.now()
    soon = EmergencyRequest.objects.filter(
        status__in=[EmergencyRequest.APPROVED, EmergencyRequest.PENDING], expiry_noted=False,
        expires_at__gt=now, expires_at__lte=now + timedelta(days=EXPIRY_WARNING_DAYS))
    if owner is not None:
        soon = soon.filter(sheet__owner=owner)
    told = 0
    for request in soon.select_related('sheet__owner__profile', 'requester__profile'):
        if request.status == EmergencyRequest.PENDING and request.release_at > now:
            continue                                    # nothing has been given yet
        if not EmergencyRequest.objects.filter(pk=request.pk, expiry_noted=False).update(expiry_noted=True):
            continue
        owner_user = request.sheet.owner
        with translation.override(getattr(owner_user.profile, 'language', None) or settings.LANGUAGE_CODE):
            _notify(owner_user,
                    _("%(name)s's access to your emergency sheet ends soon") % {'name': display_name(request.requester)},
                    _("Their access ends on %(date)s. Open your emergency page to extend it or let it end.")
                    % {'date': date_format(request.expires_at, 'j M')})
        told += 1
    return told


# ---- the checklist ----------------------------------------------------------------------------------------------

# Kinds of account someone can be named the nominee of (a card or a loan has no nominee, it is a liability)
NOMINEE_KINDS = (catalog.BANK, catalog.INSURANCE, catalog.PROPERTY, catalog.INVESTMENT)


def checklist(owner, sheet):
    """What is still missing from ``owner``'s emergency sheet, as a list the page shows and a count of what is done.

    Only the saved sheet is checked, so it never nags about a change the owner has not saved yet. A check that does
    not apply (no insurance policies, say) is left out rather than shown as done. Returns
    ``{'items': [{'key', 'done', 'title', 'detail', 'names'}], 'done': int, 'total': int}``."""
    accounts = [a for a in owner.accounts.filter(is_active=True).order_by('name', 'id')
                if catalog.kind_of(a.account_type) in NOMINEE_KINDS]
    nominees = dict(sheet.items.values_list('account_id', 'nominee')) if sheet else {}
    policies = [a for a in accounts if catalog.kind_of(a.account_type) == catalog.INSURANCE]
    others = [a for a in accounts if catalog.kind_of(a.account_type) != catalog.INSURANCE]
    items = []

    def add(key, done, done_title, todo_title, detail='', names=()):
        items.append({'key': key, 'done': done, 'title': done_title if done else todo_title,
                      'detail': '' if done else detail, 'names': [] if done else list(names)})

    if policies:
        missing = [a.name for a in policies if a.pk not in nominees]
        add('policies', not missing, _("Every insurance policy is on the sheet"),
            _("Some insurance policies are not on the sheet"),
            _("Your family may not know these exist. Add them below."), missing)
    if others:
        missing = [a.name for a in others if a.pk not in nominees]
        add('accounts', not missing, _("Every account you track is on the sheet"),
            _("Some accounts are not on the sheet"),
            _("Add them below, or leave them off on purpose."), missing)
    if nominees:
        no_nominee = [a.name for a in accounts if a.pk in nominees and not nominees[a.pk]]
        add('nominees', not no_nominee, _("Every account on the sheet has a nominee"),
            _("Some accounts on the sheet have no nominee"),
            _("Write down who the nominee is, so your family knows who to turn to."), no_nominee)
    elif accounts:
        add('nominees', False, '', _("No accounts are on the sheet yet"),
            _("Switch on the accounts you want your family to find, and write who the nominee is for each."))
    add('documents', bool(sheet and sheet.documents_note.strip()), _("You have said where your documents are"),
        _("Say where your documents are"), _("A short note is enough, for example the cupboard or locker they are in."))
    add('contacts', bool(sheet and sheet.contacts_note.strip()), _("You have listed people to call"),
        _("List the people to call"), _("For example your advisor, accountant or the branch that holds a locker."))
    add('allowed', bool(sheet and sheet.allowed.exists()), _("Someone can ask for the sheet"),
        _("Choose who can ask for the sheet"), _("Until you do, nobody in your family can open it."))
    done = sum(1 for i in items if i['done'])
    return {'items': items, 'done': done, 'total': len(items)}


# ---- what the sheet says ----------------------------------------------------------------------------------------

def sheet_content(sheet):
    """The sheet as a reader sees it: only the accounts the owner put on it, grouped, with nominees and notes."""
    nominees = dict(sheet.items.values_list('account_id', 'nominee'))
    owned = summary.own_items(sheet.owner)
    nicknames = dict(FamilyShare.objects.filter(owner=sheet.owner).exclude(alias='').values_list('account_id', 'alias')) \
        if sheet.use_nicknames else {}
    by_section = {}
    for account_id, nominee in nominees.items():
        item = owned.get(account_id)
        if item is None:
            continue
        if account_id in nicknames:
            item = replace(item, name=nicknames[account_id])
        by_section.setdefault(item.section, []).append({'item': item, 'nominee': nominee, 'icon': icon_for(item)})
    groups = [(key, label, sorted(by_section[key], key=lambda r: r['item'].name))
              for key, label, _kinds in catalog.SECTIONS if by_section.get(key)]
    return {'owner_name': display_name(sheet.owner), 'groups': groups, 'documents': sheet.documents_note,
            'contacts': sheet.contacts_note, 'updated_at': sheet.updated_at, 'count': len(nominees)}

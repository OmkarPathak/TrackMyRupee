"""Households and invitations: creating a family, inviting, joining, leaving, removing."""
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext as _

from expenses.models import (
    ConsentEvent,
    EmergencyAllowed,
    EmergencyRequest,
    FamilyShare,
    FinancialAuditLog,
    GentleNoteDismissal,
    Household,
    HouseholdInvitation,
    HouseholdMember,
)
from .. import activity
from . import notices
from .presenters import display_name

CONSENT_PURPOSE = 'family_sharing'
CONSENT_VERSION = '1.0'


class FamilyError(Exception):
    """Something a person did cannot be done; the message is ready to show them."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def hash_token(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def household_for(user):
    """The household ``user`` belongs to, or None."""
    if user is None or not user.is_authenticated:
        return None
    membership = HouseholdMember.objects.select_related('household').filter(user=user).first()
    return membership.household if membership else None


def bump(household):
    """Invalidate every cached family value for this household."""
    Household.objects.filter(pk=household.pk).update(cache_version=F('cache_version') + 1)
    household.cache_version = (household.cache_version or 0) + 1


def _audit(user, action, obj_name, obj_id, diff):
    FinancialAuditLog.objects.create(user=user, model_name=obj_name, object_id=obj_id, action=action, diff=diff)


def _end_emergency_links(user):
    """Nobody keeps (or gives) emergency access across a family they are no longer in."""
    EmergencyAllowed.objects.filter(Q(user=user) | Q(sheet__owner=user)).delete()
    EmergencyRequest.objects.filter(Q(requester=user) | Q(sheet__owner=user)).delete()


def seats_used(household):
    open_invites = household.invitations.filter(
        accepted_at__isnull=True, cancelled_at__isnull=True, expires_at__gt=timezone.now()).count()
    return household.members.count(), open_invites


def create_household(user, name=''):
    if household_for(user) is not None:
        raise FamilyError('already_member', _("You are already in a family."))
    if not user.profile.plan_has('family_members'):
        raise FamilyError('needs_pro', _("Family sharing needs a Pro plan."))
    with transaction.atomic():
        household = Household.objects.create(owner=user, name=(name or '').strip()[:100] or _('Our family'))
        member = HouseholdMember.objects.create(household=household, user=user)
        _audit(user, 'CREATE', 'Household', household.id, {'member': member.id})
    return household


def _lock_household(household_id):
    """Row lock on the household so seat counts and ownership changes are serialised (call inside atomic)."""
    return Household.objects.select_for_update().get(pk=household_id)


def invite(household, invited_by, email=''):
    """A new open invitation. Returns (invitation, raw token); the raw token exists only now."""
    token = secrets.token_urlsafe(32)
    with transaction.atomic():
        locked = _lock_household(household.pk)
        members, open_invites = seats_used(locked)
        if members + open_invites >= settings.FAMILY_MAX_MEMBERS:
            raise FamilyError('full', _("Your family is full. Remove a member or cancel an invitation first."))
        invitation = HouseholdInvitation.objects.create(
            household=household,
            email=(email or '').strip().lower(),
            token_hash=hash_token(token),
            invited_by=invited_by,
            expires_at=timezone.now() + timedelta(days=settings.FAMILY_INVITE_DAYS),
        )
        _audit(invited_by, 'CREATE', 'HouseholdInvitation', invitation.id, {'email': bool(invitation.email)})
    return invitation, token


def renew_invitation(invitation, by_user):
    """Cancel an open invitation and issue a fresh link for the same address."""
    if invitation.accepted_at is not None:
        raise FamilyError('used', _("That invitation has already been used."))
    with transaction.atomic():
        invitation.cancelled_at = timezone.now()
        invitation.save(update_fields=['cancelled_at'])
        return invite(invitation.household, by_user, invitation.email)


def cancel_invitation(invitation, by_user):
    if invitation.accepted_at is None and invitation.cancelled_at is None:
        invitation.cancelled_at = timezone.now()
        invitation.save(update_fields=['cancelled_at'])
        _audit(by_user, 'DELETE', 'HouseholdInvitation', invitation.id, {})


def find_invitation(token):
    if not token:
        return None
    return (HouseholdInvitation.objects.select_related('household', 'invited_by')
            .filter(token_hash=hash_token(token)).first())


def invitation_problem(invitation):
    """Why an invitation cannot be used, as a short code, or None when it can."""
    if invitation is None:
        return 'unknown'
    if invitation.accepted_at is not None:
        return 'used'
    if invitation.cancelled_at is not None:
        return 'cancelled'
    if invitation.expires_at <= timezone.now():
        return 'expired'
    return None


def accept_invitation(invitation, user, request=None):
    """Put ``user`` in the invitation's household and record their consent."""
    problem = invitation_problem(invitation)
    if problem:
        raise FamilyError(problem, _("This invitation can no longer be used."))
    if household_for(user) is not None:
        raise FamilyError('already_member', _("You are already in a family. Leave it first to join another."))
    if not user.profile.plan_has('family_members'):
        raise FamilyError('needs_pro', _("To join a family you need a Pro plan, and so does everyone in it."))
    try:
        with transaction.atomic():
            # Re-check under locks: the invitation may have been used, or the family filled, since it was read.
            household = _lock_household(invitation.household_id)
            fresh = HouseholdInvitation.objects.select_for_update().get(pk=invitation.pk)
            problem = invitation_problem(fresh)
            if problem:
                raise FamilyError(problem, _("This invitation can no longer be used."))
            if household.members.count() >= settings.FAMILY_MAX_MEMBERS:
                raise FamilyError('full', _("This family is full."))
            invitation = fresh
            member = HouseholdMember.objects.create(household=household, user=user)
            invitation.accepted_at = timezone.now()
            invitation.accepted_by = user
            invitation.save(update_fields=['accepted_at', 'accepted_by'])
            ConsentEvent.objects.create(
                user=user, action='GRANTED', purpose=CONSENT_PURPOSE, consent_version=CONSENT_VERSION,
                ip_address=_client_ip(request), user_agent=(request.META.get('HTTP_USER_AGENT', '')[:500] if request else None))
            _audit(user, 'CREATE', 'HouseholdMember', member.id, {'household': household.id})
            bump(household)
    except IntegrityError as exc:
        raise FamilyError('already_member', _("You are already in a family.")) from exc
    return household


def _client_ip(request):
    if request is None:
        return None
    from finance_tracker.client_ip import client_ip
    return client_ip(request)


def leave(user):
    """``user`` leaves their family. If the owner leaves, the longest-standing member takes over, or the
    family ends when nobody is left. Everything shared stops being visible straight away."""
    membership = HouseholdMember.objects.select_related('household').filter(user=user).first()
    if membership is None:
        raise FamilyError('not_member', _("You are not in a family."))
    membership_id = membership.id
    with transaction.atomic():
        household = _lock_household(membership.household_id)
        membership = HouseholdMember.objects.filter(pk=membership_id).first()
        if membership is None:
            raise FamilyError('not_member', _("You are not in a family."))
        FamilyShare.objects.filter(owner=user, household=household).delete()
        GentleNoteDismissal.objects.filter(user=user, household=household).delete()
        _end_share_notices(household.pk, user)
        _end_emergency_links(user)
        membership.delete()
        ConsentEvent.objects.create(user=user, action='WITHDRAWN', purpose=CONSENT_PURPOSE,
                                    consent_version=CONSENT_VERSION)
        remaining = household.members.order_by('joined_at', 'id').first()
        if remaining is None:
            household.delete()
            return None
        handed_to = None
        if household.owner_id == user.id:
            household.owner = remaining.user
            household.save(update_fields=['owner'])
            handed_to = remaining.user
        bump(household)
        _audit(user, 'DELETE', 'HouseholdMember', membership_id, {'household': household.id})
    if handed_to is not None:
        notices.ownership_handed_on(handed_to, user, household.name)
    return household


def _end_share_notices(household_id, user=None):
    """Remove the "shared something new" notices that would outlive the sharing: all of the household's, or only
    those ``user`` received and those about ``user``'s shares."""
    from . import shares
    if user is None:
        shares.delete_share_notices(household_id)
    else:
        shares.delete_share_notices(household_id, recipient=user)
        shares.delete_share_notices(household_id, sharer=user)


def _same_name(typed, actual):
    """Names match when they are the same words, ignoring case and extra spaces."""
    return ' '.join((typed or '').split()).casefold() == ' '.join((actual or '').split()).casefold()


def delete_household(owner, confirm_name):
    """The owner ends the family for everyone. ``confirm_name`` must be the family's name, typed by the owner, so a
    stray tap cannot do it. Every member is taken out, everything shared stops being visible straight away, each
    member's consent is recorded as withdrawn and the other members are told. Only the owner may do this."""
    membership = HouseholdMember.objects.select_related('household').filter(user=owner).first()
    if membership is None:
        raise FamilyError('not_member', _("You are not in a family."))
    if membership.household.owner_id != owner.id:
        raise FamilyError('not_owner', _("Only the person who started the family can delete it."))
    with transaction.atomic():
        household = _lock_household(membership.household_id)
        if household.owner_id != owner.id:      # ownership may have moved while we waited for the lock
            raise FamilyError('not_owner', _("Only the person who started the family can delete it."))
        if not _same_name(confirm_name, household.name):
            raise FamilyError('name_mismatch', _("Type the family name exactly as shown to delete it."))
        member_users = [m.user for m in household.members.select_related('user__profile')]
        for member_user in member_users:
            _end_emergency_links(member_user)
            ConsentEvent.objects.create(user=member_user, action='WITHDRAWN', purpose=CONSENT_PURPOSE,
                                        consent_version=CONSENT_VERSION)
        household_id, household_name = household.id, household.name
        _end_share_notices(household_id)
        # Members, shares, invitations and dismissed notes all go with the household (cascade)
        household.delete()
        _audit(owner, 'DELETE', 'Household', household_id, {'members': [u.id for u in member_users]})
        activity.note(owner.pk, activity.DELETED, 'family', household_name, household_id)
    notices.family_deleted(member_users, owner, household_name)


def transfer_ownership(owner, membership):
    """The owner makes another member the owner. The former owner stays in the family as an ordinary member."""
    household = membership.household
    if household.owner_id != owner.id:
        raise FamilyError('not_owner', _("Only the person who started the family can hand it over."))
    if membership.user_id == owner.id:
        raise FamilyError('is_owner', _("You are already the owner."))
    with transaction.atomic():
        locked = _lock_household(household.pk)
        if locked.owner_id != owner.id:
            raise FamilyError('not_owner', _("Only the person who started the family can hand it over."))
        new_owner = HouseholdMember.objects.select_related('user__profile').filter(
            pk=membership.pk, household=locked).first()
        if new_owner is None:
            raise FamilyError('not_member', _("That person is no longer in the family."))
        locked.owner = new_owner.user
        locked.save(update_fields=['owner'])
        bump(locked)
        _audit(owner, 'UPDATE', 'Household', locked.id, {'owner': {'from': owner.id, 'to': new_owner.user_id}})
    notices.ownership_given(new_owner.user, owner, locked.name)
    return locked


def remove_member(owner, membership):
    household = membership.household
    if household.owner_id != owner.id:
        raise FamilyError('not_owner', _("Only the person who started the family can remove someone."))
    if membership.user_id == owner.id:
        raise FamilyError('is_owner', _("You cannot remove yourself. Leave the family instead."))
    with transaction.atomic():
        locked = _lock_household(household.pk)
        if locked.owner_id != owner.id:         # ownership may have moved while we waited for the lock
            raise FamilyError('not_owner', _("Only the person who started the family can remove someone."))
        membership = HouseholdMember.objects.select_related('user__profile').filter(
            pk=membership.pk, household=locked).first()
        if membership is None:
            raise FamilyError('not_member', _("That person is no longer in the family."))
        if membership.user_id == owner.id:
            raise FamilyError('is_owner', _("You cannot remove yourself. Leave the family instead."))
        household = locked
        removed_user = membership.user
        membership_id = membership.id
        _end_share_notices(household.pk, removed_user)
        FamilyShare.objects.filter(owner=removed_user, household=household).delete()
        GentleNoteDismissal.objects.filter(user=removed_user, household=household).delete()
        _end_emergency_links(removed_user)
        membership.delete()
        ConsentEvent.objects.create(user=removed_user, action='WITHDRAWN', purpose=CONSENT_PURPOSE,
                                    consent_version=CONSENT_VERSION)
        bump(household)
        _audit(owner, 'DELETE', 'HouseholdMember', membership_id, {'removed_user': removed_user.id})
        # (the membership was not the owner's own, so that it went is not heard as something they did)
        activity.note(owner.pk, activity.CHANGED, 'family', household.name, household.pk, {'member': None},
                      {'member': display_name(removed_user)})
    notices.member_removed(removed_user, owner, household.name)

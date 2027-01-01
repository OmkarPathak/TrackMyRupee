"""The Add income and Move Money sheets (static/js/money_sheet.js): their contents, reading a line, saving and Undo.

Nothing here logs or emits amounts, descriptions or account names.
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .. import principal_question
from .. import money_sheet as sheet
from ..composer import UNDO_WINDOW, account_info, visible_accounts
from ..dashboard_warm import schedule_dashboard_warm
from ..holdings_service import money
from ..money_parser import parse_income, parse_move
from ..posthog_utils import ph_capture
from .accounts import principal_question_url, tell_notes
from .composer import MAX_PARSE_CHARS, _json_body
from .income import _create_recurring_from_income
from .utils import get_object_by_uuid_or_pk, own_entry


def _for_kind(view):
    @wraps(view)
    def inner(request, kind, *args, **kwargs):
        if kind not in sheet.MODELS:
            raise Http404
        if kind == sheet.MOVE and request.user.username == 'demo':          # (as on the full form)
            return JsonResponse({'success': False, 'error': _("Inter-account transfers are disabled in the demo to keep things simple. Please use Goal Contributions instead!")}, status=403)
        return view(request, kind, *args, **kwargs)
    return inner


@login_required
@require_GET
@never_cache
def money_sheet(request):
    """Both sheets' markup, fetched the first time one is opened so that no page carries it."""
    return render(request, 'components/money_sheet.html')


@login_required
@require_GET
@never_cache
@_for_kind
def money_sheet_data(request, kind):
    data = sheet.payload(request.user, kind)
    if request.GET.get('again'):
        past = own_entry(sheet.MODELS[kind], request)
        data['again'] = past and sheet.again(past, kind)
    return JsonResponse({'success': True, 'data': data})


@login_required
@require_POST
@_for_kind
def money_sheet_parse(request, kind):
    """Reads one line. Saves nothing."""
    text = str((_json_body(request) or {}).get('text') or '')[:MAX_PARSE_CHARS]
    accounts = account_info(visible_accounts(request.user))
    if kind == sheet.MOVE:
        result = parse_move(text, accounts)
    else:
        history = {}
        for description, source, *_rest in sheet.income_history(request.user):
            history.setdefault(description.lower(), source)
        history.pop('', None)
        result = parse_income(text, accounts, history)
    if not result:
        return JsonResponse({'success': False, 'error': _('No input text provided.')}, status=400)
    return JsonResponse({'success': True, 'data': result})


def _saved(kind, entry, created, undo):
    amount = money(entry.amount, entry.currency if kind == sheet.INCOME else entry.from_account.currency)
    if kind == sheet.INCOME:
        said = _('Added %(what)s') % {'what': ' · '.join(filter(None, [amount, str(entry.get_source_type_display()), entry.account.name if entry.account else '']))}
    else:
        said = _('Moved %(amount)s from %(from)s to %(to)s') % {'amount': amount, 'from': entry.from_account.name, 'to': entry.to_account.name}
    asking = principal_question.after_transfer(entry) if kind == sheet.MOVE else None
    return JsonResponse({
        'success': True, 'duplicate': not created, 'message': said,
        'undo_url': reverse('money-sheet-undo', args=[kind, entry.uuid]) if undo else None,
        'ask_url': principal_question_url(asking) if asking else None,      # (is this the principal typed on that account?)
        'edit_url': reverse('income-edit' if kind == sheet.INCOME else 'transfer-edit', args=[entry.uuid]),
    })


@login_required
@require_POST
@_for_kind
def money_sheet_save(request, kind):
    """Creates one entry with the full form's rules. Sending the same ``key`` again returns the first one."""
    body = _json_body(request)
    if body is None:
        return JsonResponse({'success': False, 'error': _('Please check the highlighted fields.')}, status=400)
    user, repeats = request.user, bool(body.get('repeats'))
    before = sheet.already_saved(user, kind, body)
    if before:
        return _saved(kind, before, False, not repeats)
    form = sheet.bound_form(user, kind, body)
    if not form.is_valid():
        errors = sheet.field_errors(kind, form)
        loan = (form.loan_refused_from or form.loan_refused_to) if kind == sheet.MOVE else None
        return JsonResponse({'success': False, 'error': errors.get('') or next(iter(errors.values())), 'field_errors': errors,
                             'help': {'url': reverse('loan-detail', args=[loan.uuid]), 'text': _('Open the loan')} if loan else None}, status=400)
    try:
        with transaction.atomic():
            entry = form.save()
    except IntegrityError:
        before = sheet.already_saved(user, kind, body)
        if before:
            return _saved(kind, before, False, not repeats)
        return JsonResponse({'success': False, 'error': _('This entry already exists.')}, status=409)
    except (RuntimeError, ValidationError):
        return JsonResponse({'success': False, 'error': _('Unable to save because currency conversion failed or data is invalid.')}, status=400)

    if kind == sheet.INCOME:
        _create_recurring_from_income(request, form)
        ph_capture(user, 'income_created', {'currency': entry.currency, 'source_type': entry.source_type or '', 'has_account': bool(entry.account_id), 'sheet': True})
    else:
        ph_capture(user, 'transfer_created', {'currency': entry.from_account.currency, 'is_cross_currency': entry.from_account.currency != entry.to_account.currency, 'sheet': True})
        tell_notes(request, entry)
    schedule_dashboard_warm(user.pk)
    # An income that also set up a schedule is not taken back in one tap: Undo would leave the schedule running
    return _saved(kind, entry, True, not repeats)


@login_required
@require_POST
@_for_kind
def money_sheet_undo(request, kind, pk):
    """Takes back what was just added; the balances follow, as when it is deleted from its list."""
    entry = get_object_by_uuid_or_pk(sheet.MODELS[kind], pk, user=request.user)
    if timezone.now() - entry.created_at > UNDO_WINDOW:
        return JsonResponse({'success': False, 'error': _('This is too old to undo. Delete it from its list instead.')}, status=409)
    entry.delete()
    schedule_dashboard_warm(request.user.pk)
    return JsonResponse({'success': True, 'message': _('Income removed.') if kind == sheet.INCOME else _('Transfer removed.')})

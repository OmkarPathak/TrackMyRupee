"""Import preview, history, undo and the download of skipped rows. The upload itself is `misc.upload_view`."""
import csv
import json
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from ..forms import form_category_names
from ..importing import ImportFileError, ImportOptions, TooManyRows, analyse, file_digest
from ..importing.categories import plan_room, split_by_plan
from ..importing.layout import ROLES, column_label
from ..importing.service import CREDIT_ROW, DONE, DUPLICATE, ERROR, EXCLUDED, INCOME, LIMIT, NEW, POSSIBLE, TRANSFER
from ..importing.locks import is_locked
from ..importing.undo import UndoBusy, remaining_expenses, undo_batch
from ..models import Account, Category, ImportBatch, Income

__all__ = ['upload_preview_view', 'import_history_view', 'import_undo_view', 'import_report_view']

MAX_PREVIEW_ROWS = 1000
_ROW_ID = re.compile(r'^\d{1,3}-\d{1,7}$')
_MAPPED_ROLES = ('date', 'description', 'amount', 'debit', 'credit', 'balance', 'category', 'reference')


def _picked(post):
    """The sources and categories picked in the preview, sent as one field (static/js/import_preview.js): a field for each
    row would pass Django's limit of 1,000 fields in a long statement."""
    try:
        picked = json.loads(post.get('picked') or '{}')
    except ValueError:
        return {}
    return {k: v for k, v in picked.items() if isinstance(v, str)} if isinstance(picked, dict) else {}


def options_from_post(post):
    """What the person chose in the preview: ImportOptions, the rows they unticked, the rows they ticked (that is
    what imports a possible duplicate) and whether they saw a preview at all."""
    columns = {}
    for role in _MAPPED_ROLES:
        value = (post.get(f'map_{role}') or '').strip()
        if value.lstrip('-').isdigit() and -1 <= int(value) < 200:
            columns[role] = int(value)
    sign = post.get('sign_mode') if post.get('sign_mode') in ('positive', 'negative') else 'auto'
    order = post.get('date_order') if post.get('date_order') in ('day', 'month') else 'auto'
    income_types, categories = {}, {}
    valid_types = {value for value, _label in Income.SOURCE_TYPE_CHOICES}
    for name, value in {**post.dict(), **_picked(post)}.items():
        if name.startswith('itype_') and _ROW_ID.match(name[len('itype_'):]) and value in valid_types:
            income_types[name[len('itype_'):]] = value
        elif name.startswith('cat_') and _ROW_ID.match(name[len('cat_'):]) and value:
            categories[name[len('cat_'):]] = value          # (checked against the person's own list in analyse)
    shown = {s for s in (post.get('shown') or '').split(',') if _ROW_ID.match(s)}
    included = {s for ids in post.getlist('include') for s in ids.split(',') if _ROW_ID.match(s)}
    excluded = shown - included if shown else set()
    options = ImportOptions(columns=columns, sign_mode=sign, date_order=order,
                            import_income=post.get('import_income') == '1', income_types=income_types,
                            categories=categories)
    return options, excluded, included, bool(shown)


def _column_roles(layout, options):
    """For the preview's column pickers: each role, which column it was detected in, and every column to pick."""
    labels = [(i, column_label(layout, i)) for i in range(max(layout.width, max(layout.columns.values(), default=-1) + 1))]
    names = {
        'date': _('Date'), 'description': _('Description'), 'amount': _('Amount'),
        'debit': _('Debit (money out)'), 'credit': _('Credit (money in)'), 'balance': _('Balance'),
        'category': _('Category'), 'reference': _('Reference'),
    }
    roles = []
    for role in _MAPPED_ROLES:
        detected = layout.columns.get(role)
        roles.append({'role': role, 'name': names[role], 'detected': detected, 'chosen': options.columns.get(role),
                      'detected_label': column_label(layout, detected) if detected is not None else _('none')})
    return roles, labels


def _needs_a_look(decision):
    return decision.status in (POSSIBLE, TRANSFER, ERROR)


def _rows_to_list(decisions):
    """The rows a long file's preview lists: first of all the ones that need a decision, wherever they are in the file,
    then as many of the others as fit. They stay in the order of the file."""
    if len(decisions) <= MAX_PREVIEW_ROWS:
        return decisions
    order = sorted(range(len(decisions)), key=lambda i: (not _needs_a_look(decisions[i]), i))[:MAX_PREVIEW_ROWS]
    return [decisions[i] for i in sorted(order)]


def _phone_groups(decisions, shown):
    """The preview as a phone lists it: what needs a decision first, then the rows to import day by day (newest first),
    then what is left out. The counts are of the whole file, `shown` is the part that is listed."""
    def group(decision):
        if _needs_a_look(decision):
            return 'review'
        return 'new' if decision.status in (NEW, INCOME) else 'skipped'

    listed = {'review': [], 'new': [], 'skipped': []}
    for decision in shown:
        listed[group(decision)].append(decision)
    days = {}
    for decision in listed['new']:
        days.setdefault(decision.row.date, []).append(decision)
    counts = {'all': len(decisions), 'review': 0, 'new': 0, 'skipped': 0}
    for decision in decisions:
        counts[group(decision)] += 1
    return {'phone_review': listed['review'], 'phone_skipped': listed['skipped'], 'phone_counts': counts,
            'phone_days': sorted(days.items(), key=lambda item: item[0], reverse=True)}


@login_required
@require_POST
def upload_preview_view(request):
    """Read the uploaded file and show what an import would do, without saving anything."""
    from finance_tracker.plans import get_limit as _plan_limit
    from . import predict_category_ai
    from .misc import MAX_IMPORT_ROWS, _IMPORT_NOTES, read_upload

    def panel(**context):
        return render(request, 'expenses/partials/_import_preview.html', context)

    upload = read_upload(request)
    if upload.error:
        return panel(error=upload.error)

    options, excluded, included, _reviewed = options_from_post(request.POST)
    if is_locked(request.user):
        return panel(error=_("An import is already running. Wait for it to finish, then upload again."))
    resume = ImportBatch.objects.filter(user=request.user, account=upload.account, status=ImportBatch.IMPORTING,
                                        file_hash=file_digest(upload.file)).first()
    try:
        analysis = analyse(
            user=request.user, uploaded_file=upload.file, file_name=upload.file_name, account=upload.account,
            currency=upload.currency, predict_category=predict_category_ai,
            plan_cap=_plan_limit(request.user.profile.active_tier, 'expenses_per_month'),
            max_rows=MAX_IMPORT_ROWS, options=options, excluded=excluded, included=included, reviewed=True,
            resume=resume)
    except ImportFileError as error:
        return panel(error=str(error))
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Import preview failed for user %s", request.user.id)
        return panel(error=_("We could not read this file. Check that it is a valid Excel or CSV file with Date, "
                             "Amount and Description columns, then try again."))
    if analysis is None:
        return panel(error=_("Could not detect required columns (Date, Amount, Description). Please check your file."))

    layout = analysis.sheets[0].layout
    roles, column_choices = _column_roles(layout, options)
    decisions = analysis.decisions
    shown = _rows_to_list(decisions)
    # Categories the file names that the person does not have yet: they are created, and the plan decides which of them
    # can be picked, so say which ones will be locked before anything is imported.
    new_names = [name for name, _rows in analysis.new_categories]
    categories_usable, categories_locked = split_by_plan(
        request.user, Category.objects.filter(user=request.user).count(), new_names)
    return panel(
        new_categories=analysis.new_categories, categories_usable=categories_usable, categories_locked=categories_locked,
        category_cap=plan_room(request.user, 0)[0],
        analysis=analysis, upload=upload, rows=shown, truncated=len(decisions) - len(shown),
        ticked=analysis.count(NEW) + analysis.count(TRANSFER) + analysis.count(INCOME),
        ticked_total=analysis.new_total, category_names=form_category_names(request.user),
        today=timezone.localdate(), **_phone_groups(decisions, shown),
        income_choices=Income.SOURCE_TYPE_CHOICES,
        has_money_in=any(d.row.direction == 'credit' for d in decisions),
        resuming=analysis.resume, done_count=analysis.count(DONE),
        # Only rows that had a tick box are decided by it: a row that gains one on a re-check (money in, once the
        # income switch is on) must not look unticked just because the earlier preview had nothing to tick.
        shown_ids=','.join(d.row_id for d in shown if d.can_tick),
        counts={'new': analysis.count(NEW), 'duplicate': analysis.count(DUPLICATE), 'credit': analysis.count(CREDIT_ROW),
                'error': analysis.count(ERROR), 'limit': analysis.count(LIMIT), 'excluded': analysis.count(EXCLUDED),
                'possible': analysis.count(POSSIBLE), 'transfer': analysis.count(TRANSFER),
                'income': analysis.count(INCOME)},
        notes=[str(_IMPORT_NOTES[n]) for n in analysis.notes],
        roles=roles, column_choices=column_choices, options=options,
        single_amount_column='amount' in layout.columns and 'debit' not in layout.columns and 'credit' not in layout.columns,
        sample=analysis.sheets[0].sample, header=layout.header,
    )


@login_required
def import_history_view(request):
    batches = ImportBatch.objects.filter(user=request.user).select_related('account')[:100]
    rows = []
    for batch in batches:
        live = remaining_expenses(batch) if batch.status != ImportBatch.UNDONE else 0
        rows.append({'batch': batch, 'live': live})
    resume = next((r['batch'] for r in rows if r['batch'].status == ImportBatch.UNDOING), None)
    return render(request, 'expenses/import_history.html', {'rows': rows, 'resume': resume})


@login_required
@require_POST
def import_undo_view(request, uuid):
    batch = get_object_or_404(ImportBatch, uuid=uuid, user=request.user)
    if batch.status == ImportBatch.UNDONE:
        messages.info(request, _("This import has already been undone."))
        return redirect('import-history')
    try:
        deleted, left = undo_batch(batch)
    except UndoBusy:
        messages.info(request, _("This import is already being undone. Give it a moment."))
        return redirect('import-history')
    if left:
        messages.info(request, ngettext(
            'Undoing this import: %(left)s expense to go. This page continues by itself.',
            'Undoing this import: %(left)s expenses to go. This page continues by itself.', left) % {'left': left})
    else:
        messages.success(request, _("The import was undone: its expenses were removed and your balances restored."))
    return redirect('import-history')


@login_required
def import_report_view(request, uuid):
    """The rows an import did not bring in, and why, as a CSV."""
    batch = get_object_or_404(ImportBatch, uuid=uuid, user=request.user)
    if not batch.report:
        raise Http404
    status_names = {ERROR: _('Error'), DUPLICATE: _('Duplicate'), CREDIT_ROW: _('Money in'), LIMIT: _('Over plan limit'),
                    POSSIBLE: _('Possible duplicate'), TRANSFER: _('Transfer')}
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="skipped-rows-{batch.created_at:%Y%m%d-%H%M}.csv"'
    response.write('﻿')                          # so Excel opens it as UTF-8
    writer = csv.writer(response)
    writer.writerow([_('Row'), _('Date'), _('Description'), _('Amount'), _('Status'), _('Reason')])
    for item in batch.report:
        writer.writerow([item.get('row'), item.get('date'), _csv_safe(item.get('description', '')), item.get('amount'),
                         status_names.get(item.get('status'), item.get('status')), item.get('reason')])
    return response


def _csv_safe(text):
    """A cell that starts with = + - @ is read by a spreadsheet as a formula; a quote in front stops that."""
    text = str(text)
    return "'" + text if text[:1] in ('=', '+', '-', '@') else text

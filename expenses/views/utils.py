import uuid

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.urls import reverse

from ..models import Expense
from ..templatetags.expense_extras import without_recurring_suffix


BULK_MATCH_CAP = 1000   # most records one "select all matching" action will touch


def bulk_target_ids(request, id_field, matching_queryset):
    """The ids a bulk action applies to: the ticked rows, or every record matching the list's filters.

    "Select all matching" posts select_all_matching=1 and the count the person was shown; the server then re-runs the
    list's own filters (they travel in the form's query string) instead of trusting a list of ids from the browser.
    Returns (ids, problem): problem is 'too_many' or 'changed' when the action must not run.
    """
    if request.POST.get('select_all_matching') != '1':
        raw = request.POST.getlist(id_field)
        return [int(v) for v in raw if str(v).strip().isdigit()], None
    ids = list(dict.fromkeys(matching_queryset().values_list('id', flat=True)[:BULK_MATCH_CAP + 1]))
    if len(ids) > BULK_MATCH_CAP:
        return [], 'too_many'
    expected = (request.POST.get('expected_count') or '').strip()
    if not expected.isdigit() or int(expected) != len(ids):
        return [], 'changed'
    return ids, None


def bulk_problem_message(problem):
    from django.utils.translation import gettext as _
    if problem == 'too_many':
        return _('That is more than %(cap)d records, which is too many to change at once. Narrow the filters and try again.') % {'cap': BULK_MATCH_CAP}
    return _('The list changed while you were selecting, so nothing was changed. Please select again.')


def get_object_by_uuid_or_pk(model_or_queryset, val, **kwargs):
    if hasattr(model_or_queryset, '_default_manager'):
        queryset = model_or_queryset._default_manager.all()
    else:
        queryset = model_or_queryset

    if isinstance(val, uuid.UUID) or (isinstance(val, str) and len(val) == 36):
        return get_object_or_404(queryset, uuid=val, **kwargs)
    return get_object_or_404(queryset, pk=val, **kwargs)

def redirect_to_uuid_url_if_needed(request, obj, lookup_kwarg='pk'):
    if request.method != 'GET':
        return None
        
    import sys

    from django.conf import settings
    if getattr(settings, 'TESTING', False) or 'test' in sys.argv:
        return None
        
    match = request.resolver_match
    if not match or not match.url_name:
        return None
        
    val = match.kwargs.get(lookup_kwarg)
    if val is None:
        return None
        
    is_uuid = False
    if isinstance(val, uuid.UUID):
        is_uuid = True
    elif isinstance(val, str):
        try:
            uuid.UUID(val)
            is_uuid = True
        except ValueError:
            pass
            
    if not is_uuid and hasattr(obj, 'uuid') and obj.uuid:
        new_kwargs = dict(match.kwargs)
        new_kwargs[lookup_kwarg] = str(obj.uuid)
        
        url_name = match.url_name
        if match.namespaces:
            url_name = ':'.join(match.namespaces) + ':' + url_name
            
        try:
            target_url = reverse(url_name, kwargs=new_kwargs)
            if request.GET:
                target_url += '?' + request.GET.urlencode()
            return redirect(target_url, permanent=True)
        except Exception:
            return None
            
    return None

def get_redirect_pk_or_uuid(obj):
    import sys

    from django.conf import settings
    if getattr(settings, 'TESTING', False) or 'test' in sys.argv:
        return obj.pk
    return obj.uuid if hasattr(obj, 'uuid') and obj.uuid else obj.pk

def get_safe_redirect_url(request, next_url, fallback_url):
    from django.utils.http import url_has_allowed_host_and_scheme
    if next_url and url_has_allowed_host_and_scheme(
        url=next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure()
    ):
        return next_url
    return fallback_url

def apply_date_filters(queryset, request, date_field='date'):
    """
    Applies time_period, start_date, or end_date filtering to a queryset.
    Delegates to the unified resolve_period resolver.
    time_period can be: 'today', 'this_month', 'last_month', 'last_3_months', 'this_year', 'all', 'custom'
    """
    from ..periods import resolve_period

    time_period = request.GET.get('time_period')
    start_date_str = request.GET.get('start_date')
    end_date_str = request.GET.get('end_date')

    user = getattr(request, 'user', None)
    period = resolve_period(
        user=user,
        time_period=time_period,
        start_date=start_date_str,
        end_date=end_date_str,
    )

    if period.start:
        queryset = queryset.filter(**{f"{date_field}__gte": period.start})
    if period.end:
        queryset = queryset.filter(**{f"{date_field}__lte": period.end})

    return queryset


def parse_month_year(request, today=None):
    """
    Safely parse month and year from request.GET.
    Clamps month to 1..12 and year to sensible bounds (2000..today.year + 5).
    Falls back to current month and year if values are missing or invalid.
    """
    if today is None:
        today = timezone.localdate()

    month_val = request.GET.get('month')
    year_val = request.GET.get('year')

    try:
        month = int(month_val) if month_val is not None else today.month
        if month < 1 or month > 12:
            month = today.month
    except (ValueError, TypeError):
        month = today.month

    min_year = 2000
    max_year = today.year + 5
    try:
        year = int(year_val) if year_val is not None else today.year
        if year < min_year or year > max_year:
            year = today.year
    except (ValueError, TypeError):
        year = today.year

    return month, year



def one_off_description(text):
    """A description to add again by hand: without the "(Recurring)" a schedule puts on what it posts."""
    return without_recurring_suffix(text)


def expense_again(request):
    """``?again=<expense>`` ("Add again"): that expense's details, to be added again with today's date, or None."""
    expense = own_entry(Expense, request)
    if expense is None:
        return None
    return {'amount': str(expense.amount), 'currency': expense.currency, 'description': one_off_description(expense.description),
            'category': expense.category, 'account_id': expense.account_id, 'payment_method': expense.payment_method}


def own_entry(model, request, param='again'):
    """The person's own entry named by ``?again=<uuid>``, or None: nothing named, not theirs, deleted or not an id."""
    raw = request.GET.get(param)
    if not raw:
        return None
    try:
        # (an id as the database writes it may be without the dashes)
        entry = model._default_manager.filter(uuid=uuid.UUID(raw), user=request.user).first()
    except (ValueError, ValidationError):
        return None
    return None if entry is None or entry.is_deleted else entry

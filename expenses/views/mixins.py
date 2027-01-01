import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.http import JsonResponse
from django.utils import timezone
from django.utils.cache import patch_vary_headers

from connector.added import mark

from ..templatetags.digit_filters import grouped_number

from .. import activity
from ..capital_kinds import LOAN_PAYDOWN_SUBTYPES
from ..models import (
    CapitalEvent,
    Expense,
    Income,
    Loan,
    LoanDisbursement,
    LoanInterestRate,
    LoanRepayment,
    LoanTopUp,
    Notification,
    RecurringTransaction,
    Transfer,
    UserProfile,
)
from ..services import LoanService
from ..services_recurring import RecurringService
from ..utils import get_exchange_rate
from .utils import get_object_by_uuid_or_pk, redirect_to_uuid_url_if_needed

logger = logging.getLogger(__name__)


class FilterSheetCountMixin:
    """?count_only=1: how many rows the choices made in the phone's filter sheet would show."""

    def get(self, request, *args, **kwargs):
        if request.GET.get('count_only'):
            rows = self.get_queryset()
            count = len(rows) if isinstance(rows, list) else rows.count()
            profile = getattr(request.user, 'profile', None)
            return JsonResponse({'count': count, 'count_text': grouped_number(count, getattr(profile, 'currency', '₹'))})
        return super().get(request, *args, **kwargs)


def phone_filter_count(applied_state, default_sort='date_desc'):
    """The number on a phone's Filter and sort button: the filters chosen, and one for a sort that is not the usual one."""
    return len(applied_state.get('filters', {})) + (applied_state.get('sort', default_sort) != default_sort)


class PhoneListMixin:
    """The phone's day-grouped list (static/js/tx_phone.js): set `phone_rows` to the function that shapes this page's rows."""

    phone_rows = None

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['phone_rows'] = mark(self.request.user, type(self).phone_rows(context['object_list']))
        for row in context['phone_rows']:
            row['obj'].added_by = row.get('added_by')        # (the table on a computer reads the records themselves)
        context['today'] = timezone.localdate()
        context['yesterday'] = context['today'] - timedelta(days=1)
        context['phone_filter_count'] = phone_filter_count(getattr(self, 'applied_state', {}))
        return context


class HtmxPartialTemplateMixin:
    htmx_template_name = None

    def paginate_queryset(self, queryset, page_size):
        """A page past the end (its last row was just deleted, or an old link) is the last page, not "page not found"."""
        paginator = self.get_paginator(queryset, page_size, orphans=self.get_paginate_orphans(),
                                       allow_empty_first_page=self.get_allow_empty())
        page = paginator.get_page(self.kwargs.get(self.page_kwarg) or self.request.GET.get(self.page_kwarg) or 1)
        return paginator, page, page.object_list, page.has_other_pages()

    def get_template_names(self):
        is_htmx = (
            str(self.request.headers.get('HX-Request', '')).lower() == 'true' or
            str(self.request.META.get('HTTP_HX_REQUEST', '')).lower() == 'true'
        )
        if is_htmx and self.htmx_template_name:
            return [self.htmx_template_name]
        return super().get_template_names()

    def render_to_response(self, context, **response_kwargs):
        response = super().render_to_response(context, **response_kwargs)
        patch_vary_headers(response, ['HX-Request'])
        return response


class RecurringTransactionMixin:
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            process_user_recurring_transactions(request.user, max_catchup=2)
        return super().dispatch(request, *args, **kwargs)

def _tell_transfer_skipped(user, rt, entry_date, error):
    """One notice per schedule and day when a scheduled transfer waits because the paying account is short of money."""
    from django.urls import reverse
    from django.utils.translation import gettext as _
    slug = f'transfer-short:{rt.pk}:{entry_date.isoformat()}'
    if Notification.objects.filter(user=user, slug=slug).exists():
        return
    reason = ' '.join(getattr(error, 'messages', None) or [str(error)])
    Notification.objects.create(
        user=user, notification_type='RECURRING', slug=slug, related_transaction=rt,
        title=_('A scheduled transfer is waiting for money')[:255], message=reason,
        link=reverse('recurring-list'))


def process_user_recurring_transactions(user, **how):
    """See _process_user_recurring_transactions. What a schedule posts is not something the person did (Settings, Activity), unless
    they asked for that one: "Add it now"."""
    if how.get('only'):
        return _process_user_recurring_transactions(user, **how)
    with activity.quiet():
        return _process_user_recurring_transactions(user, **how)


def _process_user_recurring_transactions(user, force=False, max_catchup=None, only=None, early=False):
    """Posts what is due. ``only``: the id of one schedule, to post just that one. ``early`` (with ``only``): post the
    schedule's next entry now, dated today, and count that cycle as done: the schedule's own dates do not change."""
    if not user.is_authenticated:
        return
    today = timezone.localdate()

    # Pre-EMI interest of loans paid out in stages: every bill whose day has come (one cheap query for everyone else)
    from ..pre_emi import PreEmiService
    with activity.quiet():
        PreEmiService.post_due_for_user(user, today)

    # Skip if already processed today for this user (prevents redundant writes on every page load)
    # Bypass cooldown when running unit tests ('test' in sys.argv), when force=True, or when user has due items (next_due_date <= today)
    import sys
    is_testing = 'test' in sys.argv or getattr(settings, 'TESTING', False)
    cooldown_key = f'recurring_processed_{user.id}_{today}'
    if not is_testing and not force:
        # (only the schedules the plan leaves open: a locked one stays due, and would start this whole run on every page)
        from ..plan_locks import open_schedules
        has_due_items = open_schedules(user).filter(next_due_date__lte=today).exists()
        if not has_due_items:
            if not cache.add(cooldown_key, True, 86400):  # atomic lock acquisition for 24 hours
                return
            return
    else:
        cache.set(cooldown_key, True, 86400)

    profile = user.profile
    recurring_txs = (
        RecurringTransaction.objects.filter(user=user, is_active=True)
        .select_related('account', 'from_account', 'to_account', 'loan', 'payout_for')
        .prefetch_related('fund_splits__holding')
        .order_by('created_at', 'id')
    )
    
    # Enforce Tier Limits for processing
    from finance_tracker.plans import get_limit
    limit = get_limit(profile.active_tier, 'recurring_transactions')
    # What the plan has locked takes no new entries: a schedule on such an account or loan waits, holding no place in the plan's
    # number, and catches up once it is open again
    if limit != -1:
        from ..plan_locks import Waiting
        waiting = Waiting(user)
        recurring_txs = [rt for rt in recurring_txs if not waiting.on(rt)][:limit]

    loan_principal_paid_map = {}
    loan_balance_changes = {}       # {loan id: [(date, change to the principal)]}: prepayments (-) and top-ups (+)
    latest_rate_map = {}
    staged_payouts = {}             # {loan id: [(date, amount)]} of a loan paid out in stages: interest is only on what has been paid out
    
    try:
        base_currency = user.profile.currency
    except UserProfile.DoesNotExist:
        return

    loan_ids = [rt.loan_id for rt in recurring_txs if rt.transaction_type == 'LOAN' and rt.loan_id]
    if loan_ids:
        repayment_totals = (
            LoanRepayment.objects.filter(loan_id__in=loan_ids)
            .values('loan_id')
            .annotate(total_principal=Sum('principal_portion'))
        )
        loan_principal_paid_map = {
            row['loan_id']: Decimal(str(row['total_principal'] or 0))
            for row in repayment_totals
        }
        # Prepayments lower the balance and top-ups raise it, each from its own date: an
        # instalment being caught up for an earlier month must not see a later prepayment or top-up.
        for row in (CapitalEvent.objects
                    .filter(linked_loan_id__in=loan_ids, subtype__in=LOAN_PAYDOWN_SUBTYPES)
                    .values('linked_loan_id', 'date', 'amount')):
            loan_balance_changes.setdefault(row['linked_loan_id'], []).append((row['date'], -Decimal(str(row['amount'] or 0))))
        for row in LoanTopUp.objects.filter(loan_id__in=loan_ids).values('loan_id', 'date', 'amount'):
            loan_balance_changes.setdefault(row['loan_id'], []).append((row['date'], Decimal(str(row['amount'] or 0))))

        # A loan paid out in stages owes interest only on the money paid out by each posting date (not the sanctioned amount)
        for row in (LoanDisbursement.objects
                    .filter(loan_id__in=loan_ids, loan__pre_emi_enabled=True, is_deleted=False, topup__isnull=True)
                    .values('loan_id', 'date', 'amount')):
            staged_payouts.setdefault(row['loan_id'], []).append((row['date'], Decimal(str(row['amount'] or 0))))

        # Every rate of each loan: the one in force on each posting date is picked below
        rates = LoanInterestRate.objects.filter(loan_id__in=loan_ids).order_by('loan_id', 'effective_date', 'id')
        pending_loans = set()
        for r in rates:
            latest_rate_map.setdefault(r.loan_id, []).append((r.effective_date, r.interest_rate))
            if not r.applied and r.effective_date <= today:
                pending_loans.add(r.loan_id)
        if pending_loans:
            # Rate changes dated ahead whose day has come: they move the loan's end or its EMI, as chosen
            for loan in Loan.objects.filter(pk__in=pending_loans):
                LoanService.apply_pending_rate_changes(loan, today)
            fresh = dict(RecurringTransaction.objects.filter(pk__in=[rt.pk for rt in recurring_txs if rt.loan_id in pending_loans])
                         .values_list('pk', 'amount'))
            for rt in recurring_txs:
                if rt.pk in fresh:
                    rt.amount = fresh[rt.pk]

    MAX_CATCHUP_PER_RUN = max_catchup if max_catchup is not None else 100
    backlog_remaining = False

    late = {}                                       # {schedule id: how many entries went in for days gone by}
    early = early and only is not None
    for rt in recurring_txs:
        if only is not None and rt.pk != only:
            continue
        with transaction.atomic():
            # Failsafe: If any linked account or physical asset is inactive, auto-deactivate schedule and skip
            if (
                (rt.account and not rt.account.is_active) or
                (rt.from_account and not rt.from_account.is_active) or
                (rt.to_account and not rt.to_account.is_active) or
                (rt.physical_asset and not rt.physical_asset.is_active) or
                (rt.payout_for and not rt.payout_for.is_active)
            ):
                rt.is_active = False
                rt.save(update_fields=['is_active'])
                continue

            if not rt.last_processed_date:
                current_date = rt.first_due_date()
            else:
                current_date = rt.get_next_date(
                    rt.last_processed_date, rt.frequency, rt.start_date,
                    rt.is_last_day_of_month, rt.is_last_working_day
                )

            if rt.end_date and current_date > rt.end_date:
                rt.is_active = False
                rt.save(update_fields=['is_active'])
                continue

            if current_date > today and not early:
                continue

            # Something is due. Two page loads can run this at once: take the row, and go on from what the other left
            locked = RecurringTransaction.objects.select_for_update().filter(pk=rt.pk).values('last_processed_date', 'is_active').first()
            if not locked or not locked['is_active']:
                continue
            if locked['last_processed_date'] != rt.last_processed_date:
                rt.last_processed_date = locked['last_processed_date']
                current_date = (rt.get_next_date(rt.last_processed_date, rt.frequency, rt.start_date,
                                                 rt.is_last_day_of_month, rt.is_last_working_day)
                                if rt.last_processed_date else rt.first_due_date())
                if current_date > today and not early:
                    continue

            exchange_rate = Decimal('1.0')
            if rt.currency != base_currency:
                try:
                    exchange_rate = get_exchange_rate(rt.currency, base_currency)
                except Exception as exc:
                    logger.error("Failed to fetch exchange rate for currency %s to %s for user %s: %s", rt.currency, base_currency, user.id, exc, exc_info=True)
                    continue

            base_amount = (rt.amount * exchange_rate).quantize(Decimal('0.01'))

            iterations = 0
            while (current_date <= today or (early and iterations == 0)) and iterations < MAX_CATCHUP_PER_RUN:
                iterations += 1
                if rt.end_date and current_date > rt.end_date:
                    rt.is_active = False
                    break

                entry_date = today if early else current_date    # (an early run is dated today, and counts as this cycle's)
                description = f"{rt.description} (Recurring)"
                posted_successfully = False
                
                if rt.transaction_type in ('EXPENSE', 'INSURANCE_PREMIUM'):
                    category = rt.category or ('Insurance' if rt.transaction_type == 'INSURANCE_PREMIUM' else 'Uncategorized')
                    exists = Expense.objects.filter(user=user, date=entry_date, amount=rt.amount, description=description, currency=rt.currency, category=category).exists()
                    if not exists:
                        try:
                            Expense(
                                user=user, date=entry_date, amount=rt.amount,
                                currency=rt.currency, category=category,
                                description=description, payment_method=rt.payment_method or 'OTHER',
                                exchange_rate=exchange_rate, base_amount=base_amount,
                                account=rt.account,
                                linked_physical_asset=rt.physical_asset if rt.transaction_type == 'INSURANCE_PREMIUM' else None,
                            ).save()
                            posted_successfully = True
                        except Exception as exc:
                            logger.error("Recurring expense posting failed for rt %s on %s", rt.id, entry_date, exc_info=exc)
                            break
                    else:
                        posted_successfully = True

                elif rt.transaction_type == 'TRANSFER':
                    if not (rt.from_account and rt.to_account):
                        logger.error("Recurring transfer %s missing from_account or to_account; auto-deactivating.", rt.id)
                        rt.is_active = False
                        break

                    # Transfers always use the from_account's currency as primary
                    # Only this schedule's own posting counts, or one that belongs to no schedule (made by hand, or its
                    # schedule was deleted). Another schedule with the same amount, accounts and name (two SIPs into
                    # one fund account) must still post its own.
                    # A transfer made late is the one for its own due date, not for the day it was made.
                    exists = Transfer.objects.filter(
                        Q(recurring_schedule=rt) | Q(recurring_schedule__isnull=True),
                        Q(date=entry_date, scheduled_for__isnull=True) | Q(scheduled_for=current_date),
                        user=user, amount=rt.amount,
                        from_account=rt.from_account, to_account=rt.to_account,
                        description=description
                    ).exists()
                    if not exists:
                        def move_money(on):
                            transfer = Transfer(
                                user=user, date=on, amount=rt.amount,
                                from_account=rt.from_account, to_account=rt.to_account,
                                description=description, recurring_schedule=rt,
                                scheduled_for=current_date if on > current_date else None,
                            )
                            transfer.save()
                            return transfer

                        try:
                            try:
                                new_transfer = move_money(entry_date)
                            except ValidationError:
                                if entry_date >= today:
                                    raise
                                # The account was short on that past day, and nothing added since changes that. It has the
                                # money now, or this raises again: the transfer is made today, when it could be.
                                new_transfer = move_money(today)
                            posted_successfully = True
                            if rt.fund_splits.all():
                                from ..holdings_service import record_instalment
                                record_instalment(rt, new_transfer)
                        except ValidationError as e:
                            # not enough money in the paying account: leave it for the next time rather than overdraw it
                            logger.info("Recurring transfer %s on %s not posted: %s", rt.id, entry_date, e)
                            _tell_transfer_skipped(user, rt, entry_date, e)
                            break
                        except Exception as e:
                            logger.error("Recurring transfer posting failed for rt %s on %s", rt.id, entry_date, exc_info=e)
                            break 
                    else:
                        posted_successfully = True

                elif rt.transaction_type == 'LOAN':
                    if not (rt.loan and rt.account):
                        logger.error("Recurring loan repayment %s missing loan or account; auto-deactivating.", rt.id)
                        rt.is_active = False
                        break

                    principal_paid = loan_principal_paid_map.get(rt.loan_id, Decimal('0.00'))
                    changes_by_now = sum((change for when, change in loan_balance_changes.get(rt.loan_id, ()) if when <= entry_date),
                                         Decimal('0.00'))
                    interest_only = rt.loan.repayment_type in ('INTEREST_ONLY', 'BULLET')
                    remaining_principal = (
                        Decimal(str(rt.loan.initial_principal))
                        + changes_by_now
                        - principal_paid
                        - Decimal(str(getattr(rt.loan, 'opening_paid_principal', 0) or 0))
                    ).quantize(Decimal('0.01'))
                    if remaining_principal <= 0:
                        logger.info("Loan %s principal fully paid off; auto-deactivating recurring schedule %s.", rt.loan_id, rt.id)
                        rt.is_active = False
                        break

                    # The rate in force on THIS occurrence (catching up across a rate change must
                    # not apply today's rate to old months, nor a future rate to today).
                    annual_rate = LoanService.rate_on(latest_rate_map.get(rt.loan_id, []), entry_date)

                    interest_base = remaining_principal
                    payouts = staged_payouts.get(rt.loan_id)
                    if payouts:
                        paid_out = sum((amount for when, amount in payouts if when <= entry_date), Decimal('0.00'))
                        interest_base = max(Decimal('0.00'), remaining_principal - max(Decimal('0.00'), Decimal(str(rt.loan.initial_principal)) - paid_out))
                        remaining_principal = interest_base          # (what the lender has not paid out yet is not owed)
                        if remaining_principal <= 0:
                            # Nothing was owed on this date, and more is still to be paid out: no EMI, and the schedule goes on
                            rt.last_processed_date = current_date
                            current_date = rt.get_next_date(current_date, rt.frequency, rt.start_date,
                                                            rt.is_last_day_of_month, rt.is_last_working_day)
                            continue
                    interest_payment = LoanService.period_interest(interest_base, annual_rate, rt.frequency)

                    repayment_amount = Decimal(str(rt.amount)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                    principal_payment = (repayment_amount - interest_payment).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

                    if interest_only and principal_payment < 1:
                        # The payment is the month's interest and nothing else (a paisa over is rounding, and less than the
                        # interest is what the person chose to pay): the principal is untouched until it is paid back
                        interest_payment, principal_payment = repayment_amount, Decimal('0.00')
                    elif principal_payment <= 0:
                        logger.error("Recurring loan repayment amount %s is too low to cover interest for loan %s; auto-deactivating schedule %s.", rt.amount, rt.loan_id, rt.id)
                        rt.is_active = False
                        break

                    if principal_payment > remaining_principal:
                        principal_payment = remaining_principal.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                        repayment_amount = (principal_payment + interest_payment).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

                    # (a pre-EMI interest entry on the same day, from the same account, is not this EMI)
                    exists = LoanRepayment.objects.filter(
                        loan=rt.loan,
                        date=entry_date,
                        from_account=rt.account,
                        pre_emi_period_end__isnull=True,
                    ).exists()
                    if not exists:
                        try:
                            LoanRepayment.objects.create(
                                loan=rt.loan,
                                from_account=rt.account,
                                date=entry_date,
                                amount=repayment_amount,
                                principal_portion=principal_payment,
                                interest_portion=interest_payment,
                            )
                            loan_principal_paid_map[rt.loan_id] = principal_paid + principal_payment
                            posted_successfully = True
                            if remaining_principal - principal_payment <= 0:
                                rt.is_active = False      # (that was the last of it: the schedule stops with the loan)
                        except Exception as exc:
                            logger.error("Recurring loan repayment posting failed for rt %s on %s", rt.id, entry_date, exc_info=exc)
                            break
                    else:
                        posted_successfully = True

                elif rt.transaction_type == 'CAPITAL':
                    subtype = rt.capital_subtype or 'other'
                    exists = CapitalEvent.objects.filter(
                        Q(note=description, account=rt.account) | ~Q(note__endswith='(Recurring)'),
                        user=user, date=entry_date, amount=rt.amount, currency=rt.currency, subtype=subtype,
                    ).exists()
                    if not exists:
                        try:
                            CapitalEvent(
                                user=user, date=entry_date, amount=rt.amount,
                                currency=rt.currency, subtype=subtype,
                                category=rt.category or '',
                                note=description, account=rt.account,
                                linked_loan=rt.loan,
                                exclude_from_averages=rt.exclude_from_averages,
                                exclude_from_budget=rt.exclude_from_budget,
                                include_in_net_worth=rt.include_in_net_worth,
                            ).save()
                            posted_successfully = True
                        except Exception as exc:
                            logger.error("Recurring capital event posting failed for rt %s on %s", rt.id, entry_date, exc_info=exc)
                            break
                    else:
                        posted_successfully = True

                else:
                    source = rt.source or 'Other'
                    # The source is free text on a schedule; keep the matching type, else "Other"
                    # (it used to fall back to the model default, "Salary", for everything).
                    source_type = source if source in dict(Income.SOURCE_TYPE_CHOICES) else 'Other'
                    # The same entry again (a run that was cut short, or typed in by hand): the account and the description are
                    # part of it, so two deposits paying the same interest on the same day are two entries.
                    # An entry the person made by hand (or a setup did) for the same payment counts as the one this schedule would
                    # post; the entries a run itself posted end in "(Recurring)", and only this schedule's own, into this account,
                    # count: two schedules paying the same amount on the same day are two entries.
                    exists = Income.objects.filter(
                        Q(description=description, account=rt.account) | ~Q(description__endswith='(Recurring)'),
                        user=user, date=entry_date, amount=rt.amount, currency=rt.currency, source=source,
                    ).exists()
                    if not exists:
                        try:
                            Income(
                                user=user, date=entry_date, amount=rt.amount,
                                currency=rt.currency, source=source, source_type=source_type,
                                description=description, exchange_rate=exchange_rate,
                                base_amount=base_amount, account=rt.account,
                            ).save()
                            posted_successfully = True
                        except Exception as exc:
                            logger.error("Recurring income posting failed for rt %s on %s", rt.id, entry_date, exc_info=exc)
                            break
                    else:
                        posted_successfully = True

                if not posted_successfully:
                    break
                
                if entry_date < today and not exists:
                    late[rt.pk] = late.get(rt.pk, 0) + 1
                rt.last_processed_date = current_date
                current_date = rt.get_next_date(
                    current_date, rt.frequency, rt.start_date,
                    rt.is_last_day_of_month, rt.is_last_working_day
                )

            if rt.is_active and current_date <= today and iterations >= MAX_CATCHUP_PER_RUN:
                backlog_remaining = True

            rt.save(update_fields=['last_processed_date', 'is_active'])

    if late:
        from ..alerts import tell_caught_up
        tell_caught_up(user, late)

    if backlog_remaining:
        logger.info(
            "Recurring transactions backlog remaining for user %s (capped at %d iterations). Will resume next run.",
            user.id, MAX_CATCHUP_PER_RUN,
        )
    elif not is_testing:
        cache.set(cooldown_key, True, 86400)


class UUIDOrIntLookupMixin:
    def get_object(self, queryset=None):
        if queryset is None:
            queryset = self.get_queryset()
        pk = self.kwargs.get(self.pk_url_kwarg or 'pk')
        
        return get_object_by_uuid_or_pk(queryset, pk)

    def dispatch(self, request, *args, **kwargs):
        if request.method == 'GET' and (self.pk_url_kwarg or 'pk') in kwargs:
            try:
                obj = self.get_object()
                
                redirect_response = redirect_to_uuid_url_if_needed(request, obj, lookup_kwarg=self.pk_url_kwarg or 'pk')
                if redirect_response:
                    return redirect_response
            except Exception:
                pass
        return super().dispatch(request, *args, **kwargs)

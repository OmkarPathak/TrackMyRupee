"""Closing an account, reopening it, and deleting one that was never used. The rules are in expenses/account_closing.py."""
from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views import View

from finance_tracker.plans import get_limit

from .. import account_closing
from ..account_types import STRATEGY, available_cash_codes, strategy_for
from ..models import Account
from ..plan_locks import open_accounts
from ..posthog_utils import ph_capture
from .utils import get_object_by_uuid_or_pk, redirect_to_uuid_url_if_needed

__all__ = ['AccountCloseView', 'AccountDeleteView', 'AccountRestoreView']


class CloseAccountForm(forms.Form):
    MOVED, GONE = 'moved', 'gone'

    closed_on = forms.DateField(label=gettext_lazy('Closed on'), widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}))
    money = forms.ChoiceField(required=False, choices=[(MOVED, ''), (GONE, '')])
    move_to = forms.ModelChoiceField(
        required=False, queryset=Account.objects.none(), label=gettext_lazy('Account'), empty_label=None,
        widget=forms.Select(attrs={'class': 'form-select searchable-select'}))

    def __init__(self, *args, account, **kwargs):
        self.account = account
        self.last_entry = account_closing.last_entry_date(account)
        self.has_money = account_closing.keeps_cash(account) and account.balance != 0
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        self.fields['closed_on'].initial = max(today, self.last_entry) if self.last_entry and self.last_entry > today else today
        self.fields['closed_on'].widget.format = '%Y-%m-%d'
        self.fields['closed_on'].widget.attrs['max'] = today.isoformat()
        if self.last_entry:
            self.fields['closed_on'].widget.attrs['min'] = self.last_entry.isoformat()
        if self.has_money:
            # Only accounts that hold money themselves: what goes into a deposit or a fund says more than an amount
            self.fields['move_to'].queryset = (
                open_accounts(account.user).filter(account_type__in=available_cash_codes()).exclude(pk=account.pk)
                .order_by('-is_pinned', 'created_at', 'id'))
            self.can_move = self.fields['move_to'].queryset.exists()
            self.fields['money'].initial = self.MOVED if self.can_move else self.GONE
        else:
            self.can_move = False

    @property
    def amount(self):
        return abs(self.account.balance)

    @property
    def below_zero(self):
        return self.account.balance < 0

    @property
    def still_worth(self):
        """What a fund, a policy, a deposit, a house or a loan is worth, when it is worth something: it leaves net worth with the
        account (a loan does not: it is still owed)."""
        if account_closing.keeps_cash(self.account):
            return None
        from ..account_valuation import get_current
        try:
            value = abs(get_current(self.account))
        except Exception:
            value = abs(self.account.balance)
        return value or None

    @property
    def is_loan(self):
        return strategy_for(self.account.account_type) == STRATEGY.LOAN_OUTSTANDING

    def clean_closed_on(self):
        day = self.cleaned_data['closed_on']
        if day > timezone.localdate():
            raise ValidationError(_('The closing date cannot be in the future.'))
        if self.last_entry and day < self.last_entry:
            raise ValidationError(_('This account has an entry on %(date)s. Choose that day or a later one.') % {
                'date': self.last_entry.strftime('%-d %b %Y')})
        return day

    def clean(self):
        cleaned = super().clean()
        if account_closing.owes_on_card(self.account):
            raise ValidationError(_('Pay this card off first, then close it.'))
        if self.has_money:
            if not cleaned.get('money'):
                self.add_error('money', _('Say where the money went.'))
            elif cleaned['money'] == self.MOVED and not cleaned.get('move_to') and 'move_to' not in self.errors:
                self.add_error('move_to', _('Choose the account.'))
        return cleaned

    def save(self):
        data = self.cleaned_data
        moved = self.has_money and data['money'] == self.MOVED
        return account_closing.close(self.account, data['closed_on'], move_to=data['move_to'] if moved else None,
                                     correct=self.has_money and not moved)


def _plan_locks(request, account):
    if request.user.profile.is_account_locked(account):
        messages.error(request, _('This account is locked. Please upgrade your plan to modify it.'))
        return redirect('pricing')
    return None


class AccountCloseView(LoginRequiredMixin, View):
    """The questions, in the sheet on the account's page (htmx) or as a page of their own."""

    def _account(self, request, pk):
        return get_object_by_uuid_or_pk(Account, pk, user=request.user)

    def _done(self, request, account):
        url = reverse('account-detail', args=[account.uuid])
        if request.headers.get('HX-Request'):
            response = HttpResponse(status=200)
            response['HX-Redirect'] = url
            return response
        return redirect(url)

    def _answer(self, request, form, status=200):
        name = 'expenses/partials/_account_close_form.html' if request.headers.get('HX-Request') else 'expenses/account_close.html'
        return render(request, name, {'form': form, 'account': form.account, 'owes': account_closing.owes_on_card(form.account)}, status=status)

    def get(self, request, pk):
        account = self._account(request, pk)
        if not account.is_active:
            return self._done(request, account)
        return (redirect_to_uuid_url_if_needed(request, account) or _plan_locks(request, account)
                or self._answer(request, CloseAccountForm(account=account)))

    def post(self, request, pk):
        account = self._account(request, pk)
        if not account.is_active:
            return self._done(request, account)     # (the same answer sent twice: a second tap, or a weak signal)
        refused = _plan_locks(request, account)
        if refused:
            return refused
        form = CloseAccountForm(request.POST, account=account)
        if form.is_valid():
            try:
                form.save()
            except ValidationError as problem:          # (the transfer itself was refused, in its own words)
                form.add_error(None, ' '.join(problem.messages))
        if not form.is_valid():
            return self._answer(request, form)
        messages.success(request, _('%(account)s is closed.') % {'account': account.name})
        ph_capture(request.user, 'account_closed', {'account_type': account.account_type, 'had_money': form.has_money})
        return self._done(request, account)


class AccountDeleteView(LoginRequiredMixin, View):
    """Only for an account with nothing in it: one added by mistake. Any other is closed instead, which keeps its history."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
        self.account = get_object_by_uuid_or_pk(Account, kwargs['pk'], user=request.user, is_active=True)
        if request.user.profile.is_account_locked(self.account):
            messages.error(request, _("This account is locked. Please upgrade your plan to delete it."))
            return redirect('pricing')
        if not account_closing.never_used(Account.objects.filter(pk=self.account.pk)).exists():
            messages.info(request, _('%(account)s has history, so it can be closed but not deleted.') % {'account': self.account.name})
            return redirect('account-close', pk=self.account.uuid)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, pk):
        return render(request, 'expenses/account_delete_confirm.html', {'account': self.account, 'object': self.account})

    def post(self, request, pk):
        self.account.delete()
        messages.success(request, _("Account deleted successfully."))
        ph_capture(request.user, 'account_deleted', {})
        return redirect('account-list')


class AccountRestoreView(LoginRequiredMixin, View):
    def post(self, request, pk):
        account = get_object_by_uuid_or_pk(Account, pk, user=request.user)
        if account.is_active:
            return redirect('account-detail', pk=account.uuid)
        redirect_response = redirect_to_uuid_url_if_needed(request, account)
        if redirect_response:
            return redirect_response
        if not request.user.profile.can_add_account():
            limit = get_limit(request.user.profile.active_tier, 'accounts')
            messages.error(request, _("You have reached the limit of %(limit)s accounts for your current plan. Please upgrade to reopen this account.") % {'limit': limit})
            return redirect('pricing')
        if Account.objects.filter(user=request.user, name__iexact=account.name, is_active=True).exists():
            messages.error(request, _("You have another account named '%(name)s'. Rename that one before reopening this one.") % {'name': account.name})
            return redirect('account-detail', pk=account.uuid)
        account_closing.reopen(account)
        messages.success(request, _('%(account)s is open again.') % {'account': account.name})
        ph_capture(request.user, 'account_reopened', {})
        return redirect('account-detail', pk=account.uuid)

import json
import re
import uuid
from datetime import timedelta
from decimal import Decimal

from allauth.socialaccount.models import SocialAccount
from django import forms
from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django_recaptcha.fields import ReCaptchaField
from django_recaptcha.widgets import ReCaptchaV3

from finance_tracker.plans import get_limit

from .account_closing import lock_form
from .account_valuation import get_deposit_interest
from .chip_select import ChipSelect, DateChipInput
from .form_defaults import default_account, default_payer_account, last_used_account, most_used_account, only_choice
from .investing import is_investment_type
from .capital_kinds import CAPITAL_INFLOW_SUBTYPES
from .models import (
    Account,
    CapitalEvent,
    Category,
    Expense,
    GoalContribution,
    Holding,
    Income,
    Loan,
    LoanInterestRate,
    LoanDisbursement,
    LoanRepayment,
    LoanTopUp,
    PhysicalAsset,
    RecurringTransaction,
    SavingsGoal,
    Transfer,
    UserProfile,
)
from .plan_locks import open_accounts, open_loans
from .services_recurring import RecurringService
from .transfer_notes import LOAN_ENDS, is_a_loans_account
from .utils import BOOTSTRAP_ICONS, get_exchange_rate


class AccountSelect(forms.Select):
    """The account dropdown. Each option carries the account's plain name and its balance separately, so the closed
    dropdown can show just the name (a long name plus a balance ran under the arrow) with the balance written under it,
    while the open list still shows both."""

    def use_required_attribute(self, initial):
        return False        # (the select is swapped for a searchable widget the browser cannot focus)

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        instance = getattr(value, 'instance', None)
        if instance is not None and getattr(instance, 'name', None):
            option['attrs']['data-short'] = instance.name
            option['attrs']['data-balance'] = f"{instance.currency}{instance.formatted_balance}"
            option['attrs']['data-type'] = instance.account_type
        return option


# What an expense can be paid with from each kind of account, the same as when one is added (possibleFor in
# static/js/expense_composer.js). Cash is often noted against a bank account by someone who keeps no wallet here.
# A kind that is not listed takes anything.
_BANK_METHODS = ('UPI', 'Debit Card', 'NetBanking', 'Cash')
PAYMENT_METHODS_FOR_ACCOUNT = {
    'CASH_WALLET': ('Cash',),
    'CREDIT_CARD': ('Credit Card', 'UPI'),
    'SAVINGS_ACCOUNT': _BANK_METHODS, 'SALARY_ACCOUNT': _BANK_METHODS, 'CURRENT_ACCOUNT': _BANK_METHODS, 'DIGITAL_WALLET': _BANK_METHODS,
}


class CachedModelChoiceField(forms.ModelChoiceField):
    """ModelChoiceField that can resolve selected objects from a preloaded map.

    This avoids repeated queryset.get(pk=...) calls during formset validation.
    """

    def __init__(self, *args, object_cache=None, **kwargs):
        self.object_cache = object_cache or {}
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            return None

        try:
            lookup_key = int(value)
        except (TypeError, ValueError):
            lookup_key = value

        obj = self.object_cache.get(lookup_key)
        if obj is not None:
            return obj

        return super().to_python(value)


class MoneyInput(forms.NumberInput):
    """An amount field. static/js/money_input.js shows it grouped for its currency (1,00,000 for the rupee,
    100,000 for the rest) and posts the plain number; commas that still arrive are dropped here so an amount
    typed with them is never refused."""
    input_type = 'number'
    primary = False

    def __init__(self, attrs=None):
        attrs = dict(attrs or {})
        attrs['data-money'] = ''
        if self.primary:
            attrs['data-money-primary'] = ''
        super().__init__(attrs)

    def value_from_datadict(self, data, files, name):
        value = super().value_from_datadict(data, files, name)
        return value.replace(',', '').strip() if isinstance(value, str) else value


class PrimaryMoneyInput(MoneyInput):
    """The main amount of a form: the script joins it with the form's currency select into one control."""
    primary = True


INCOME_SOURCE_ICONS = {
    'Salary': 'bi-briefcase', 'Freelance / Consulting': 'bi-laptop', 'Business': 'bi-shop', 'Investment Returns': 'bi-graph-up-arrow',
    'Rental Income': 'bi-house', 'Cashback & Rewards': 'bi-gift', 'Refund / Reimbursement': 'bi-arrow-counterclockwise', 'Other': 'bi-three-dots',
}
LOAN_TYPE_ICONS = {'HOME': 'bi-house', 'CAR': 'bi-car-front', 'PERSONAL': 'bi-person', 'EDUCATION': 'bi-mortarboard', 'BUSINESS': 'bi-shop', 'OTHER': 'bi-three-dots'}
PAYMENT_METHOD_ICONS = {'Cash': 'bi-cash-stack', 'Credit Card': 'bi-credit-card', 'Debit Card': 'bi-card-checklist', 'UPI': 'bi-qr-code-scan', 'NetBanking': 'bi-bank'}
RECURRING_TYPE_ICONS = {'EXPENSE': 'bi-cart', 'INCOME': 'bi-wallet2', 'TRANSFER': 'bi-arrow-left-right', 'LOAN': 'bi-bank', 'CAPITAL': 'bi-bag-check', 'INSURANCE_PREMIUM': 'bi-shield-check'}


class SearchableSelectFormMixin:
    """Mixin to automatically ensure all single-select fields have the 'searchable-select' CSS class.

    It also pre-selects the only choice: on a form for something new, a required dropdown with exactly one
    option starts on that option. A form lists fields in `keep_empty_fields` to opt out (for example the
    "To" account of a transfer, which must differ from the "From" account).
    """
    keep_empty_fields = ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.Select) and not isinstance(field.widget, (forms.SelectMultiple, forms.CheckboxSelectMultiple, ChipSelect)):
                css_class = field.widget.attrs.get('class', '')
                if 'searchable-select' not in css_class and 'django-multi-select' not in css_class:
                    field.widget.attrs['class'] = f"{css_class} searchable-select".strip()

    def get_initial_for_field(self, field, field_name):
        value = super().get_initial_for_field(field, field_name)
        # Worked out when the field is drawn, because forms set their querysets after this mixin has run
        if value not in (None, '') or self.is_bound or field_name in self.keep_empty_fields:
            return value
        instance = getattr(self, 'instance', None)
        if instance is None or instance.pk:
            return value        # editing something that exists (or a form with nothing to fill): leave it as saved
        only = only_choice(field)
        return value if only is None else only


class AccountRequiredMixin:
    """Make the account field(s) mandatory so every rupee is traced to an account.

    A row saved before this rule existed may have no account; editing such a row keeps the field
    optional, so unrelated edits do not silently move money on a backdated balance.
    """
    required_account_fields = ('account',)
    account_required_message = _('Select an account so your balances stay accurate.')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.required_account_fields:
            field = self.fields.get(name)
            if field is None:
                continue
            field.required = not self._is_legacy_without_account(name)
            field.error_messages['required'] = self.account_required_message
            # The select is swapped for a searchable widget, so the browser cannot focus the hidden
            # native control ("invalid form control is not focusable") and would block the submit
            # without a word. Validate on the server and show the error under the field instead.
            field.widget.use_required_attribute = lambda initial: False

    def _is_legacy_without_account(self, name):
        instance = getattr(self, 'instance', None)
        return bool(instance is not None and instance.pk and getattr(instance, f'{name}_id', None) is None)


def form_category_names(user):
    """The category names this user may pick on an expense (their own, within what their plan unlocks), in order.
    Loaded once per request: the result is kept on the user object."""
    active_tier = user.profile.active_tier
    cache_ = getattr(user, '_expense_form_category_cache', None)
    if cache_ and cache_.get('tier') == active_tier:
        return [name for name, _label in cache_['choices']]
    categories = Category.objects.filter(user=user).order_by('id')
    limit = get_limit(active_tier, 'budget_categories')
    if limit != -1:
        categories = categories[:limit]
    choices = [(cat.name, cat.name) for cat in categories]
    user._expense_form_category_cache = {'tier': active_tier, 'choices': choices}
    return [name for name, _label in choices]


class ExpenseForm(AccountRequiredMixin, SearchableSelectFormMixin, forms.ModelForm):
    class Meta:
        model = Expense
        fields = ['date', 'amount', 'currency', 'account', 'description', 'category', 'payment_method', 'client_dedup_key']
        widgets = {
            'date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'amount': PrimaryMoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'currency': forms.Select(attrs={'class': 'form-select'}),
            'account': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'description': forms.TextInput(attrs={'class': 'form-control'}),
            'payment_method': forms.Select(attrs={'class': 'form-select'}),
            'client_dedup_key': forms.HiddenInput(),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        
        if not self.is_bound and not self.instance.pk:
            self.fields['client_dedup_key'].initial = str(uuid.uuid4())
        self.fields['date'].initial = timezone.localdate
        
        # If user is provided, populate category choices
        if user:
            self.fields['currency'].initial = user.profile.currency
            self.fields['payment_method'].initial = 'Credit Card'
            profile = user.profile
            active_tier = profile.active_tier

            # Category choices are loaded once per request/user object (see form_category_names)
            choices = [(name, name) for name in form_category_names(user)]

            self.fields['category'].widget = forms.Select(choices=choices, attrs={'class': 'form-select django-multi-select'})
            self._allowed_categories = {name for name, _label in choices}
            
            # Cache account queryset/default account id to avoid repeated lookups per form init
            account_cache = getattr(user, '_expense_form_account_cache', None)
            if account_cache and account_cache.get('tier') == active_tier:
                accounts_qs = account_cache.get('queryset')
                account_map = account_cache.get('account_map', {})
            else:
                accounts_qs = open_accounts(user).order_by('created_at', 'id')
                loaded = list(accounts_qs)        # one query: the open ones, the lookup map and the default come from it

                account_map = {acc.id: acc for acc in loaded}
                user._expense_form_account_cache = {
                    'tier': active_tier,
                    'queryset': accounts_qs,
                    'account_map': account_map,
                }

            own = self.instance.account if self.instance.pk and self.instance.account_id else None
            if own and own.is_active and own.id not in account_map:     # (locked by the plan since: this expense keeps it)
                accounts_qs = open_accounts(user, keep=[own.id]).order_by('created_at', 'id')
                account_map = {**account_map, own.id: own}

            existing_field = self.fields['account']
            account_widget = AccountSelect(attrs=dict(existing_field.widget.attrs))
            self.fields['account'] = CachedModelChoiceField(
                queryset=accounts_qs,
                object_cache=account_map,
                required=existing_field.required,
                error_messages=existing_field.error_messages,
                label=existing_field.label,
                help_text=existing_field.help_text,
                widget=account_widget,
            )

            # Start on the account they last paid from, else the one they use most, else Cash (see form_defaults).
            # Worked out from the accounts already loaded, and only when the form is drawn (not on a POST).
            if not self.is_bound:
                found_default = default_account(
                    list(account_map.values()), Expense.objects.filter(user=user, is_deleted=False).order_by('-date', '-id'), 'account_id')
                if found_default:
                    self.fields['account'].initial = found_default.id
        else:
            self.fields['category'].widget = forms.TextInput(attrs={'class': 'form-control'})
            self.fields['account'].queryset = Account.objects.none()
        lock_form(self, ('account',), ('amount', 'currency', 'date'))

    def clean_category(self):
        category = self.cleaned_data.get('category')
        if category:
            category = category.strip()
            allowed = getattr(self, '_allowed_categories', None)
            unchanged = bool(self.instance.pk and category == (self.instance.category or '').strip())
            # A category must be one of the user's own. An existing expense may keep a category
            # that has since been deleted (or that their plan no longer unlocks) until it is changed.
            if allowed is not None and not unchanged and category not in allowed:
                raise forms.ValidationError(_('Choose one of your categories.'))
        return category

    def clean_amount(self):
        amount = self.cleaned_data.get('amount')
        if amount is not None and amount <= 0:
            raise forms.ValidationError(_('Amount must be greater than zero.'))
        return amount

    def clean_date(self):
        value = self.cleaned_data.get('date')
        # One day of slack so users ahead of the server's timezone can still log "today".
        if value and value > timezone.localdate() + timedelta(days=1):
            raise forms.ValidationError(_('Expense date cannot be in the future.'))
        was = self.instance.date if self.instance.pk else None
        if value and was and (value.year, value.month) != (was.year, was.month) and not self.instance.user.profile.can_add_expense(value):
            raise forms.ValidationError(_("Your plan's expenses for that month are used up. Upgrade to add more."))
        return value

    def clean(self):
        cleaned = super().clean()
        self._check_not_below_refunds(cleaned)
        self._check_payment_method(cleaned)
        return cleaned

    @property
    def payment_rules(self):
        return PAYMENT_METHODS_FOR_ACCOUNT

    def _check_payment_method(self, cleaned):
        """When an edit changes the account or the payment method, the two have to go together. An expense that never
        matched can still have the rest of it edited."""
        account, method = cleaned.get('account'), cleaned.get('payment_method')
        if not self.instance.pk or not account or not method or not {'account', 'payment_method'} & set(self.changed_data):
            return
        allowed = PAYMENT_METHODS_FOR_ACCOUNT.get(account.account_type)
        if allowed and method not in allowed:
            label = dict(self.fields['payment_method'].choices).get(method, method)
            self.add_error('payment_method', _('%(method)s does not go with %(account)s. Choose another payment method or account.')
                           % {'account': account.name, 'method': label})

    def _check_not_below_refunds(self, cleaned):
        """An expense that has had money paid back cannot be edited to cost less than what came back."""
        refunded = getattr(self.instance, 'refunded_base', None)
        amount, currency = cleaned.get('amount'), cleaned.get('currency')
        if not self.instance.pk or not refunded or amount is None or not currency:
            return
        base = self.instance.user.profile.currency
        cost = amount if currency == base else (amount * get_exchange_rate(currency, base)).quantize(Decimal('0.01'))
        if cost < refunded:
            self.add_error('amount', _('This expense has %(refunded)s paid back against it, so its cost cannot be '
                                       'less than that. Change or remove the refund first.') % {'refunded': f'{base}{refunded:,.2f}'})

class IncomeForm(AccountRequiredMixin, SearchableSelectFormMixin, forms.ModelForm):
    class Meta:
        model = Income
        fields = ['date', 'amount', 'currency', 'account', 'source_type', 'refund_for_capital_event',
                  'refund_for_expense', 'description', 'client_dedup_key']
        widgets = {
            'date': DateChipInput(),
            'amount': PrimaryMoneyInput(attrs={'class': 'form-control', 'step': '0.01', 'data-money-keep-col': ''}),
            'currency': forms.Select(attrs={'class': 'form-select'}),
            'account': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'source_type': ChipSelect(icons=INCOME_SOURCE_ICONS, primary=('Salary', 'Freelance / Consulting', 'Business', 'Other')),
            # (both links are chosen with the one search box on the page, which fills these in)
            'refund_for_capital_event': forms.HiddenInput(),
            'refund_for_expense': forms.HiddenInput(),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 1, 'placeholder': _('e.g. Salary from company, Freelance project details')}),
            'client_dedup_key': forms.HiddenInput(),
        }
    
    add_to_recurring = forms.BooleanField(required=False, label=_("Make this a recurring income"))
    frequency = forms.ChoiceField(
        choices=RecurringTransaction.FREQUENCY_CHOICES,
        required=False,
        label=_("Frequency"),
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    
    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        # Remember the saved source type so an auto-derived `source` can follow an edit.
        self._original_source_type = self.instance.source_type if self.instance.pk else None

        if not self.is_bound and not self.instance.pk:
            self.fields['client_dedup_key'].initial = str(uuid.uuid4())
        self.fields['date'].initial = timezone.localdate
        self.fields['source_type'].required = True
        self.fields['source_type'].label = _("Source Type")
        self.fields['description'].required = False
        self.fields['description'].label = _("Description")
        # Which of the user's own capital events this money pays back (only for "Refund / Reimbursement"). Chosen with the
        # page's search box, which fills in this hidden field; the queryset is what makes it the user's own, live events.
        refund_field = self.fields['refund_for_capital_event']
        refund_field.required = False
        # (a gift you received was never spent, so there is nothing to pay back against it)
        refund_field.queryset = (CapitalEvent.objects.filter(user=self.user, is_deleted=False)
                                 .exclude(subtype__in=CAPITAL_INFLOW_SUBTYPES)
                                 if self.user else CapitalEvent.objects.none())
        # ...or one of their own expenses (a repaid group dinner), found with the search box. Own, not deleted.
        expense_field = self.fields['refund_for_expense']
        expense_field.required = False
        expense_field.queryset = (Expense.objects.filter(user=self.user, is_deleted=False)
                                  if self.user else Expense.objects.none())
        if self.user:
            self.fields['currency'].initial = self.user.profile.currency
            
            # The accounts the plan leaves open; an entry being edited keeps the one it has
            self.fields['account'].queryset = open_accounts(self.user, keep=[self.instance.account_id]).order_by('created_at', 'id')

            if not self.instance.pk and not self.is_bound:
                found = default_account(
                    self.fields['account'].queryset, Income.objects.filter(user=self.user).order_by('-date', '-id'), 'account_id')
                if found:
                    self.fields['account'].initial = found
        else:
            self.fields['account'].queryset = Account.objects.none()
        lock_form(self, ('account',), ('amount', 'currency', 'date'))
        
    def clean_refund_for_capital_event(self):
        event = self.cleaned_data.get('refund_for_capital_event')
        # A page or client that does not send the field leaves an existing link alone.
        if 'refund_for_capital_event' not in self.data and self.instance.pk:
            return self.instance.refund_for_capital_event
        return event

    def clean_refund_for_expense(self):
        expense = self.cleaned_data.get('refund_for_expense')
        # A page or client that does not send the field leaves an existing link alone.
        if 'refund_for_expense' not in self.data and self.instance.pk:
            return self.instance.refund_for_expense
        return expense

    @property
    def refund_choice(self):
        """What this refund is linked to, as the picker shows it: a row for the expense or the capital event (or None
        when it is not linked to either)."""
        from .refund_targets import event_row, expense_row

        if not self.user:
            return None

        def current(field, attr):
            if self.is_bound:
                return self.data.get(field)
            return self.initial.get(field) or (getattr(self.instance, attr) if self.instance.pk else None)

        expense_id = current('refund_for_expense', 'refund_for_expense_id')
        if expense_id:
            expense = Expense.objects.filter(pk=expense_id, user=self.user, is_deleted=False).select_related('user__profile').first()
            if expense is not None:
                return expense_row(expense)
        event_id = current('refund_for_capital_event', 'refund_for_capital_event_id')
        if event_id:
            event = (CapitalEvent.objects.filter(pk=event_id, user=self.user, is_deleted=False)
                     .exclude(subtype__in=CAPITAL_INFLOW_SUBTYPES).select_related('user__profile').first())
            if event is not None:
                return event_row(event)
        return None

    def clean_amount(self):
        amount = self.cleaned_data.get('amount')
        if amount is not None and amount <= 0:
            raise forms.ValidationError(_('Amount must be greater than zero.'))
        return amount

    def clean_date(self):
        value = self.cleaned_data.get('date')
        # One day of slack so users ahead of the server's timezone can still log "today".
        if value and value > timezone.localdate() + timedelta(days=1):
            raise forms.ValidationError(_('Income date cannot be in the future.'))
        return value

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('add_to_recurring') and not cleaned.get('frequency'):
            self.add_error('frequency', _('Choose how often this income repeats.'))
        # Only a refund can pay back a capital event or an expense: any other type drops the links rather than hiding them.
        if cleaned.get('source_type') != 'Refund / Reimbursement':
            cleaned['refund_for_capital_event'] = None
            cleaned['refund_for_expense'] = None
        if cleaned.get('refund_for_capital_event') and cleaned.get('refund_for_expense'):
            self.add_error('refund_for_expense', _('A refund pays back either a big purchase or an expense, not both.'))
        self._check_refund_not_above_expense(cleaned)
        return cleaned

    def _refund_in_base(self, cleaned):
        """This entry's amount in the user's own currency, at the rate saving will apply (None if it cannot be told)."""
        amount, currency = cleaned.get('amount'), cleaned.get('currency')
        if amount is None or not currency or not self.user:
            return None
        base = self.user.profile.currency
        if currency == base:
            return amount
        return (amount * get_exchange_rate(currency, base)).quantize(Decimal('0.01'))

    def _check_refund_not_above_expense(self, cleaned):
        """The refunds against one expense, or against one capital event, cannot add up to more than it cost."""
        expense, event = cleaned.get('refund_for_expense'), cleaned.get('refund_for_capital_event')
        target = expense or event
        if not target:
            return
        mine = self._refund_in_base(cleaned)
        if mine is None:
            return
        linked = (Income.objects.filter(refund_for_expense=expense, is_deleted=False) if expense
                  else Income.objects.filter(refund_for_capital_event=event, is_deleted=False))
        others = linked.exclude(pk=self.instance.pk).aggregate(t=Sum('base_amount'))['t'] or Decimal('0')
        cost = target.base_amount
        if others + mine > cost:
            left = max(cost - others, Decimal('0'))
            left_text = f'{self.user.profile.currency}{left:,.2f}'
            if expense:
                self.add_error('amount', _('Refunds cannot add up to more than the expense cost. At most %(left)s can still be '
                                           'refunded against it.') % {'left': left_text})
            else:
                self.add_error('amount', _('Refunds cannot add up to more than the big purchase cost. At most %(left)s can '
                                           'still be refunded against it.') % {'left': left_text})

    def _post_clean(self):
        super()._post_clean()
        # The form has no "source" field: it mirrors the source type. When the source type is
        # edited, keep an auto-derived source in step (custom sources, e.g. from schedules, stay).
        original = self._original_source_type
        new_type = self.cleaned_data.get('source_type')
        if original and new_type and new_type != original and self.instance.source in ('', original):
            self.instance.source = new_type

class RecurringTransactionForm(SearchableSelectFormMixin, forms.ModelForm):
    # JSON built by the page: which funds a recurring transfer into an investment account buys, and how much
    # of each instalment goes to each. Left out of the POST altogether = keep the current split.
    fund_splits = forms.CharField(required=False, widget=forms.HiddenInput())
    create_historical_entries = forms.BooleanField(
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        help_text=_('If start date is in the past, create past due entries immediately.')
    )

    class Meta:
        model = RecurringTransaction
        fields = ['transaction_type', 'amount', 'currency', 'account', 'category', 'source',
                  'loan', 'physical_asset',
                  'from_account', 'to_account',
                  'frequency', 'start_date', 'end_date', 'is_last_day_of_month', 'is_last_working_day',
                  'description', 'is_active', 'payment_method',
                  'capital_subtype', 'exclude_from_averages', 'exclude_from_budget', 'include_in_net_worth']
        widgets = {
            'transaction_type': ChipSelect({'onchange': 'toggleFields()'}, icons=RECURRING_TYPE_ICONS),
            'amount': PrimaryMoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'currency': forms.Select(attrs={'class': 'form-select'}),
            'account': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'loan': forms.Select(attrs={'class': 'form-select'}),
            'physical_asset': forms.Select(attrs={'class': 'form-select'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'source': forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('e.g. Salary, Rent')}),
            'from_account': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'to_account': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'frequency': ChipSelect({'onchange': 'toggleMonthlyOptions()'}, primary=('WEEKLY', 'MONTHLY', 'QUARTERLY', 'YEARLY')),
            'start_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'end_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'is_last_day_of_month': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'is_last_working_day': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'payment_method': ChipSelect(icons=PAYMENT_METHOD_ICONS),
            'capital_subtype': forms.Select(attrs={'class': 'form-select'}),
            'exclude_from_averages': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'exclude_from_budget': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'include_in_net_worth': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        user = self.user

        allowed_types = [
            ('EXPENSE', _('Expense')),
            ('INCOME', _('Income')),
            ('TRANSFER', _('Transfer')),
            ('LOAN', _('Loan Repayment')),
            ('CAPITAL', _('Big purchase')),
            ('INSURANCE_PREMIUM', _('Insurance Premium')),
        ]
        self.fields['transaction_type'].choices = allowed_types
        if self.instance and self.instance.pk and self.instance.transaction_type in ('LOAN', 'INSURANCE_PREMIUM'):
            self.fields['transaction_type'].disabled = True

        # (an investment loss is made by selling a fund, never chosen by hand)
        self.fields['capital_subtype'].choices = [('', '---------')] + [c for c in CapitalEvent.SUBTYPE_CHOICES if c[0] != 'investment_loss']
        self.fields['capital_subtype'].required = False

        from .account_types import holdings_codes
        # {account id: [{'id', 'name'}]} for the accounts that take funds: what the split rows can pick from
        self.fund_data = {}
        self.split_rows = None
        if user:
            for acct_id in (Account.objects.filter(user=user, is_active=True, account_type__in=holdings_codes())
                            .values_list('id', flat=True)):
                self.fund_data[str(acct_id)] = []
            for h in (Holding.objects.filter(account__user=user, is_active=True, account__is_active=True,
                                             account__account_type__in=holdings_codes())
                      .exclude(scheme_code__isnull=True).exclude(scheme_code='').order_by('instrument_name')):
                self.fund_data.setdefault(str(h.account_id), []).append({'id': h.pk, 'name': h.instrument_name})
        self.fields['fund_splits'].initial = self._initial_splits_json()

        if user:
            self.fields['currency'].initial = user.profile.currency
            
            # The accounts the plan leaves open; an entry being edited keeps the one it has
            accounts_qs = open_accounts(user, keep=[self.instance.account_id, self.instance.from_account_id, self.instance.to_account_id]).order_by('created_at', 'id')

            self.fields['account'].queryset = accounts_qs
            self.fields['from_account'].queryset = accounts_qs
            self.fields['to_account'].queryset = accounts_qs
            if not self.is_bound and not self.instance.pk:
                # A new schedule starts on what the last one used, else the account they use most
                usual = default_account(accounts_qs, RecurringTransaction.objects.filter(user=user, account__isnull=False).order_by('-created_at', '-id'), 'account_id',
                                         cash=False)
                if usual:
                    self.fields['account'].initial = usual
            self.fields['loan'].queryset = open_loans(user, keep=[self.instance.loan_id]).order_by('-created_at')
            self.fields['physical_asset'].queryset = (
                PhysicalAsset.objects.filter(user=user, is_active=True, asset_class='INSURANCE')
                .exclude(linked_accounts__is_active=False)
                .prefetch_related('linked_accounts')
                .order_by('name')
            )
        else:
            self.fields['account'].queryset = Account.objects.none()
            self.fields['from_account'].queryset = Account.objects.none()
            self.fields['to_account'].queryset = Account.objects.none()
            self.fields['loan'].queryset = Loan.objects.none()
            self.fields['physical_asset'].queryset = PhysicalAsset.objects.none()
        
        # Category field as Select for Expenses
        if user:
            categories = Category.objects.filter(user=user).order_by('id')
            
            # Enforce Tier Limits
            profile = user.profile
            limit = get_limit(profile.active_tier, 'budget_categories')
            if limit != -1:
                categories = categories[:limit]

            self._allowed_category_names = [cat.name for cat in categories]
            category_choices = [('', '---------')] + [(name, name) for name in self._allowed_category_names]
            self.fields['category'].widget = forms.Select(choices=category_choices, attrs={'class': 'form-select'})
        else:
            self.fields['category'].widget = forms.TextInput(attrs={'class': 'form-control'})
        
        self.fields['source'].widget = forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('e.g. Salary (For Income only)')})
        
        # Ensure fields are optional at form level since we handle them in clean()
        self.fields['category'].required = False
        self.fields['source'].required = False
        self.fields['from_account'].required = False
        self.fields['to_account'].required = False
        self.fields['loan'].required = False
        self.fields['physical_asset'].required = False
        self.fields['payment_method'].required = False

    def clean_category(self):
        category = (self.cleaned_data.get('category') or '').strip()
        allowed = getattr(self, '_allowed_category_names', None)
        if category and allowed is not None and category not in allowed:
            # A schedule keeps a category that was renamed/deleted since, but a new value must be one
            # of the user's own categories (the select is only a hint; any text could be posted).
            if not (self.instance.pk and category == (self.instance.category or '')):
                raise forms.ValidationError(_('Select one of your categories.'))
        return category

    def clean(self):
        cleaned_data = super().clean()
        if not cleaned_data.get('payment_method'):
            cleaned_data['payment_method'] = 'Cash'
        if self.instance and self.instance.pk and self.instance.transaction_type in ('LOAN', 'INSURANCE_PREMIUM'):
            cleaned_data['transaction_type'] = self.instance.transaction_type
        transaction_type = cleaned_data.get('transaction_type')
        category = cleaned_data.get('category')
        source = cleaned_data.get('source')
        loan = cleaned_data.get('loan')
        physical_asset = cleaned_data.get('physical_asset')

        if transaction_type == 'EXPENSE' and not category:
            self.add_error('category', _('Category is required for expenses.'))
        
        if transaction_type == 'INCOME' and not source:
            self.add_error('source', _('Source is required for income.'))

        if transaction_type == 'TRANSFER':
            from_account = cleaned_data.get('from_account')
            to_account = cleaned_data.get('to_account')
            if not from_account:
                self.add_error('from_account', _('From account is required for transfers.'))
            if not to_account:
                self.add_error('to_account', _('To account is required for transfers.'))
            if from_account and to_account and from_account == to_account:
                self.add_error('to_account', _('Source and destination accounts must be different.'))
            for end, refusal in LOAN_ENDS:
                account = cleaned_data.get(end)
                if is_a_loans_account(account) and not (self.instance.pk and getattr(self.instance, f'{end}_id') == account.pk):
                    self.add_error(end, refusal(account))

        self._clean_splits(cleaned_data, transaction_type)

        user = getattr(self, 'user', None) or (self.instance.user if self.instance else None)
        if user and cleaned_data.get('is_active', False):
            # (an old schedule's own account is still in the list, so the form can say why it has to change)
            used = ('from_account', 'to_account') if transaction_type == 'TRANSFER' else ('account',)
            for name in used:
                if cleaned_data.get(name) and user.profile.is_account_locked(cleaned_data[name]):
                    self.add_error(name, _('%(account)s is locked on your plan. Choose another account, or upgrade.') % {'account': cleaned_data[name].name})

        if transaction_type == 'LOAN':
            account = cleaned_data.get('account')
            if not loan:
                self.add_error('loan', _('Loan is required for recurring loan repayments.'))
            if not account:
                self.add_error('account', _('Account is required for recurring loan repayments.'))

        if transaction_type == 'INSURANCE_PREMIUM':
            account = cleaned_data.get('account')
            if not account:
                self.add_error('account', _('Payment account is required.'))

        if (
            transaction_type in ('EXPENSE', 'INCOME', 'CAPITAL')
            and not cleaned_data.get('account')
            and not (self.instance.pk and self.instance.account_id is None)
        ):
            self.add_error('account', _('Select an account so your balances stay accurate.'))

        if transaction_type == 'CAPITAL':
            capital_subtype = cleaned_data.get('capital_subtype')
            if not capital_subtype:
                self.add_error('capital_subtype', _('Subtype is required for big purchases.'))

        amount = cleaned_data.get('amount')
        if amount is not None and amount <= 0:
            self.add_error('amount', _('Amount must be greater than zero.'))

        start_date = cleaned_data.get('start_date')
        end_date = cleaned_data.get('end_date')
        if start_date:
            today_year = timezone.localdate().year
            if start_date.year < 2000 or start_date.year > (today_year + 50):
                self.add_error('start_date', _('Start date must be between year 2000 and 50 years into the future.'))
        if start_date and end_date and end_date < start_date:
            self.add_error('end_date', _('End date must be after or equal to start date.'))
        if (start_date and getattr(self, 'split_rows', None) and start_date < timezone.localdate()
                and (not self.instance.pk or self.instance.start_date != start_date)):
            # a SIP that buys funds would back-date purchases at NAVs nobody confirmed
            self.add_error('start_date', _('A SIP that buys funds cannot start in the past. Start it today or later. To record units you already hold, use Add investment on the Investments page and enter your units and average NAV.'))

        user = getattr(self, 'user', None) or (self.instance.user if self.instance else None)
        is_active = cleaned_data.get('is_active', False)
        if user and is_active and transaction_type:
            amount = cleaned_data.get('amount')
            currency = cleaned_data.get('currency')
            description = cleaned_data.get('description', '')
            frequency = cleaned_data.get('frequency')
            
            qs = RecurringTransaction.objects.filter(
                user=user,
                transaction_type=transaction_type,
                amount=amount,
                currency=currency,
                description=description,
                frequency=frequency,
                start_date=start_date,
                is_active=True
            )  # exactly the fields of the database rule 'unique_recurring_transaction'
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                self.add_error(None, _('An active recurring transaction with these exact details already exists.'))

        return cleaned_data

    def _initial_splits_json(self):
        import json
        if not (self.instance and self.instance.pk):
            return ''
        rows = [{'holding_id': sp.holding_id, 'amount': str(sp.amount)} for sp in self.instance.fund_splits.all()]
        return json.dumps(rows) if rows else ''

    def _clean_splits(self, cleaned_data, transaction_type):
        """A recurring transfer into an investment account may buy funds each time (a SIP split)."""
        from .holdings_service import HoldingError, parse_fund_splits

        self.split_rows = None
        existing = self.instance.fund_splits.all() if self.instance and self.instance.pk else []
        if transaction_type != 'TRANSFER':
            self.split_rows = []                      # other types carry no funds
            return
        amount = cleaned_data.get('amount')
        if 'fund_splits' not in self.data:            # the page did not send it: keep what is there
            if existing and amount is not None and sum(sp.amount for sp in existing) > amount:
                self.add_error('amount', _('The funds assigned to this transfer add up to more than this amount. Reduce them first.'))
            return
        from_account, to_account = cleaned_data.get('from_account'), cleaned_data.get('to_account')
        if amount is None or not from_account or not to_account:
            return                                    # the transfer's own errors are already reported
        try:
            self.split_rows = parse_fund_splits(
                cleaned_data.get('fund_splits'), user=self.user, from_account=from_account, to_account=to_account,
                amount=amount, recurring=self.instance if self.instance.pk else None)
        except HoldingError as exc:
            self.add_error('fund_splits', str(exc))

    def save(self, commit=True):
        instance = super().save(commit=False)
        create_historical = self.cleaned_data.get('create_historical_entries', False)
        today = timezone.localdate()
        if instance.pk:
            try:
                old_obj = RecurringTransaction.objects.get(pk=instance.pk)
                schedule_moved = old_obj.start_date != instance.start_date or old_obj.frequency != instance.frequency
                resumed = instance.is_active and not old_obj.is_active
                if schedule_moved or resumed:
                    # The schedule moved or was paused and is now resumed: restart from its next
                    # upcoming date, and only post the past again when the user asks for it.
                    if create_historical or instance.start_date >= today:
                        instance.last_processed_date = None
                    else:
                        instance.last_processed_date = RecurringService.last_due_before_today(
                            instance.start_date, instance.frequency,
                            instance.is_last_day_of_month, instance.is_last_working_day)
            except RecurringTransaction.DoesNotExist:
                pass
        else:
            if instance.start_date >= today or create_historical:
                instance.last_processed_date = None
            else:
                instance.last_processed_date = RecurringService.last_due_before_today(
                    instance.start_date, instance.frequency,
                    instance.is_last_day_of_month, instance.is_last_working_day)

        if commit:
            instance.save()
            self.save_m2m()
            if self.split_rows is not None:
                from .holdings_service import apply_fund_splits
                apply_fund_splits(instance, self.split_rows)
            if create_historical and instance.user:
                from .views.mixins import process_user_recurring_transactions
                process_user_recurring_transactions(instance.user, force=True)
        return instance

class ProfileUpdateForm(SearchableSelectFormMixin, forms.ModelForm):
    SALARY_DATE_CHOICES = [(i, str(i)) for i in range(1, 32)]
    
    auth_email = forms.EmailField(required=True, label=_('Email Address'))
    first_name = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    last_name = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    daily_reminder = forms.BooleanField(required=False, label=_('Daily Expense Reminder'), widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}))
    reminder_amounts = forms.BooleanField(required=False, label=_('Show amounts in the reminder'), widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}))
    salary_date = forms.ChoiceField(
        choices=SALARY_DATE_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
        label=_('Salary Date'),
        required=True
    )
    count_loan_payments_as_spending = forms.BooleanField(
        required=False, label=_('Count all loan payments as spending'),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}),
        help_text=_('Off: only the interest part of an EMI counts as spending, because the rest repays borrowed money and raises your net worth. '
                    'On: the whole EMI, and loan prepayments and down payments, count as spending, so your savings are what is left after every loan payment.'))

    # `animations_shown` comes with the switch: a post without it leaves the choice as it is.
    animations_shown = forms.CharField(required=False)
    wallet_animations = forms.BooleanField(
        required=False, label=_('Wallet animations'), help_text=_('On your phone, a small wallet celebrates when you add or move money.'),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}))

    # The alerts card (expenses/alerts.py). `alerts_shown` comes with it: a post without it leaves these choices as they are.
    alerts_shown = forms.CharField(required=False)
    alert_bills = forms.BooleanField(required=False, label=_('Bills and EMIs'), help_text=_('Payments coming up, and an account that is short for them.'))
    alert_cards = forms.BooleanField(required=False, label=_('Cards'), help_text=_('Before a bill is due, with what you owe.'))
    alert_budgets = forms.BooleanField(required=False, label=_('Budgets'), help_text=_('When one is about to run out.'))
    alert_checks = forms.BooleanField(required=False, label=_('Things to check'), help_text=_('A price that went up, or an entry added twice.'))
    alert_savings = forms.BooleanField(required=False, label=_('Deposits and goals'), help_text=_('Before a deposit matures, and when a goal moves.'))
    alert_tips = forms.BooleanField(required=False, label=_('Greetings and reviews'), help_text=_('Festivals, the new year, and a monthly look at your money.'))
    alert_push = forms.BooleanField(required=False, label=_('Send alerts to my phone'), help_text=_('At most one a day, never at night.'))
    alert_amounts = forms.BooleanField(required=False, label=_('Show names and amounts'), help_text=_('Off keeps them away from your lock screen.'))

    # Left out of a post that does not carry it (an older page, a test): the choice then stays as it is.
    dashboard_view = forms.ChoiceField(choices=UserProfile.DASHBOARD_VIEW_CHOICES, required=False, label=_('Dashboard'),
                                       widget=forms.RadioSelect)

    class Meta:
        model = User
        fields = ['first_name', 'last_name']
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['auth_email'].initial = self.instance.email
        self.fields['daily_reminder'].initial = self.instance.profile.daily_reminder
        self.fields['reminder_amounts'].initial = self.instance.profile.reminder_amounts
        self.fields['count_loan_payments_as_spending'].initial = self.instance.profile.count_loan_payments_as_spending
        self.fields['wallet_animations'].initial = self.instance.profile.wallet_animations
        self.fields['dashboard_view'].initial = self.instance.profile.dashboard_view
        self.fields['salary_date'].initial = self.instance.profile.salary_date
        self.fields['auth_email'].widget.attrs.update({'class': 'form-control'})
        from . import alerts
        for key, on in alerts.prefs(self.instance.profile).items():
            self.fields[f'alert_{key}'].initial = on
            self.fields[f'alert_{key}'].widget.attrs.update({'class': 'form-check-input', 'role': 'switch'})
        # The page is made of cards with the Insights form among them, so these fields belong to the profile form by id.
        for field in self.fields.values():
            field.widget.attrs['form'] = 'profile-form'

        # Check if user has social account
        has_social = SocialAccount.objects.filter(user=self.instance).exists() if self.instance.pk else False

        if has_social:
            self.fields['auth_email'].disabled = True
            self.fields['auth_email'].widget.attrs['disabled'] = 'disabled'
            self.fields['auth_email'].widget.attrs['readonly'] = 'readonly'
            self.fields['auth_email'].widget.attrs['class'] = 'form-control bg-light'
            self.fields['auth_email'].required = False
            self.fields['auth_email'].help_text = _("Managed by social login. Email address cannot be changed.")

    def clean_auth_email(self):
        email = self.cleaned_data.get('auth_email')
        
        # If the email hasn't changed, allow it (even if duplicates exist in DB)
        if email and email.lower() == (self.instance.email or '').lower():
            return email

        from allauth.account.models import EmailAddress
        taken = (
            User.objects.filter(email__iexact=email).exclude(id=self.instance.id).exists()
            or EmailAddress.objects.filter(email__iexact=email).exclude(user_id=self.instance.id).exists()
        )
        if taken:
            raise forms.ValidationError(_("Email already assigned to another account."))
        return email

    @property
    def alert_kinds(self):
        return [self[f'alert_{key}'] for key in ('bills', 'cards', 'budgets', 'checks', 'savings', 'tips')]

    @property
    def alert_phone(self):
        return [self['alert_push'], self['alert_amounts']]

    @property
    def requested_email(self):
        """The new address the user typed, or None when the email is unchanged (or managed by social login)."""
        email = self.cleaned_data.get('auth_email')
        if not email or self.fields['auth_email'].disabled:
            return None
        return None if email.lower() == (self.instance.email or '').lower() else email

    def save(self, commit=True):
        # The sign-in email is NOT changed here: a typed address is unverified, so the view asks allauth to
        # send it a confirmation link and the account switches only when that link is used.
        user = super().save(commit=False)
        if commit:
            user.save()
            profile = user.profile
            profile.daily_reminder = self.cleaned_data['daily_reminder']
            profile.reminder_amounts = self.cleaned_data['reminder_amounts']
            if self.cleaned_data.get('animations_shown'):
                profile.wallet_animations = self.cleaned_data['wallet_animations']
            if self.cleaned_data.get('alerts_shown'):
                from . import alerts
                profile.alert_prefs = {key: self.cleaned_data[f'alert_{key}'] for key in alerts.DEFAULT_PREFS}
            profile.salary_date = int(self.cleaned_data['salary_date'])
            profile.count_loan_payments_as_spending = self.cleaned_data['count_loan_payments_as_spending']
            chosen = self.cleaned_data.get('dashboard_view')
            if chosen:
                if chosen == UserProfile.DETAILED_DASHBOARD and profile.dashboard_view != chosen:
                    from . import prompts
                    prompts.dismiss_simple_nudge(profile)          # switching to Detailed in Settings is their own choice: do not offer again
                profile.dashboard_view = chosen
            profile.save()
        return user

class LanguageUpdateForm(SearchableSelectFormMixin, forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = ['language']
        widgets = {
            'language': forms.Select(attrs={'class': 'form-select'}),
        }

    @property
    def language_codes(self):
        """The languages on offer, for a phone's list of them."""
        return [code for code, _name in self.fields['language'].choices if code]

class SalaryDateUpdateForm(SearchableSelectFormMixin, forms.ModelForm):
    SALARY_DATE_CHOICES = [(i, str(i)) for i in range(1, 32)]
    salary_date = forms.ChoiceField(
        choices=SALARY_DATE_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
        label=_('Salary Date'),
        help_text=_('Day of month when you receive salary (1-31)')
    )
    
    class Meta:
        model = UserProfile
        fields = ['salary_date']
        widgets = {
            'salary_date': forms.Select(attrs={'class': 'form-select'}),
        }

class CustomSignupForm(forms.Form):
    # Age confirmation is validated at signup only. It is deliberately not stored (no schema change).
    confirm_age = forms.BooleanField(
        required=True,
        label=_("I confirm that I am 18 years of age or older"),
        error_messages={'required': _("You must confirm that you are 18 years of age or older to create an account.")},
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )
    consent_email = forms.BooleanField(
        required=True,
        label=_("Email Address"),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )
    consent_transactions = forms.BooleanField(
        required=True,
        label=_("Financial Transactions"),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )
    consent_device = forms.BooleanField(
        required=True,
        label=_("Device and Browser Information"),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )

    def signup(self, request, user):
        from django.utils import timezone

        # The copy the user object already holds, not a second one fetched from the database: signing in saves the user, and
        # a signal then saves that held copy too (signals.handle_user_post_save), which would put consent back to "no"
        # and send a new person to the consent page to agree all over again.
        profile = getattr(user, 'profile', None) or UserProfile.objects.get_or_create(user=user)[0]
        profile.consent_granted = True
        profile.consent_timestamp = timezone.now()
        profile.consent_version = 'v1.0'
        profile.save()

        from finance_tracker.client_ip import client_ip

        from .models import ConsentEvent
        ConsentEvent.objects.create(
            user=user,
            action='GRANTED',
            purpose='Signup Data Collection',
            consent_version='v1.0',
            ip_address=client_ip(request) if request else None,
            user_agent=request.META.get('HTTP_USER_AGENT', '') if request else ''
        )

class ContactForm(forms.Form):
    name = forms.CharField(max_length=100, widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Your Name'}))
    email = forms.EmailField(widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'name@example.com'}))
    # Honeypot implementation in form
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={
        'style': 'position: absolute; left: -9999px; opacity: 0;',
        'tabindex': '-1',
        'autocomplete': 'off'
    }))
    subject = forms.CharField(max_length=200, widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'What is this about?'}))
    message = forms.CharField(max_length=5000, widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 5, 'placeholder': 'How can we help you?'}))

    def clean_subject(self):
        # Subject becomes an email header: collapse any line breaks
        return ' '.join(self.cleaned_data['subject'].split())

    def clean_name(self):
        return ' '.join(self.cleaned_data['name'].split())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        # Add reCAPTCHA field if keys are configured
        if getattr(settings, 'RECAPTCHA_PUBLIC_KEY', None) and getattr(settings, 'RECAPTCHA_PRIVATE_KEY', None):
            self.fields['captcha'] = ReCaptchaField(widget=ReCaptchaV3)


class SavingsGoalForm(SearchableSelectFormMixin, forms.ModelForm):
    class Meta:
        model = SavingsGoal
        fields = ['name', 'target_amount', 'currency', 'target_date', 'color']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('e.g. Dream Vacation')}),
            'target_amount': PrimaryMoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'currency': forms.Select(attrs={'class': 'form-select'}),
            'target_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'color': forms.Select(attrs={'class': 'form-select'}, choices=[
                ('primary', _('Blue')),
                ('success', _('Green')),
                ('danger', _('Red')),
                ('warning', _('Yellow')),
                ('info', _('Light Blue')),
            ]),
        }
        
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        if user:
            self.fields['currency'].initial = user.profile.currency

    def clean_name(self):
        return (self.cleaned_data.get('name') or '').strip()

    def clean_target_amount(self):
        amount = self.cleaned_data.get('target_amount')
        if amount is not None and amount <= 0:
            raise forms.ValidationError(_('Target amount must be greater than zero.'))
        return amount

    def clean_target_date(self):
        value = self.cleaned_data.get('target_date')
        unchanged = bool(self.instance.pk and value == self.instance.target_date)
        # A new goal needs a deadline that is still ahead; an existing goal may keep one that has passed.
        if value and value < timezone.localdate() and not unchanged:
            raise forms.ValidationError(_('Choose a target date that is today or later.'))
        return value

    def clean_currency(self):
        currency = self.cleaned_data.get('currency')
        if self.instance.pk and currency != self.instance.currency and self.instance.contributions.exists():
            # Every contribution was charged to its account using the goal's currency; changing it
            # afterwards would make deleting or editing those contributions refund the wrong amount.
            raise forms.ValidationError(_('The currency cannot be changed once money has been added to this goal.'))
        return currency

    GOAL_COLORS = ('primary', 'success', 'danger', 'warning', 'info')

    def clean_color(self):
        color = self.cleaned_data.get('color')
        # The value becomes a Bootstrap class suffix (bg-<color>), so only the offered themes are allowed
        if color not in self.GOAL_COLORS:
            if self.instance.pk and color == self.instance.color:
                return color
            raise forms.ValidationError(_('Choose one of the listed colours.'))
        return color

class GoalContributionForm(AccountRequiredMixin, SearchableSelectFormMixin, forms.ModelForm):
    class Meta:
        model = GoalContribution
        fields = ['account', 'amount', 'date']
        widgets = {
            'account': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'amount': MoneyInput(attrs={'class': 'form-control', 'step': '0.01', 'placeholder': _('Amount')}),
            'date': DateChipInput(),
        }
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        self.fields['date'].initial = timezone.localdate
        if user:
            # The accounts the plan leaves open; an entry being edited keeps the one it has
            self.fields['account'].queryset = open_accounts(user, keep=[self.instance.account_id]).order_by('created_at', 'id')
            if not self.instance.pk and not self.is_bound:
                last = default_account(self.fields['account'].queryset,
                                       GoalContribution.objects.filter(goal__user=user).order_by('-date', '-id'), 'account_id',
                                       cash=False)
                if last:
                    self.fields['account'].initial = last
        lock_form(self, ('account',), ('amount', 'date'))
        
    def clean_amount(self):
        amount = self.cleaned_data.get('amount')
        if amount is not None and amount <= 0:
            raise forms.ValidationError(_("Contribution amount must be greater than zero."))
        return amount

    def clean_date(self):
        value = self.cleaned_data.get('date')
        # A contribution is money that has already left the account. One day of slack so users ahead
        # of the server's timezone can still log "today".
        if value and value > timezone.localdate() + timedelta(days=1):
            raise forms.ValidationError(_('Contribution date cannot be in the future.'))
        return value
 
 
class CategoryForm(SearchableSelectFormMixin, forms.ModelForm):
    icon = forms.ChoiceField(label=_('Icon'), choices=BOOTSTRAP_ICONS, widget=forms.Select(attrs={'class': 'form-select'}), required=False)
 
    class Meta:
        model = Category
        fields = ['name', 'icon', 'limit']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('Category Name')}),
            'limit': MoneyInput(attrs={'class': 'form-control', 'step': '0.01', 'placeholder': '0.00'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The limit shown (and compared on save) is this month's effective limit, not the legacy column.
        if self.instance.pk and 'limit' in self.fields:
            from .budget_resolver import effective_limit
            from .budgets import has_limit
            from .budget_cycle import current_budget_month
            current = effective_limit(self.instance.user, self.instance, current_budget_month(self.instance.user, timezone.localdate()))
            current = current if has_limit(current) else None
            self.instance.limit = self.instance._orig_limit = current
            self.initial['limit'] = current

    def clean_name(self):
        name = self.cleaned_data.get('name', '').strip()
        if not name:
            raise forms.ValidationError(_('Category name is required.'))
        user = getattr(self.instance, 'user', None) or getattr(self, '_user', None)
        if user and Category.objects.filter(user=user, name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_('A category with this name already exists.'))
        return name

    def clean_limit(self):
        limit = self.cleaned_data.get('limit')
        if limit is None:
            return None
        if limit < 0:
            raise forms.ValidationError(_('The monthly limit cannot be negative. Leave it blank for no limit.'))
        limit = limit or None       # 0 means "no limit" everywhere else (budget page, filters, alerts)
        # A category locked by the plan can be renamed but its limit cannot be changed
        if self.instance.pk and limit != getattr(self.instance, '_orig_limit', limit):
            from .budget_resolver import plan_allowed_category_ids
            if self.instance.pk not in plan_allowed_category_ids(self.instance.user):
                raise forms.ValidationError(_('This category is locked on your plan, so its limit cannot be changed.'))
        return limit

class AccountForm(SearchableSelectFormMixin, forms.ModelForm):
    # Optional: Link to a Loan record (used for LOAN_OUTSTANDING strategy)
    linked_loan = forms.ModelChoiceField(
        queryset=Loan.objects.none(),
        required=False,
        label=_('Linked Loan'),
        help_text=_('For loan account types (Home Loan, Vehicle Loan, etc.) — link to a Loan record for outstanding balance calculation.'),
        widget=forms.Select(attrs={'class': 'form-select'}),
        empty_label=_('— No linked loan —'),
    )

    # Optional DEPOSIT accrual fields
    deposit_principal = forms.DecimalField(
        required=False,
        max_digits=15,
        decimal_places=2,
        label=_('Deposit Principal'),
        widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
    )
    deposit_rate = forms.DecimalField(
        required=False,
        max_digits=7,
        decimal_places=4,
        label=_('Annual Interest Rate (%)'),
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.0001'}),
    )
    deposit_start_date = forms.DateField(
        required=False,
        label=_('Deposit Start Date'),
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
    )
    deposit_compounding = forms.ChoiceField(
        choices=[('', '—')] + [
            ('SIMPLE', _('Simple Interest')),
            ('QUARTERLY', _('Quarterly Compounding')),
            ('MONTHLY', _('Monthly Compounding')),
            ('ANNUAL', _('Annual Compounding')),
        ],
        required=False,
        label=_('Compounding Frequency'),
        widget=ChipSelect(),
    )
    deposit_maturity_date = forms.DateField(
        required=False,
        label=_('Deposit Maturity Date'),
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
    )
    deposit_closed_date = forms.DateField(
        required=False,
        label=_('Deposit Closed Date'),
        help_text=_('Date when the deposit was closed or broken early. Interest stops accruing on this date.'),
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
    )
    record_maturity_income = forms.BooleanField(
        required=False,
        label=_("Record Interest Earned as Income ('Investment Returns')"),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        help_text=_("Automatically logs an Income transaction under 'Investment Returns' for the accrued interest earned."),
    )
    rd_installment_amount = forms.DecimalField(
        required=False,
        max_digits=15,
        decimal_places=2,
        label=_('RD Installment Amount'),
        widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
    )
    rd_installment_day = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=28,
        label=_('RD Installment Day of Month (1-28)'),
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '1', 'min': '1', 'max': '28'}),
    )
    credit_limit = forms.DecimalField(
        required=False,
        max_digits=15,
        decimal_places=2,
        label=_('Credit Limit'),
        widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
    )
    credit_card_billing_day = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=31,
        label=_('Credit Card Billing Day of Month (1-31)'),
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '1', 'min': '1', 'max': '31'}),
    )

    credit_card_due_day = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=31,
        label=_('Credit Card Payment Due Day of Month (1-31)'),
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '1', 'min': '1', 'max': '31'}),
    )

    # Inline PhysicalAsset creation fields (used for PHYSICAL_VALUATION & INSURANCE_SURRENDER strategies)
    create_new_asset = forms.ChoiceField(
        choices=[('CREATE_NEW', _('+ Create New Asset Inline')), ('SELECT', _('Select Existing Asset'))],
        initial='CREATE_NEW',
        required=False,
        label=_('Asset Source'),
        widget=forms.RadioSelect(attrs={'class': 'btn-check'}),
    )
    asset_name = forms.CharField(
        required=False,
        max_length=100,
        label=_('Physical Asset / Policy Name'),
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('e.g. Pune Apartment, Honda City, LIC Endowment')}),
    )
    acquisition_cost = forms.DecimalField(
        required=False,
        max_digits=15,
        decimal_places=2,
        label=_('Acquisition Cost / Purchase Price'),
        widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
    )
    acquisition_date = forms.DateField(
        required=False,
        label=_('Acquisition / Purchase Date'),
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
    )
    policy_number = forms.CharField(
        required=False,
        max_length=50,
        label=_('Policy Number'),
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    premium_amount = forms.DecimalField(
        required=False,
        max_digits=15,
        decimal_places=2,
        label=_('Premium Amount'),
        widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
    )
    premium_frequency = forms.ChoiceField(
        choices=[
            ('ANNUAL', _('Annual')),
            ('SEMI_ANNUAL', _('Semi-Annual')),
            ('QUARTERLY', _('Quarterly')),
            ('MONTHLY', _('Monthly')),
        ],
        initial='ANNUAL',
        required=False,
        label=_('Premium Frequency'),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    policy_start_date = forms.DateField(
        required=False,
        label=_('Policy Start Date'),
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
    )
    sum_assured = forms.DecimalField(
        required=False,
        max_digits=15,
        decimal_places=2,
        label=_('Sum Assured (Display Only)'),
        widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
    )

    premium_payment_account = forms.ModelChoiceField(
        queryset=Account.objects.none(),
        required=False,
        label=_('Premium Payment Account'),
        widget=forms.Select(attrs={'class': 'form-select searchable-select'}),
    )

    policy_type = forms.ChoiceField(
        choices=PhysicalAsset.POLICY_TYPE_SHORT_CHOICES,
        initial='SAVINGS',
        required=False,
        label=_('Policy Type'),
        widget=forms.Select(attrs={'class': 'form-select'}),
        help_text=_('Savings policies count the premiums paid as their value. Pure protection (term, health) '
                    'is worth nothing: premiums are a cost.'),
    )
    shares_limit = forms.BooleanField(
        required=False, label=_('Shares its limit with other cards'),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}))
    limit_cards = forms.ModelMultipleChoiceField(queryset=Account.objects.none(), required=False)

    create_historical_premiums = forms.BooleanField(
        required=False,
        label=_('Create past premium records'),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        help_text=_('When the policy start date is in the past, also record the premiums that fell due since then. '
                    'If off, only upcoming premiums are scheduled.'),
    )

    class Meta:
        model = Account
        fields = [
            'name', 'account_type', 'balance', 'currency', 'is_pinned', 'include_in_available_cash',
            'linked_loan', 'linked_physical_asset',
            'deposit_principal', 'deposit_rate', 'deposit_start_date', 'deposit_maturity_date', 'deposit_closed_date', 'deposit_compounding', 'deposit_payout', 'show_accrued_balance', 'record_maturity_income',
            'rd_installment_amount', 'rd_installment_day', 'credit_limit', 'credit_card_billing_day', 'credit_card_due_day',
            'create_new_asset', 'asset_name', 'acquisition_cost', 'acquisition_date',
            'policy_number', 'premium_amount', 'premium_frequency', 'policy_start_date', 'sum_assured',
            'premium_payment_account', 'create_historical_premiums', 'policy_type',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('Account Name (e.g. HDFC Bank)')}),
            'account_type': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'balance': PrimaryMoneyInput(attrs={'class': 'form-control', 'step': '0.01', 'data-money-keep-col': ''}),
            'currency': forms.Select(attrs={'class': 'form-select'}),
            'is_pinned': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'include_in_available_cash': forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}),
            'linked_physical_asset': forms.Select(attrs={'class': 'form-select'}),
            'show_accrued_balance': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'record_maturity_income': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'deposit_payout': ChipSelect(blank=True),
            'credit_limit': MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'credit_card_billing_day': forms.NumberInput(attrs={'class': 'form-control', 'step': '1', 'min': '1', 'max': '31'}),
            'credit_card_due_day': forms.NumberInput(attrs={'class': 'form-control', 'step': '1', 'min': '1', 'max': '31'}),
        }

    @staticmethod
    def _is_owed(account_type):
        """Cards, pay later and overdrafts: the form asks what is owed, and the account holds it below zero."""
        from .account_types import STRATEGY, strategy_for
        return strategy_for(account_type) == STRATEGY.REVOLVING_CREDIT

    @property
    def owed_types_json(self):
        import json

        from .account_types import ACCOUNT_TYPE_META
        return json.dumps([code for code in ACCOUNT_TYPE_META if self._is_owed(code)])

    @property
    def asks_what_is_owed(self):
        return self._is_owed(self['account_type'].value() or '')

    @property
    def available_cash_types_json(self):
        import json

        from .account_types import available_cash_codes
        return json.dumps(sorted(available_cash_codes()))

    @property
    def fields_by_type_json(self):
        import json

        from .account_types import ACCOUNT_TYPE_META, get_fields_for_account_type
        mapping = {code: get_fields_for_account_type(code) for code in ACCOUNT_TYPE_META}
        return json.dumps(mapping)

    def _hide_legacy_account_types(self):
        """Offer the "(legacy)" types only to an account that already has one.

        New accounts, and accounts already on a current type, see the current types alone. Only the dropdown
        changes: the field still accepts the legacy codes, so an old open tab or app build that posts one
        keeps working, and existing rows keep validating and saving.
        """
        from .account_types import ACCOUNT_TYPES
        legacy_codes = {code for group, choices in ACCOUNT_TYPES if group == 'Legacy' for code, _label in choices}
        current = self.instance.account_type if self.instance and self.instance.pk else None
        if current in legacy_codes - {'CREDIT_CARD'}:
            return
        self.fields['account_type'].widget.choices = [entry for entry in ACCOUNT_TYPES if entry[0] != 'Legacy']

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        self._hide_legacy_account_types()
        self.fields['deposit_payout'].choices = [('', _('At maturity (added to the deposit)'))] + list(Account.PAYOUT_CHOICES)
        self.fields['deposit_payout'].label = _('Interest paid')
        if self.user:
            self.fields['currency'].initial = self.user.profile.currency
            self.fields['linked_loan'].queryset = open_loans(self.user, keep=[self.instance.linked_loan_id]).order_by('name')
            self.fields['linked_physical_asset'].queryset = (
                PhysicalAsset.objects.filter(user=self.user, is_active=True)
                .exclude(linked_accounts__is_active=False)
                .prefetch_related('linked_accounts')
                .order_by('name')
            )
            self.fields['premium_payment_account'].queryset = (
                open_accounts(self.user, keep=self._premium_account_ids()).order_by('name')
            )
        else:
            self.fields['linked_loan'].queryset = Loan.objects.none()
            self.fields['linked_physical_asset'].queryset = PhysicalAsset.objects.none()
            self.fields['premium_payment_account'].queryset = Account.objects.none()

        self.limit_choices = self._limit_choices()

        if self._has_activity():
            # Transactions are stored against this account in its currency; changing it would
            # relabel every balance without converting it.
            self.fields['currency'].disabled = True
            self.fields['currency'].help_text = _('Locked: this account already has transactions.')

        if self.instance and self.instance.pk:
            if self._is_owed(self.instance.account_type):
                self.initial['balance'] = -self.instance.balance
            if self.instance.linked_physical_asset:
                asset = self.instance.linked_physical_asset
                self.initial['create_new_asset'] = 'CREATE_NEW'
                self.initial['linked_physical_asset'] = asset
                self.initial['asset_name'] = asset.name
                self.initial['policy_number'] = asset.policy_number
                self.initial['policy_type'] = asset.policy_type
                self.initial['policy_start_date'] = asset.policy_start_date
                self.initial['sum_assured'] = asset.sum_assured
                self.initial['premium_amount'] = asset.premium_amount
                self.initial['premium_frequency'] = asset.premium_frequency
                self.initial['acquisition_cost'] = asset.acquisition_cost
                self.initial['acquisition_date'] = asset.acquisition_date

                rt = RecurringTransaction.objects.filter(
                    physical_asset=asset,
                    transaction_type='INSURANCE_PREMIUM'
                ).first()
                if rt and rt.account:
                    self.initial['premium_payment_account'] = rt.account

    def _limit_choices(self):
        """The other cards this one can share its limit with (see shared_limits.py)."""
        from . import shared_limits
        if not self.user:
            return []
        ticked = None
        if self.is_bound:
            ticked = {int(v) for v in self.data.getlist('limit_cards') if v.isascii() and v.isdigit() and len(v) < 18} if hasattr(self.data, 'getlist') else set()
        rows = shared_limits.choices(self.user, self.instance, ticked=ticked)
        self.fields['limit_cards'].queryset = Account.objects.filter(pk__in=[r['card'].pk for r in rows])
        self.initial['shares_limit'] = any(r['ticked'] for r in rows)
        return rows

    def _clean_shared_limit(self, cleaned_data, account_type):
        """Which cards have one limit with this one. None: the page did not ask (one left open from before), so nothing changes."""
        self.limit_with = None
        if account_type != 'CREDIT_CARD' or not self.data.get('limit_asked'):
            return
        self.limit_with = list(cleaned_data.get('limit_cards') or []) if cleaned_data.get('shares_limit') else []
        if not cleaned_data.get('shares_limit') or 'limit_cards' in self.errors:
            return
        if not self.limit_with:
            self.add_error('limit_cards', _('Choose the cards it shares its limit with.'))
        elif any(card.currency != cleaned_data.get('currency') for card in self.limit_with):
            self.add_error('limit_cards', _('Cards that share a limit are in the same currency.'))
        if not cleaned_data.get('credit_limit') and 'credit_limit' not in self.errors:
            self.add_error('credit_limit', _('Enter the limit they share.'))

    def _premium_account_ids(self):
        """The account that pays this policy's premium now: it stays on offer even if the plan has locked it since."""
        policy = self.instance.linked_physical_asset_id if self.instance.pk else None
        return list(RecurringTransaction.objects.filter(physical_asset=policy, transaction_type='INSURANCE_PREMIUM')
                    .values_list('account_id', flat=True)) if policy else []

    def _is_balance_only_deposit(self, account_type):
        """An existing deposit of this type that was saved without a rate or a start date."""
        saved = self.instance
        return bool(saved.pk and saved.account_type == account_type
                    and saved.deposit_rate is None and saved.deposit_start_date is None)

    def _holds_principal_already(self, cleaned_data):
        """A principal typed later on a scheme that was filled by recorded payments: it would be counted on top of them."""
        from .account_valuation import _principal_not_in_ledger
        principal, saved = cleaned_data.get('deposit_principal'), self.instance
        if not saved.pk or not principal or principal == self.initial.get('deposit_principal') or not self._has_activity():
            return False
        held = Account.objects.get(pk=saved.pk)
        held.deposit_principal = principal
        return held.balance >= principal and _principal_not_in_ledger(held, held.balance, None, None) > 0

    def _has_activity(self):
        """True once anything has been posted to this account (its currency is then fixed)."""
        from .models import CapitalEvent
        account = self.instance
        if not account.pk:
            return False
        return (
            Expense.objects.filter(account=account).exists()
            or Income.objects.filter(account=account).exists()
            or Transfer.objects.filter(Q(from_account=account) | Q(to_account=account)).exists()
            or GoalContribution.objects.filter(account=account).exists()
            or LoanRepayment.objects.filter(from_account=account).exists()
            or LoanDisbursement.objects.filter(account=account).exists()
            or CapitalEvent.objects.filter(account=account).exists()
        )

    def clean_credit_limit(self):
        value = self.cleaned_data.get('credit_limit')
        if value is not None and value < 0:
            raise forms.ValidationError(_('Credit limit cannot be negative.'))
        return value

    def clean_deposit_principal(self):
        value = self.cleaned_data.get('deposit_principal')
        if value is not None and value < 0:
            raise forms.ValidationError(_('Deposit principal cannot be negative.'))
        return value

    def clean_deposit_rate(self):
        value = self.cleaned_data.get('deposit_rate')
        if value is not None and not 0 <= value <= 100:
            raise forms.ValidationError(_('Interest rate must be between 0 and 100 percent.'))
        return value

    def clean_rd_installment_amount(self):
        value = self.cleaned_data.get('rd_installment_amount')
        if value is not None and value < 0:
            raise forms.ValidationError(_('Installment amount cannot be negative.'))
        return value

    def clean_name(self):
        name = self.cleaned_data.get('name')
        if name and self.user:
            queryset = Account.objects.filter(user=self.user, name__iexact=name, is_active=True)
            if self.instance.pk:
                queryset = queryset.exclude(pk=self.instance.pk)

            if queryset.exists():
                raise forms.ValidationError(_("An account with this name already exists."))
        return name

    def _clean_new_funds(self, cleaned_data, account_type):
        """A mutual fund account can be saved with funds typed on it. For a new account the balance is then what was
        paid for them plus any money not yet invested, so a current value typed as the balance can't count the gain
        twice. An existing account keeps the balance on its form: that money is normally in it already."""
        self.new_funds, self.funds_error = [], ''
        # 'funds_step' is set by the page's script; without it the balance field is shown and used as before
        if not (account_type == 'MUTUAL_FUND' and self.data.get('funds_step')):
            return
        from .holdings_service import HoldingError, parse_new_funds
        try:
            rows, paid = parse_new_funds(self.data.get('funds'))
            if not self.instance._state.adding:
                self.new_funds = rows
                return
            waiting = forms.DecimalField(required=False, min_value=0, max_digits=15, decimal_places=2).clean(
                (self.data.get('uninvested') or '').replace(',', '')) or Decimal('0.00')
        except (HoldingError, forms.ValidationError) as exc:
            self.funds_error = exc.messages[0] if isinstance(exc, forms.ValidationError) else str(exc)
            self.add_error(None, self.funds_error)
            return
        self.new_funds = rows
        self.errors.pop('balance', None)        # (the hidden balance field is not what the person filled in)
        cleaned_data['balance'] = paid + waiting

    def clean(self):
        cleaned_data = super().clean()
        account_type = cleaned_data.get('account_type')
        if not account_type:
            return cleaned_data

        from .account_types import STRATEGY, get_fields_for_account_type, strategy_for
        strategy = strategy_for(account_type)
        # 'balance_owed' is on the page that asks what is owed. A page left open from before asks for the balance itself.
        if strategy == STRATEGY.REVOLVING_CREDIT and self.data.get('balance_owed') and cleaned_data.get('balance') is not None:
            cleaned_data['balance'] = -cleaned_data['balance']
        self._clean_new_funds(cleaned_data, account_type)
        self._clean_shared_limit(cleaned_data, account_type)
        allowed_fields = set(get_fields_for_account_type(account_type))

        linked_loan = cleaned_data.get('linked_loan')
        linked_physical_asset = cleaned_data.get('linked_physical_asset')

        # Validation for DEPOSIT strategy
        if strategy == STRATEGY.DEPOSIT:
            deposit_principal = cleaned_data.get('deposit_principal')
            # A recurring deposit has no single starting amount: its installments are what it is made of.
            if deposit_principal is None and account_type != 'RD' and (not self.instance.pk or self.instance.account_type != account_type):
                self.add_error('deposit_principal', _('Deposit principal is required for deposit accounts.'))
            if account_type == 'RD':
                # ...so a figure left in the (now hidden) field would never be used: valuation reads the installments
                cleaned_data['deposit_principal'] = None

            start_date = cleaned_data.get('deposit_start_date')
            if account_type == 'NPS' and cleaned_data.get('deposit_rate') is None and self._holds_principal_already(cleaned_data):
                self.add_error('deposit_principal', _('This account already holds this money from what was paid into it. Leave the principal as it was.'))
            if account_type == 'NPS':
                # NPS returns follow the market, so a rate is only an optional assumption. Without one the account
                # is worth what has been paid into it; with one, it needs the date to count from.
                has_rate = cleaned_data.get('deposit_rate') is not None
                if has_rate and not start_date:
                    self.add_error('deposit_start_date', _('Enter the start date, or clear the rate.'))
                elif start_date and not has_rate:
                    self.add_error('deposit_rate', _('Enter the assumed rate, or clear the start date.'))
            elif self._is_balance_only_deposit(account_type) and all(
                    cleaned_data.get(f) in (None, '') for f in
                    ('deposit_rate', 'deposit_start_date', 'deposit_maturity_date', 'deposit_closed_date')):
                pass        # an older account kept as a plain balance: it can be renamed or updated without terms
            else:
                if cleaned_data.get('deposit_rate') is None:
                    self.add_error('deposit_rate', _('Interest rate is required for deposit accounts.'))
                if not start_date:
                    self.add_error('deposit_start_date', _('Start date is required for deposit accounts.'))

            maturity_date = cleaned_data.get('deposit_maturity_date')
            if start_date and maturity_date and maturity_date <= start_date:
                self.add_error('deposit_maturity_date', _('Maturity date must be after the start date.'))

            closed_date = cleaned_data.get('deposit_closed_date')
            if start_date and closed_date and closed_date < start_date:
                self.add_error('deposit_closed_date', _('Closed date cannot be before the start date.'))

            if account_type == 'RD':
                if not cleaned_data.get('rd_installment_amount'):
                    self.add_error('rd_installment_amount', _('Installment amount is required for Recurring Deposits.'))

                rd_day = cleaned_data.get('rd_installment_day')
                if not rd_day:
                    self.add_error('rd_installment_day', _('Installment day (1-28) is required for Recurring Deposits.'))
                elif not (1 <= rd_day <= 28):
                    self.add_error('rd_installment_day', _('Installment day must be between 1 and 28.'))

        # Required: LOAN_OUTSTANDING strategy accounts must link a Loan record
        if strategy == STRATEGY.LOAN_OUTSTANDING and not linked_loan:
            self.add_error(
                'linked_loan',
                _('This account type requires a linked Loan record for outstanding balance valuation.')
            )

        # Required: physical valuation / insurance strategy accounts must link or create a Physical Asset
        if strategy in (STRATEGY.PHYSICAL_VALUATION, STRATEGY.INSURANCE_SURRENDER):
            create_new = cleaned_data.get('create_new_asset') != 'SELECT'
            if self.instance and self.instance.pk and getattr(self.instance, 'linked_physical_asset_id', None) and create_new:
                existing_asset = getattr(self.instance, 'linked_physical_asset', None)
                if not existing_asset and self.instance.linked_physical_asset_id:
                    existing_asset = PhysicalAsset.objects.filter(id=self.instance.linked_physical_asset_id).first()
                if existing_asset:
                    cleaned_data['linked_physical_asset'] = existing_asset
                    linked_physical_asset = existing_asset

            if not linked_physical_asset and not create_new:
                self.add_error(
                    'linked_physical_asset',
                    _('Select an existing physical asset or choose to create a new asset.')
                )
            elif create_new:
                if strategy == STRATEGY.PHYSICAL_VALUATION:
                    if cleaned_data.get('acquisition_cost') is None and (not self.instance.pk or not self.instance.linked_physical_asset_id):
                        self.add_error('acquisition_cost', _('Acquisition cost is required when creating a physical asset.'))
                    if not cleaned_data.get('acquisition_date') and (not self.instance.pk or not self.instance.linked_physical_asset_id):
                        self.add_error('acquisition_date', _('Acquisition date is required when creating a physical asset.'))

        # Null out stray/irrelevant fields not belonging to this account_type strategy
        strategy_fields = {
            'deposit_principal', 'deposit_rate', 'deposit_start_date',
            'deposit_maturity_date', 'deposit_closed_date', 'deposit_compounding', 'deposit_payout',
            'rd_installment_amount', 'rd_installment_day', 'credit_limit', 'credit_card_billing_day', 'credit_card_due_day',
            'linked_loan', 'linked_physical_asset',
            'create_new_asset', 'asset_name', 'acquisition_cost', 'acquisition_date',
            'policy_number', 'premium_amount', 'premium_frequency', 'policy_start_date', 'sum_assured',
            'premium_payment_account',
        }
        for field in strategy_fields:
            if field not in allowed_fields:
                cleaned_data[field] = None
        if 'show_accrued_balance' not in allowed_fields:
            # (asked of deposits only: left off by what was one, it would hide the money of what it is now, with no switch to see)
            cleaned_data['show_accrued_balance'] = True

        # Left at "—" on a new deposit: quarterly, as banks do, as Guided Setup does and as this form's own preview says.
        # (It was saved empty, which counts as simple interest: less than the preview had just shown.)
        if not self.instance.pk and 'deposit_compounding' in allowed_fields and cleaned_data.get('deposit_rate'):
            cleaned_data['deposit_compounding'] = cleaned_data.get('deposit_compounding') or 'QUARTERLY'

        # The edit page has no pin checkbox (pinning is done from the list), so a save without one keeps the pin
        if self.instance.pk and self.add_prefix('is_pinned') not in self.data:
            cleaned_data['is_pinned'] = self.instance.is_pinned

        return cleaned_data

    def save(self, commit=True):
        from .account_types import STRATEGY, strategy_for
        from .models import AssetValuation, PhysicalAsset

        existing_asset = None
        if self.instance and self.instance.pk and getattr(self.instance, 'linked_physical_asset_id', None):
            try:
                existing_asset = self.instance.linked_physical_asset
            except Exception:
                existing_asset = None
            if not existing_asset and self.instance.linked_physical_asset_id:
                existing_asset = PhysicalAsset.objects.filter(id=self.instance.linked_physical_asset_id).first()

        old_asset_name = existing_asset.name if existing_asset else None
        account = super().save(commit=False)
        if self.user and not getattr(account, 'user_id', None):
            account.user = self.user
        strategy = strategy_for(account.account_type)

        if commit:
            with transaction.atomic():
                for field, value in self.cleaned_data.items():
                    if hasattr(account, field):
                        setattr(account, field, value)

                if strategy in (STRATEGY.PHYSICAL_VALUATION, STRATEGY.INSURANCE_SURRENDER) and self.user:
                    create_new = self.cleaned_data.get('create_new_asset') != 'SELECT'
                    if existing_asset and create_new:
                        account.linked_physical_asset = existing_asset
                    elif self.cleaned_data.get('create_new_asset') == 'SELECT' and self.cleaned_data.get('linked_physical_asset'):
                        account.linked_physical_asset = self.cleaned_data.get('linked_physical_asset')

                    asset = account.linked_physical_asset

                    if not asset:
                        if create_new:
                            asset_class = 'REAL_ESTATE' if account.account_type == 'REAL_ESTATE' else (
                                'VEHICLE' if account.account_type == 'VEHICLE' else 'INSURANCE'
                            )
                            acq_cost = self.cleaned_data.get('acquisition_cost')
                            acq_date = self.cleaned_data.get('acquisition_date') or timezone.localdate()

                            asset = PhysicalAsset.objects.create(
                                user=self.user,
                                name=self.cleaned_data.get('asset_name') or account.name,
                                asset_class=asset_class,
                                acquisition_cost=acq_cost,
                                acquisition_date=acq_date,
                                currency=account.currency,
                                policy_number=self.cleaned_data.get('policy_number') or '',
                                premium_amount=self.cleaned_data.get('premium_amount'),
                                premium_frequency=self.cleaned_data.get('premium_frequency') or 'ANNUAL',
                                policy_start_date=self.cleaned_data.get('policy_start_date'),
                                sum_assured=self.cleaned_data.get('sum_assured'),
                                policy_type=self.cleaned_data.get('policy_type') or (
                                    'PROTECTION' if account.account_type == 'HEALTH_INSURANCE' else 'SAVINGS'
                                ),
                            )
                            account.linked_physical_asset = asset

                            # Seed initial AssetValuation
                            if strategy == STRATEGY.PHYSICAL_VALUATION:
                                initial_val = acq_cost or Decimal('0.00')
                                AssetValuation.objects.create(
                                    asset=asset,
                                    value=initial_val,
                                    as_of_date=acq_date,
                                )
                            elif strategy == STRATEGY.INSURANCE_SURRENDER:
                                # SPEC §2.6: Initial AssetValuation for insurance defaults to 0.00 (NOT premium_amount)
                                policy_start = self.cleaned_data.get('policy_start_date') or timezone.localdate()
                                AssetValuation.objects.create(
                                    asset=asset,
                                    value=Decimal('0.00'),
                                    as_of_date=policy_start,
                                )
                        else:
                            selected_asset = self.cleaned_data.get('linked_physical_asset')
                            if selected_asset:
                                account.linked_physical_asset = selected_asset
                                asset = selected_asset
                    else:
                        if self.cleaned_data.get('create_new_asset') == 'SELECT' and self.cleaned_data.get('linked_physical_asset'):
                            account.linked_physical_asset = self.cleaned_data.get('linked_physical_asset')
                            asset = account.linked_physical_asset
                        else:
                            update_fields = []
                            if 'asset_name' in self.cleaned_data and self.cleaned_data.get('asset_name'):
                                asset.name = self.cleaned_data.get('asset_name')
                                update_fields.append('name')
                            elif account.name and asset.name != account.name:
                                asset.name = account.name
                                update_fields.append('name')

                            if 'policy_number' in self.cleaned_data and self.cleaned_data.get('policy_number') is not None:
                                asset.policy_number = self.cleaned_data.get('policy_number')
                                update_fields.append('policy_number')
                            if 'premium_amount' in self.cleaned_data and self.cleaned_data.get('premium_amount') is not None:
                                asset.premium_amount = self.cleaned_data.get('premium_amount')
                                update_fields.append('premium_amount')
                            if 'premium_frequency' in self.cleaned_data and self.cleaned_data.get('premium_frequency'):
                                asset.premium_frequency = self.cleaned_data.get('premium_frequency')
                                update_fields.append('premium_frequency')
                            if 'policy_start_date' in self.cleaned_data and self.cleaned_data.get('policy_start_date'):
                                asset.policy_start_date = self.cleaned_data.get('policy_start_date')
                                update_fields.append('policy_start_date')
                            if self.cleaned_data.get('policy_type') and self.cleaned_data.get('policy_type') != asset.policy_type:
                                asset.policy_type = self.cleaned_data.get('policy_type')
                                update_fields.append('policy_type')
                            if 'sum_assured' in self.cleaned_data and self.cleaned_data.get('sum_assured') is not None:
                                asset.sum_assured = self.cleaned_data.get('sum_assured')
                                update_fields.append('sum_assured')
                            if 'acquisition_cost' in self.cleaned_data and self.cleaned_data.get('acquisition_cost') is not None:
                                asset.acquisition_cost = self.cleaned_data.get('acquisition_cost')
                                update_fields.append('acquisition_cost')
                            if 'acquisition_date' in self.cleaned_data and self.cleaned_data.get('acquisition_date'):
                                asset.acquisition_date = self.cleaned_data.get('acquisition_date')
                                update_fields.append('acquisition_date')

                            if update_fields:
                                asset.save(update_fields=update_fields)

                    if strategy == STRATEGY.INSURANCE_SURRENDER and asset:
                        prem_amt = self.cleaned_data.get('premium_amount') if self.cleaned_data.get('premium_amount') is not None else asset.premium_amount
                        prem_freq = self.cleaned_data.get('premium_frequency') or asset.premium_frequency
                        policy_start = self.cleaned_data.get('policy_start_date') or asset.policy_start_date
                        payment_acc = self.cleaned_data.get('premium_payment_account')

                        rt = RecurringTransaction.objects.filter(
                            physical_asset=asset,
                            transaction_type='INSURANCE_PREMIUM'
                        ).first()

                        self._sync_premium_schedule(rt, asset, old_asset_name, prem_amt, prem_freq, policy_start, payment_acc)

                account.save()
                if self.limit_with is not None:
                    from .shared_limits import share
                    share(account, self.limit_with)
                elif account.limit_group:
                    from .shared_limits import limit_changed
                    limit_changed(account)
                if account.pk and account.is_deposit_type:
                    # A deposit that pays its interest out has a schedule that follows its closing and maturity dates
                    RecurringService.sync_deposit_payouts(
                        account, payout_changed='deposit_payout' in self.changed_data,
                        previous={'principal': self.initial.get('deposit_principal'), 'rate': self.initial.get('deposit_rate'),
                                  'payout': self.initial.get('deposit_payout')})
                if self.cleaned_data.get('record_maturity_income'):
                    self._record_maturity_income(account)
        return account

    def _sync_premium_schedule(self, rt, asset, old_asset_name, amount, frequency, start, payment_account):
        """Create or update a policy's premium schedule. An existing schedule may have been changed on its own page
        (another date, another account, paused), so only what was changed in this form is copied onto it."""
        from .account_valuation import PREMIUM_FREQUENCY_TO_RECURRING_FREQUENCY
        from .views.mixins import process_user_recurring_transactions

        changed = set(self.changed_data) & {'premium_amount', 'premium_frequency', 'policy_start_date', 'premium_payment_account'}
        description = f"{asset.name} premium"
        renamed = bool(rt and old_asset_name != asset.name and rt.description == f"{old_asset_name} premium")
        if rt and not changed:
            if renamed:
                rt.description = description
                rt.save(update_fields=['description'])
            return
        if not (amount and frequency and start and payment_account):
            if rt:
                rt.is_active = False
                rt.save(update_fields=['is_active'])
            return

        recurring_frequency = PREMIUM_FREQUENCY_TO_RECURRING_FREQUENCY.get(frequency, 'YEARLY')
        if rt:
            if 'premium_amount' in changed:
                rt.amount = amount
            if 'premium_frequency' in changed:
                rt.frequency = recurring_frequency
            if 'policy_start_date' in changed:
                rt.start_date = start
            if 'premium_payment_account' in changed:
                rt.account = payment_account
            if renamed:
                rt.description = description
            rt.is_active = True
        elif not self.user.profile.can_add_recurring():
            self.schedule_left_out = True       # (the page says so: one more would be saved and never run)
            return
        else:
            rt = RecurringTransaction(
                user=self.user, transaction_type='INSURANCE_PREMIUM', physical_asset=asset, account=payment_account,
                amount=amount, frequency=recurring_frequency, start_date=start, description=description, is_active=True)

        dates_changed = changed & {'premium_frequency', 'policy_start_date'}
        if not self.cleaned_data.get('create_historical_premiums') and (dates_changed or not rt.last_processed_date):
            # Keep the premium day of the policy but schedule only upcoming premiums
            done = [d for d in (rt.last_processed_date, self._latest_premium_due_on_or_before(rt, timezone.localdate())) if d]
            rt.last_processed_date = max(done) if done else None
        rt.save()
        process_user_recurring_transactions(self.user, force=True)

    @staticmethod
    def _latest_premium_due_on_or_before(rt, today):
        """Last scheduled date up to ``today`` (None if the schedule starts after it)."""
        if rt.start_date > today:
            return None
        last = rt.start_date
        for _i in range(1200):       # 100 years of monthly premiums; a stop against any frequency that never advances
            nxt = RecurringTransaction.get_next_date(last, rt.frequency, rt.start_date)
            if nxt > today:
                return last
            last = nxt
        return last

    def _record_maturity_income(self, account):
        if not account.is_active:
            return
        maturity_or_closed_date = account.deposit_closed_date or account.deposit_maturity_date
        # Do not create Income entry immediately if the deposit matures in the future
        if maturity_or_closed_date and maturity_or_closed_date > timezone.localdate():
            return

        today_val = maturity_or_closed_date or timezone.localdate()
        interest_earned = get_deposit_interest(account, today_val)

        if interest_earned > Decimal('0.00'):
            # Only create Income if one does not exist for this account under Investment Returns
            if not Income.objects.filter(account=account, source_type='Investment Returns').exists():
                Income.objects.create(
                    user=account.user,
                    date=today_val,
                    amount=interest_earned,
                    currency=account.currency,
                    source_type='Investment Returns',
                    source=f"Interest from {account.name}",
                    account=account,
                    description=f"Accrued interest earned on deposit {account.name}",
                )

class TransferForm(SearchableSelectFormMixin, forms.ModelForm):
    # Moving money to the same account is an error, so "To" is never filled in just because it is the only account
    keep_empty_fields = ('to_account',)

    @cached_property
    def has_two_accounts(self):
        """Whether there are enough accounts to move money between. Counted once per form, and not at all when
        editing, so the page does not repeat the same COUNT query for each place it asks."""
        return bool(self.instance.pk) or self.fields['from_account'].queryset.count() >= 2

    class Meta:
        model = Transfer
        fields = ['date', 'amount', 'from_account', 'to_account', 'description', 'client_dedup_key']
        widgets = {
            'date': DateChipInput(),
            # (a transfer is in the currency of its From account, so the currency segment follows that account)
            'amount': PrimaryMoneyInput(attrs={'class': 'form-control', 'step': '0.01',
                                               'data-money-currency-from': '#id_from_account'}),
            'from_account': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'to_account': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'client_dedup_key': forms.HiddenInput(),
        }

    def _refused_loan(self, end):
        """The loan whose account was chosen for this end, when that was refused: the page links to it."""
        raw = str(self.data.get(self.add_prefix(end)) or '') if self.is_bound and self.errors.get(end) else ''
        if not (raw.isascii() and raw.isdigit() and len(raw) < 19):
            return None
        account = self.fields[end].queryset.filter(pk=int(raw)).first()        # (a refused field is no longer in cleaned_data)
        return account.linked_loan if is_a_loans_account(account) else None

    @property
    def loan_refused_to(self):
        return self._refused_loan('to_account')

    @property
    def loan_refused_from(self):
        return self._refused_loan('from_account')

    # JSON built by the page: how much of a transfer into an investment account went to which fund
    allocations = forms.CharField(required=False, widget=forms.HiddenInput())

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        self.user = user
        self.allocation_rows = []
        super().__init__(*args, **kwargs)

        if not self.is_bound and not self.instance.pk:
            self.fields['client_dedup_key'].initial = str(uuid.uuid4())
        self.fields['date'].initial = timezone.localdate
        if user:
            # The accounts the plan leaves open; an entry being edited keeps the one it has
            accounts_qs = open_accounts(user, keep=[self.instance.from_account_id, self.instance.to_account_id]).order_by('created_at', 'id')

            self.fields['from_account'].queryset = accounts_qs
            self.fields['to_account'].queryset = accounts_qs
            if not self.instance.pk and not self.is_bound:
                # Start from the last move: same From and To, when both can still be picked
                last = Transfer.objects.filter(user=user).order_by('-date', '-id').first()
                if last:
                    ids = set(accounts_qs.filter(pk__in=[last.from_account_id, last.to_account_id]).values_list('pk', flat=True))
                    if last.from_account_id in ids and last.to_account_id in ids:
                        self.fields['from_account'].initial = last.from_account_id
                        self.fields['to_account'].initial = last.to_account_id
                if not self.fields['from_account'].initial:
                    # No earlier move, or its accounts cannot be picked any more (closed, or beyond the plan): pay from the
                    # account they use most
                    busiest = most_used_account(accounts_qs)
                    if busiest:
                        self.fields['from_account'].initial = busiest.pk
            # {account id: currency}, for the currency segment next to the amount
            about = list(accounts_qs.values_list('pk', 'currency', 'account_type'))
            self.fields['from_account'].widget.attrs['data-currencies'] = json.dumps(
                {str(pk): cur for pk, cur, _kind in about})
            # [ids of the investment and deposit accounts], so the page can say what a move does to "Invested"
            self.fields['from_account'].widget.attrs['data-investment-ids'] = json.dumps(
                [pk for pk, _cur, kind in about if is_investment_type(kind)])
        lock_form(self, ('from_account', 'to_account'), ('amount', 'date', 'allocations'))

    def clean(self):
        cleaned_data = super().clean()
        from_account = cleaned_data.get('from_account')
        to_account = cleaned_data.get('to_account')
        amount = cleaned_data.get('amount')

        if from_account == to_account:
            raise forms.ValidationError(_("Source and destination accounts must be different."))
        
        if amount is not None and amount <= 0:
            raise forms.ValidationError(_("Transfer amount must be greater than zero."))

        self._clean_allocations(cleaned_data, from_account, to_account, amount)
        return cleaned_data

    def _clean_allocations(self, cleaned_data, from_account, to_account, amount):
        from .holdings_service import HoldingError, parse_allocations

        existing = self.instance.holding_allocations.all() if self.instance.pk else []
        if existing:
            allocated = sum(tx.amount for tx in existing)
            if to_account is not None and to_account.pk != self.instance.to_account_id:
                raise forms.ValidationError(_("This transfer is allocated to funds. Remove those purchases before changing the account it went into."))
            if amount is not None and amount < allocated:
                from .holdings_service import money
                raise forms.ValidationError(_("%(amount)s is less than the %(allocated)s you put into funds from this transfer. Raise the amount, or reduce the purchases listed below first.") % {
                    'amount': money(amount, from_account.currency if from_account else ''),
                    'allocated': money(allocated, from_account.currency if from_account else '')})
        raw = cleaned_data.get('allocations')
        if not raw or not self.user or from_account is None or to_account is None or amount is None:
            return
        try:
            self.allocation_rows = parse_allocations(
                raw, user=self.user, to_account=to_account, from_currency=from_account.currency,
                transfer_amount=amount, transfer=self.instance if self.instance.pk else None,
                order_date=cleaned_data.get('date'),
            )
        except HoldingError as exc:
            raise forms.ValidationError(str(exc)) from None

class LoanForm(SearchableSelectFormMixin, forms.ModelForm):
    class Meta:
        model = Loan
        fields = ['name', 'loan_type', 'initial_principal', 'duration_months', 'start_date', 'currency']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('e.g. Home Loan')}),
            'loan_type': ChipSelect(icons=LOAN_TYPE_ICONS),
            'initial_principal': PrimaryMoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'duration_months': forms.NumberInput(attrs={'class': 'form-control'}),
            'start_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'currency': forms.Select(attrs={'class': 'form-select'}),
        }

    interest_rate = forms.DecimalField(
        max_digits=5, decimal_places=2, label=_('Initial Interest Rate (%)'),
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'})
    )

    # Only when adding a loan (editing one never moves money): where the lender's money arrived
    record_received = forms.BooleanField(
        required=False, initial=True, label=_('Add the loan amount to an account'),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}),
        help_text=_('Turn on if the lender paid the money into one of your accounts. It is added to that balance, not counted as income. Turn it off for a loan you took a while ago, if you have already recorded the money.'))
    received_account = forms.ModelChoiceField(
        required=False, queryset=Account.objects.none(), label=_('Received in account'),
        widget=forms.Select(attrs={'class': 'form-select searchable-select'}))

    # Only when adding a loan: is the money paid out all at once, or in stages (with interest-only payments meanwhile)?
    payout = forms.ChoiceField(
        required=False, initial='ALL', label=_('How is the money paid out?'),
        choices=[('ALL', _('All at once')), ('STAGES', _('In stages'))], widget=ChipSelect({'id': 'id_payout'}))
    first_payout_amount = forms.DecimalField(
        required=False, min_value=Decimal('0.01'), max_digits=15, decimal_places=2, label=_('Amount paid out so far'),
        widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
        help_text=_('Record the later payouts from the loan page as they arrive. Each is added to that account, not counted as income.'))
    pre_emi_auto = forms.BooleanField(
        required=False, initial=True, label=_('Post the interest every month'),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}),
        help_text=_('Until the full EMI starts, each month\'s interest is added by itself, worked out from the days each amount was out. You can change any month to the bank\'s figure.'))
    emi_start_date = forms.DateField(required=False, label=_('Full EMI starts on'), widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}))
    pre_emi_day = forms.IntegerField(required=False, min_value=1, max_value=31, initial=5, label=_('Interest day of the month'),
                                     widget=forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 31}))
    pre_emi_account = forms.ModelChoiceField(
        required=False, queryset=Account.objects.none(), label=_('Pay interest from'),
        widget=forms.Select(attrs={'class': 'form-select searchable-select'}))

    def clean(self):
        cleaned = super().clean()
        staged = cleaned.get('payout') == 'STAGES' and 'payout' in self.fields
        if 'record_received' in self.fields and (cleaned.get('record_received') or staged) and not cleaned.get('received_account'):
            self.add_error('received_account', _('Select the account the loan amount was paid into.'))
        if staged:
            principal, start = cleaned.get('initial_principal'), cleaned.get('start_date')
            paid = cleaned.get('first_payout_amount')
            if not paid:
                self.add_error('first_payout_amount', _('Enter the amount paid out so far.'))
            elif principal is not None and paid > principal:
                self.add_error('first_payout_amount', _('The amount paid out cannot be more than the loan amount.'))
            if not cleaned.get('emi_start_date'):
                self.add_error('emi_start_date', _('Enter the date the full EMI starts.'))
            elif start and cleaned['emi_start_date'] <= start:
                self.add_error('emi_start_date', _('The full EMI must start after the loan starts.'))
            if not cleaned.get('pre_emi_day'):
                self.add_error('pre_emi_day', _('Enter the day of the month the bank takes the interest.'))
            if cleaned.get('pre_emi_auto') and not cleaned.get('pre_emi_account'):
                self.add_error('pre_emi_account', _('Select the account the interest is paid from.'))
        return cleaned

    @property
    def staged(self):
        return bool(self.is_bound and self.cleaned_data.get('payout') == 'STAGES')

    def payout_amount(self):
        """What arrived in the account when the loan was added: the first stage, or the whole loan."""
        return self.cleaned_data.get('first_payout_amount') if self.staged else self.instance.initial_principal

    def save(self, commit=True):
        loan = super().save(commit=False)
        if self.staged:
            loan.pre_emi_enabled = True
            loan.emi_start_date = self.cleaned_data['emi_start_date']
            loan.pre_emi_day = self.cleaned_data['pre_emi_day']
            loan.pre_emi_account = self.cleaned_data.get('pre_emi_account') if self.cleaned_data.get('pre_emi_auto') else None
        if commit:
            loan.save()
        return loan

    def clean_initial_principal(self):
        value = self.cleaned_data.get('initial_principal')
        if value is not None and value <= 0:
            raise forms.ValidationError(_('Principal must be greater than zero.'))
        return value

    def clean_duration_months(self):
        value = self.cleaned_data.get('duration_months')
        if value is not None and not 1 <= value <= 600:
            raise forms.ValidationError(_('Duration must be between 1 and 600 months.'))
        return value

    def clean_interest_rate(self):
        value = self.cleaned_data.get('interest_rate')
        if value is not None and not 0 <= value <= 100:
            raise forms.ValidationError(_('Interest rate must be between 0 and 100 percent.'))
        return value

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        self.fields['start_date'].initial = timezone.localdate
        if user:
            self.fields['currency'].initial = user.profile.currency
        
        if not self.instance.pk and user:
            from .account_types import liability_codes
            accounts = open_accounts(user).exclude(account_type__in=liability_codes()).order_by('name')
            self.fields['received_account'].queryset = accounts
            self.fields['pre_emi_account'].queryset = accounts
            if not self.is_bound:
                from .form_defaults import CASH_AND_BANK_TYPES
                start = (default_account(accounts, LoanDisbursement.objects.filter(loan__user=user).order_by('-date', '-id'), 'account_id')
                         or accounts.filter(account_type__in=CASH_AND_BANK_TYPES).first() or accounts.first())
                self.fields['received_account'].initial = start
                self.fields['pre_emi_account'].initial = start
                if start is None:                       # (no account to put it in yet: the switch starts off)
                    self.fields['record_received'].initial = False
        elif self.instance.pk or not user:
            for name in ('record_received', 'received_account', 'payout', 'first_payout_amount', 'pre_emi_auto', 'emi_start_date',
                         'pre_emi_day', 'pre_emi_account'):
                del self.fields[name]

        self.fields['initial_principal'].help_text = _('The amount the lender gave you. Leave out any down payment.')
        if self.instance.pk:
            self.fields['initial_principal'].help_text = _('The amount first borrowed, without any down payment. To borrow more on this loan, use Top up on the loan page instead.')
            latest_rate = self.instance.interest_rates.order_by('-effective_date').first()
            if latest_rate:
                self.fields['interest_rate'].initial = latest_rate.interest_rate
            self._lock_what_records_depend_on()

    def _lock_what_records_depend_on(self):
        """Once a loan has records, the currency and start date they were made in stay as they are, and so does the
        amount when money has been paid out or topped up; once the rate has changed, the rate is changed from the loan
        page (editing it here would only touch the first one)."""
        loan = self.instance
        has_money = (loan.repayments.exists() or loan.disbursements.filter(is_deleted=False).exists()
                     or loan.topups.exists() or CapitalEvent.objects.filter(linked_loan=loan).exists())
        locked = []
        if has_money:
            locked += ['currency', 'start_date']
        if loan.disbursements.filter(is_deleted=False).exists() or loan.topups.exists():
            locked.append('initial_principal')
        for name in locked:
            self.fields[name].disabled = True
        if has_money:
            self.fields['currency'].help_text = _('The currency is fixed once the loan has repayments or payouts.')
        if loan.interest_rates.count() > 1:
            self.fields['interest_rate'].disabled = True
            self.fields['interest_rate'].help_text = _('The rate has changed over the loan. Change it with Update Interest Rate on the loan page.')

class LoanInterestRateForm(SearchableSelectFormMixin, forms.ModelForm):
    class Meta:
        model = LoanInterestRate
        fields = ['interest_rate', 'effective_date', 'new_emi']
        widgets = {
            'interest_rate': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'effective_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'new_emi': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'min': '0.01', 'placeholder': _('EMI you agreed with the bank')}),
        }

    # What stays as it is when the rate changes: the EMI (the loan runs longer or shorter, as a bank does it), the term, or
    # neither: the person gives the EMI they have agreed with the bank and the loan's end follows from it
    keep = forms.ChoiceField(required=False, initial='emi', widget=forms.RadioSelect(attrs={'class': 'form-check-input'}),
                             choices=[('emi', _('Keep my EMI')), ('term', _('Keep the end date')), ('set', _('Set my own EMI'))])

    def clean_keep(self):
        return self.cleaned_data.get('keep') or 'emi'

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('keep') == 'set':
            if not cleaned.get('new_emi'):
                self.add_error('new_emi', _('Enter the EMI you have agreed with the bank.'))
        else:
            cleaned['new_emi'] = None
        return cleaned

    def clean_new_emi(self):
        value = self.cleaned_data.get('new_emi')
        if value is not None and value <= 0:
            raise forms.ValidationError(_('The EMI must be more than zero.'))
        return value

    def clean_interest_rate(self):
        value = self.cleaned_data.get('interest_rate')
        if value is not None and not 0 <= value <= 100:
            raise forms.ValidationError(_('Interest rate must be between 0 and 100 percent.'))
        return value

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['effective_date'].initial = timezone.localdate
        self.fields['new_emi'].required = False

class LoanPreEmiSetupForm(forms.Form):
    """Turn on pre-EMI interest for a loan that already exists (the lender pays it out in stages), from the loan's page."""
    emi_start_date = forms.DateField(label=_('Full EMI starts on'), widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}))
    pre_emi_day = forms.IntegerField(min_value=1, max_value=31, initial=5, label=_('Interest day of the month'),
                                     widget=forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 31}))
    pre_emi_auto = forms.BooleanField(required=False, initial=True, label=_('Post the interest every month'),
                                      widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}))
    pre_emi_account = forms.ModelChoiceField(required=False, queryset=Account.objects.none(), label=_('Pay interest from'),
                                             widget=forms.Select(attrs={'class': 'form-select searchable-select'}))
    tenure_from = forms.ChoiceField(choices=Loan.TENURE_FROM_CHOICES, required=False, initial='EMI', label=_('Tenure counts from'),
                                    widget=forms.Select(attrs={'class': 'form-select'}),
                                    help_text=_('Most banks count the tenure from the first full EMI, so 180 months means 180 EMIs. Choose the loan start date if your sanction letter counts it from there.'))

    def __init__(self, *args, user=None, loan=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.loan = loan
        if user:
            from .account_types import liability_codes
            accounts = open_accounts(user).exclude(account_type__in=liability_codes()).order_by('name')
            self.fields['pre_emi_account'].queryset = accounts
            if not self.is_bound:
                last = loan.disbursements.filter(is_deleted=False, account__isnull=False).order_by('-date', '-id').first() if loan else None
                self.fields['pre_emi_account'].initial = (loan.pre_emi_account if loan and loan.pre_emi_account_id else None) or (last.account if last else None) \
                    or accounts.first()
                if loan and loan.emi_start_date:
                    self.fields['emi_start_date'].initial = loan.emi_start_date
                if loan and loan.pre_emi_day:
                    self.fields['pre_emi_day'].initial = loan.pre_emi_day
                if loan:
                    self.fields['tenure_from'].initial = loan.tenure_from

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get('emi_start_date')
        if start and self.loan and start <= self.loan.start_date:
            self.add_error('emi_start_date', _('The full EMI must start after the loan starts.'))
        if cleaned.get('pre_emi_auto') and not cleaned.get('pre_emi_account'):
            self.add_error('pre_emi_account', _('Select the account the interest is paid from.'))
        return cleaned


class LoanPreEmiRecordForm(forms.Form):
    """One month's pre-EMI interest at the bank's figure: records a month that has not been posted, or corrects one that has."""
    period_end = forms.DateField(widget=forms.HiddenInput())
    amount = forms.DecimalField(min_value=Decimal('0.01'), max_digits=15, decimal_places=2, label=_('Interest charged'),
                                widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}))
    account = forms.ModelChoiceField(queryset=Account.objects.none(), label=_('Paid from'),
                                     widget=forms.Select(attrs={'class': 'form-select searchable-select'}))
    paid_on = forms.DateField(label=_('Date paid'), widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}))

    def __init__(self, *args, user=None, loan=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.loan = loan
        if user:
            from .account_types import liability_codes
            accounts = open_accounts(user).exclude(account_type__in=liability_codes()).order_by('name')
            self.fields['account'].queryset = accounts
            if not self.is_bound and loan and loan.pre_emi_account_id:
                self.fields['account'].initial = loan.pre_emi_account
        if not self.is_bound:
            self.fields['paid_on'].initial = timezone.localdate

    def clean_period_end(self):
        value = self.cleaned_data['period_end']
        from .pre_emi import PreEmiService
        if self.loan and value not in {p.end for p in PreEmiService.periods(self.loan)}:
            raise forms.ValidationError(_('That is not one of this loan\'s pre-EMI months.'))
        return value


class LoanDisbursementForm(AccountRequiredMixin, SearchableSelectFormMixin, forms.ModelForm):
    """Record that the lender's money (the loan amount, or a top-up) arrived in one of the person's accounts."""
    required_account_fields = ('account',)

    class Meta:
        model = LoanDisbursement
        fields = ['account', 'amount', 'date', 'note']
        widgets = {
            'account': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'amount': MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'note': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 120}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        loan = kwargs.pop('loan', None)
        super().__init__(*args, **kwargs)
        self.loan = loan
        if loan:
            self.instance.loan = loan
        self.fields['date'].input_formats = ['%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%m/%d/%Y', '%d/%m/%y', '%d-%m-%y']
        if user:
            from .account_types import liability_codes
            accounts = open_accounts(user).exclude(account_type__in=liability_codes()).order_by('name')
            self.fields['account'].queryset = accounts
            if not self.is_bound:
                self.fields['account'].initial = default_account(accounts, LoanDisbursement.objects.filter(loan__user=user).order_by('-date', '-id'), 'account_id')
        if loan and not self.is_bound:
            received = loan.disbursements.filter(is_deleted=False).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
            left = Decimal(str(loan.initial_principal)) - received
            self.fields['amount'].initial = left if left > 0 else None
            self.fields['date'].initial = loan.start_date
        elif not self.is_bound:
            self.fields['date'].initial = timezone.localdate

    def clean_date(self):
        value = self.cleaned_data.get('date')
        if value and value > timezone.localdate() + timedelta(days=1):
            raise forms.ValidationError(_('The date received cannot be in the future.'))
        return value


class LoanTopUpForm(SearchableSelectFormMixin, forms.Form):
    """More borrowed on an existing loan. It adds to the loan's principal from its date; it may also add months to the
    term, start a new interest rate that day, and put the money into one of the person's accounts."""
    date = forms.DateField(label=_('Date'), widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}))
    amount = forms.DecimalField(label=_('Amount added'), min_value=Decimal('0.01'), max_digits=15, decimal_places=2,
                                widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}))
    extra_months = forms.IntegerField(label=_('Months added to the term'), required=False, min_value=0, initial=0,
                                      widget=forms.NumberInput(attrs={'class': 'form-control', 'min': 0}))
    new_rate = forms.DecimalField(label=_('New interest rate (%)'), required=False, min_value=Decimal('0'), max_value=Decimal('100'),
                                  max_digits=5, decimal_places=2,
                                  widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}))
    received_account = forms.ModelChoiceField(label=_('Received in account'), required=False, queryset=Account.objects.none(),
                                              empty_label=_("Don't add it to an account"),
                                              widget=forms.Select(attrs={'class': 'form-select searchable-select'}))
    note = forms.CharField(label=_('Note'), required=False, max_length=120,
                           widget=forms.TextInput(attrs={'class': 'form-control', 'maxlength': 120}))

    def __init__(self, *args, user=None, loan=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.loan = loan
        self.fields['date'].input_formats = ['%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%m/%d/%Y', '%d/%m/%y', '%d-%m-%y']
        if user:
            from .account_types import liability_codes
            accounts = open_accounts(user).exclude(account_type__in=liability_codes()).order_by('name')
            self.fields['received_account'].queryset = accounts
            if not self.is_bound:
                self.fields['received_account'].initial = default_account(accounts, LoanDisbursement.objects.filter(loan__user=user).order_by('-date', '-id'), 'account_id')
        if not self.is_bound:
            self.fields['date'].initial = timezone.localdate

    def clean_date(self):
        value = self.cleaned_data.get('date')
        if value and value > timezone.localdate() + timedelta(days=1):
            raise forms.ValidationError(_('A top-up cannot be dated in the future.'))
        if value and self.loan and value < self.loan.start_date:
            raise forms.ValidationError(_('A top-up cannot be dated before the loan started.'))
        return value

    def clean(self):
        cleaned = super().clean()
        extra = cleaned.get('extra_months') or 0
        if self.loan and extra and self.loan.total_duration_months + extra > 600:
            self.add_error('extra_months', _('The whole term cannot be more than 600 months.'))
        return cleaned

    def save(self):
        """Record the top-up and whatever goes with it, all or nothing. Returns the LoanTopUp."""
        from django.db import transaction
        data = self.cleaned_data
        with transaction.atomic():
            received = None
            if data.get('received_account'):
                received = LoanDisbursement.objects.create(
                    loan=self.loan, account=data['received_account'], amount=data['amount'], date=data['date'],
                    note=str(_('Top-up')))
            topup = LoanTopUp.objects.create(
                loan=self.loan, date=data['date'], amount=data['amount'], extra_months=data.get('extra_months') or 0,
                note=data.get('note') or '', disbursement=received)
            if data.get('new_rate') is not None:
                LoanInterestRate.objects.create(loan=self.loan, interest_rate=data['new_rate'], effective_date=data['date'], topup=topup)
        return topup


class LoanRepaymentForm(AccountRequiredMixin, SearchableSelectFormMixin, forms.ModelForm):
    required_account_fields = ('from_account',)
    add_to_recurring = forms.BooleanField(
        required=False,
        label=_("Make this a recurring loan repayment"),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'})
    )
    recurring_frequency = forms.ChoiceField(
        choices=[('MONTHLY', _('Monthly'))],   # (an EMI is a monthly amount)
        required=False,
        initial='MONTHLY',
        label=_("Frequency"),
        widget=forms.Select(attrs={'class': 'form-select'})
    )

    class Meta:
        model = LoanRepayment
        fields = ['from_account', 'amount', 'principal_portion', 'interest_portion', 'date']
        widgets = {
            'from_account': forms.Select(attrs={'class': 'form-select searchable-select'}),
            'amount': MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'principal_portion': MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'interest_portion': MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        loan = kwargs.pop('loan', None)
        super().__init__(*args, **kwargs)
        self.loan = loan
        if loan:
            self.instance.loan = loan
        self.fields['date'].initial = timezone.localdate
        self.fields['date'].input_formats = ['%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%m/%d/%Y', '%d/%m/%y', '%d-%m-%y']
        
        if user:
            # The accounts the plan leaves open; an entry being edited keeps the one it has
            self.fields['from_account'].queryset = open_accounts(user, keep=[self.instance.from_account_id]).order_by('created_at', 'id')

            if not self.instance.pk:
                default_account = default_payer_account(self.fields['from_account'].queryset, loan, user)
                if default_account:
                    self.fields['from_account'].initial = default_account
        
        if loan:
            # Pre-calculate a suggested split, but the amount can be changed freely.
            breakdown = self._calculate_repayment_breakdown(Decimal('0.00'), loan, use_initial_preview=True)
            if breakdown:
                self.fields['amount'].initial = breakdown['suggested_amount']
                self.fields['principal_portion'].initial = breakdown['principal_portion']
                self.fields['interest_portion'].initial = breakdown['interest_portion']

        self.fields['principal_portion'].required = False
        self.fields['interest_portion'].required = False

    def clean_date(self):
        value = self.cleaned_data.get('date')
        # A repayment is a payment that has happened: it debits the account right away.
        if value and value > timezone.localdate() + timedelta(days=1):
            raise forms.ValidationError(_('Repayment date cannot be in the future.'))
        return value

    def _calculate_repayment_breakdown(self, amount, loan, use_initial_preview=False):
        from .services import LoanService

        summary = LoanService.get_loan_summary(loan)
        annual_rate = float(LoanService.current_rate(loan))

        # EMI suggestion is useful for the initial preview only.
        basis = LoanService.emi_basis(loan)
        remaining_months = max(1, basis['months'])

        suggested_amount = LoanService.calculate_emi(float(basis['principal']), annual_rate, remaining_months)
        estimated_interest = float(LoanService.period_interest(basis['principal'], annual_rate, 'MONTHLY'))

        if use_initial_preview:
            return {
                'suggested_amount': round(suggested_amount, 2),
                'principal_portion': round(suggested_amount - estimated_interest, 2),
                'interest_portion': round(estimated_interest, 2),
            }

        try:
            amount_value = Decimal(str(amount))
        except Exception:
            return None

        interest_portion = min(amount_value, Decimal(str(estimated_interest))).quantize(Decimal('0.01'))
        principal_portion = (amount_value - interest_portion).quantize(Decimal('0.01'))
        return {
            'amount': amount_value.quantize(Decimal('0.01')),
            'principal_portion': principal_portion,
            'interest_portion': interest_portion,
        }

    def clean(self):
        cleaned_data = super().clean()
        amount = cleaned_data.get('amount')
        add_to_recurring = cleaned_data.get('add_to_recurring')
        recurring_frequency = cleaned_data.get('recurring_frequency')
        loan = self.loan

        if amount is not None and amount <= 0:
            self.add_error('amount', _("Repayment amount must be greater than zero."))

        if loan and amount is not None:
            user_principal = cleaned_data.get('principal_portion')
            user_interest = cleaned_data.get('interest_portion')
            rem_principal = Decimal(str(loan.remaining_principal)).quantize(Decimal('0.01'))

            # Validate non-negative portions if explicitly supplied
            if user_principal is not None and user_principal < 0:
                self.add_error('principal_portion', _("Principal portion cannot be negative."))
            if user_interest is not None and user_interest < 0:
                self.add_error('interest_portion', _("Interest portion cannot be negative."))

            if amount is not None and amount > 0:
                if user_principal is not None and user_principal > amount:
                    self.add_error('principal_portion', _("Principal portion cannot be more than the repayment amount."))
                if user_interest is not None and user_interest > amount:
                    self.add_error('interest_portion', _("Interest portion cannot be more than the repayment amount."))
            if self.errors.get('principal_portion') or self.errors.get('interest_portion'):
                return cleaned_data

            if user_principal is not None and user_interest is not None:
                # Ensure sum of principal + interest matches total amount
                if (user_principal + user_interest).quantize(Decimal('0.01')) != amount.quantize(Decimal('0.01')):
                    self.add_error('amount', _("Total amount must equal principal portion plus interest portion."))
            elif user_principal is not None:
                user_interest = max(Decimal('0.00'), amount - user_principal).quantize(Decimal('0.01'))
            elif user_interest is not None:
                user_principal = max(Decimal('0.00'), amount - user_interest).quantize(Decimal('0.01'))
            else:
                breakdown = self._calculate_repayment_breakdown(amount, loan)
                if breakdown:
                    amount = breakdown['amount']
                    user_principal = breakdown['principal_portion']
                    user_interest = breakdown['interest_portion']

            # Auto-cap principal portion if repayment exceeds remaining principal (e.g. paying off loan in full)
            if user_principal is not None and rem_principal > 0 and user_principal > rem_principal:
                user_principal = rem_principal
                amount = (user_principal + (user_interest or Decimal('0.00'))).quantize(Decimal('0.01'))

            cleaned_data['amount'] = amount.quantize(Decimal('0.01')) if amount is not None else amount
            cleaned_data['principal_portion'] = user_principal.quantize(Decimal('0.01')) if user_principal is not None else user_principal
            cleaned_data['interest_portion'] = user_interest.quantize(Decimal('0.01')) if user_interest is not None else user_interest

        if add_to_recurring and not recurring_frequency:
            self.add_error('recurring_frequency', _("Please select a recurring frequency."))

        return cleaned_data

class CapitalEventForm(AccountRequiredMixin, SearchableSelectFormMixin, forms.ModelForm):
    class Meta:
        model = CapitalEvent
        fields = [
            'date', 'amount', 'currency', 'account', 'subtype', 'category',
            'linked_loan', 'prepay_effect', 'note',
            'exclude_from_averages', 'exclude_from_budget', 'include_in_net_worth',
        ]
        widgets = {
            'prepay_effect': forms.RadioSelect(attrs={'class': 'form-check-input'}),
            'date': DateChipInput(),
            'amount': PrimaryMoneyInput(attrs={'class': 'form-control', 'step': '0.01', 'min': '0.01'}),
            'currency': forms.Select(attrs={'class': 'form-select'}),
            'account': forms.Select(attrs={'class': 'form-select'}),
            'subtype': ChipSelect({'id': 'id_subtype'}, primary=('large_purchase', 'loan_down_payment', 'loan_prepayment', 'medical_lump_sum', 'gift_given')),
            'category': forms.Select(attrs={'class': 'form-select', 'id': 'id_category'}),
            'linked_loan': forms.Select(attrs={'class': 'form-select', 'id': 'id_linked_loan'}),
            'note': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'exclude_from_averages': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'exclude_from_budget': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'include_in_net_worth': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        self.fields['date'].initial = timezone.localdate
        # an investment loss is made by selling a fund, never chosen by hand (the one being edited keeps its type)
        kept = self.instance.subtype if self.instance and self.instance.pk else None
        self.fields['subtype'].choices = [c for c in self.fields['subtype'].choices if c[0] != 'investment_loss' or c[0] == kept]
        # Optional category: one of the user's own categories (the ones used in budgets and reports)
        names = []
        if user:
            names = list(Category.objects.filter(user=user).order_by('name').values_list('name', flat=True))
        current = self.instance.category if self.instance and self.instance.pk else ''
        if current and current not in names:
            names.append(current)   # keep a category that has since been renamed or deleted editable
        self.fields['category'] = forms.ChoiceField(
            required=False,
            label=_('Category'),
            choices=[('', '')] + [(n, n) for n in names],
            # Shown as muted placeholder text (and cleared with the x), never as a row in the list
            widget=forms.Select(attrs={'class': 'form-select', 'id': 'id_category',
                                       'data-placeholder': str(_('Select a category'))}),
            help_text=_('Optional. Without one, it is reported under its purchase type.'),
        )
        if user:
            self.fields['currency'].initial = user.profile.currency
            # Same rule as every other money form: accounts beyond the plan limit are locked
            self.fields['account'].queryset = open_accounts(user, keep=[self.instance.account_id]).order_by('name')
            if not self.instance.pk and not self.is_bound:
                last = last_used_account(
                    self.fields['account'].queryset, CapitalEvent.objects.filter(user=user).order_by('-date', '-id'), 'account_id',
                ) or default_account(
                    self.fields['account'].queryset, Expense.objects.filter(user=user, is_deleted=False).order_by('-date', '-id'), 'account_id',
                    cash=False,
                )
                if last:
                    self.fields['account'].initial = last
            self.fields['linked_loan'].queryset = open_loans(user, keep=[self.instance.linked_loan_id]).order_by('name')
            self.fields['linked_loan'].required = False
            self.fields['linked_loan'].empty_label = _('— No linked loan —')
        self.fields['prepay_effect'].required = False
        self.fields['prepay_effect'].choices = CapitalEvent.PREPAY_EFFECT_CHOICES        # (no blank choice: a new prepayment starts on the usual one)
        if not self.is_bound and not (self.instance and self.instance.pk):
            self.fields['prepay_effect'].initial = 'term'
        lock_form(self, ('account',), ('amount', 'currency', 'date', 'subtype', 'linked_loan', 'prepay_effect', 'include_in_net_worth'))

    def clean(self):
        cleaned = super().clean()
        # What a prepayment does to the loan only means something for a prepayment of a loan
        if cleaned.get('subtype') != 'loan_prepayment' or not cleaned.get('linked_loan'):
            cleaned['prepay_effect'] = ''
        return cleaned

    def clean_amount(self):
        amount = self.cleaned_data.get('amount')
        if amount is not None and amount <= 0:
            raise forms.ValidationError(_("Amount must be greater than zero."))
        return amount

    def clean_date(self):
        value = self.cleaned_data.get('date')
        # A capital event is a payment that has happened: it moves the account balance right away.
        # One day of slack so users ahead of the server's timezone can still log "today".
        if value and value > timezone.localdate() + timedelta(days=1):
            raise forms.ValidationError(_('Big purchase date cannot be in the future.'))
        return value


class HoldingForm(forms.ModelForm):
    class Meta:
        model = Holding
        fields = ['instrument_name', 'instrument_type', 'units', 'avg_cost', 'currency', 'scheme_code', 'isin']
        widgets = {
            'instrument_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. HDFC Top 100 Fund'}),
            'instrument_type': forms.Select(attrs={'class': 'form-select'}),
            'units': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.000001', 'placeholder': '0.00'}),
            'avg_cost': PrimaryMoneyInput(attrs={'class': 'form-control', 'step': '0.01', 'placeholder': '0.00'}),
            'currency': forms.Select(attrs={'class': 'form-select'}),
            'scheme_code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 101234'}),
            'isin': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Optional ISIN'}),
        }

    def clean_units(self):
        units = self.cleaned_data.get('units')
        if units is not None and units < 0:
            raise forms.ValidationError(_('Units cannot be negative.'))
        return units

    def clean_avg_cost(self):
        avg_cost = self.cleaned_data.get('avg_cost')
        if avg_cost is not None and avg_cost < 0:
            raise forms.ValidationError(_('Average cost cannot be negative.'))
        return avg_cost

    def clean_isin(self):
        isin = (self.cleaned_data.get('isin') or '').strip().upper()
        if not isin:
            return None
        if not re.fullmatch(r'[A-Z]{2}[A-Z0-9]{9}[0-9]', isin):
            raise forms.ValidationError(_('Enter a valid 12-character ISIN (e.g. INF179K01VQ6).'))
        return isin


class AccountReconcileForm(forms.Form):
    """Statement details a user checks an account's balance against.

    A card, pay later or overdraft is asked what was owed, as the account form asks it, and it is held below zero."""

    def __init__(self, *args, account=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.owed = bool(account and AccountForm._is_owed(account.account_type))
        if self.owed:
            self.fields['statement_balance'].label = _('How much did you owe that day?')
            self.fields['statement_balance'].help_text = _('The total due on the statement. If you had paid too much, put a minus before the amount.')

    def clean_statement_balance(self):
        value = self.cleaned_data['statement_balance']
        # ('balance_owed' is on the page that asks what was owed: the second step, and a page left open from before, send the balance)
        return -value if self.owed and self.data.get('balance_owed') else value

    statement_date = forms.DateField(
        label=_('Statement date'),
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
        help_text=_('The date your bank statement or app shows the balance for.'),
    )
    statement_balance = forms.DecimalField(
        label=_('Balance on the statement'),
        max_digits=15,
        decimal_places=2,
        widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}),
        help_text=_('Enter it the way this app shows the account: money you owe on a credit card is negative.'),
    )
    note = forms.CharField(
        label=_('Note'),
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('Optional, e.g. "March statement"')}),
    )

    def clean_statement_date(self):
        value = self.cleaned_data['statement_date']
        if value > timezone.localdate():
            raise forms.ValidationError(_('The statement date cannot be in the future.'))
        return value

from __future__ import annotations

from decimal import Decimal

from django import forms
from django.utils.translation import gettext_lazy as _

from ..models import Account, PhysicalAsset, RecurringTransaction
from ..forms import MoneyInput
from ..plan_locks import open_accounts
from ..services_recurring import RecurringService
from .base import CreateStep, Flow, FlowSnapshot, FlowWizardStep, UniqueAccountNameMixin, default_funding_account, FlowFieldLabels
from .registry import register_flow


class InsuranceFlowForm(FlowFieldLabels, UniqueAccountNameMixin, forms.Form):
    name = forms.CharField(widget=forms.TextInput(attrs={'class': 'form-control'}), help_text=_('Policy or plan name.'))
    policy_type = forms.ChoiceField(choices=PhysicalAsset.POLICY_TYPE_SHORT_CHOICES, initial='PROTECTION', required=False, widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('Term and health cover is a cost, not an asset. Choose Savings / endowment only if the policy pays back on maturity: its premiums then count as its value.'))
    premium_amount = forms.DecimalField(min_value=Decimal('0.01'), max_digits=15, decimal_places=2, widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}), help_text=_('Amount of each premium payment.'))
    premium_frequency = forms.ChoiceField(choices=PhysicalAsset.PREMIUM_FREQUENCY_CHOICES, initial='ANNUAL', widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('How often the premium is paid.'))
    policy_number = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}), help_text=_('Optional policy reference number.'))
    sum_assured = forms.DecimalField(required=False, min_value=Decimal('0.00'), max_digits=15, decimal_places=2, widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}), help_text=_('Optional coverage / sum assured amount.'))
    premium_payment_account = forms.ModelChoiceField(queryset=Account.objects.none(), widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('Account used to pay premiums.'))
    start_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}), help_text=_('Date the policy tracking starts.'))
    create_historical_entries = forms.BooleanField(required=False, initial=False, widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}), help_text=_('If start date is in the past, create past due entries immediately.'))

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        if user:
            accounts = open_accounts(user).order_by('name')
            self.fields['premium_payment_account'].queryset = accounts
            if not self.is_bound:           # (a POST does not need the starting value)
                self.fields['premium_payment_account'].initial = default_funding_account(accounts)
            if not accounts.exists():
                self.fields['premium_payment_account'].help_text = _('No active accounts found. <a href="/accounts/add/" target="_blank" class="fw-semibold text-decoration-underline">Add an account</a>.')


from django.urls import reverse


@register_flow
class InsuranceFlow(Flow):
    key = 'insurance'
    label = _('Insurance')
    title = _('I bought insurance')
    description = _('Policy details and the premium that renews on its own.')
    category = 'bills'
    icon = 'bi-shield-check'
    tags = [_('Policy'), _('Premium reminder')]
    estimated_time = _('About 1 min')
    creates = [
        _('Policy asset record'),
        _('Recurring premium payment'),
    ]
    limit_map = {
        'accounts': Account,
        'recurring_transactions': RecurringTransaction,
    }
    form_class = InsuranceFlowForm
    wizard_steps = [
        FlowWizardStep('policy_details', _('Policy details'), ['name', 'policy_type', 'policy_number', 'sum_assured'], _('Basic policy information for your records.')),
        FlowWizardStep('premium_schedule', _('Premium schedule'), ['premium_amount', 'premium_frequency', 'premium_payment_account', 'start_date', 'create_historical_entries'], _('How and when premiums should be tracked.')),
    ]

    def is_configured(self, user, snapshot: FlowSnapshot | None = None) -> bool:
        if snapshot is None:
            snapshot = FlowSnapshot.for_user(user)
        return 'INSURANCE' in snapshot.asset_classes or 'LIFE_INSURANCE' in snapshot.account_types

    def get_edit_url(self, user) -> str:
        return reverse('account-list')

    def derive(self, cleaned_data) -> dict:
        data = dict(cleaned_data)
        data['premium_amount'] = Decimal(str(data.get('premium_amount') or 0))
        data['currency'] = data['premium_payment_account'].currency if data.get('premium_payment_account') else data['user'].profile.currency
        return data

    def plan(self, data) -> list[CreateStep]:
        rec_freq = _premium_to_recurring_frequency(data.get('premium_frequency'))
        create_historical = data.get('create_historical_entries', False)
        last_processed = None if create_historical else RecurringService.last_due_before_today(data['start_date'], rec_freq)
        asset = CreateStep(
            PhysicalAsset,
            {
                'user': data['user'],
                'name': data['name'],
                'asset_class': 'INSURANCE',
                'policy_type': data.get('policy_type') or 'PROTECTION',
                'policy_number': data.get('policy_number') or '',
                'premium_amount': data.get('premium_amount'),
                'premium_frequency': data.get('premium_frequency'),
                'policy_start_date': data['start_date'],
                'sum_assured': data.get('sum_assured'),
                'currency': data['currency'],
            },
            key='asset',
        )
        account = CreateStep(
            Account,
            {
                'user': data['user'],
                'name': data['name'],
                'account_type': 'LIFE_INSURANCE',
                'balance': Decimal('0.00'),
                'currency': data['currency'],
                'linked_physical_asset': '$asset',
                'is_active': True,
            },
            key='insurance_account',
        )
        recurring = CreateStep(
            RecurringTransaction,
            {
                'user': data['user'],
                'transaction_type': 'INSURANCE_PREMIUM',
                'amount': data['premium_amount'],
                'currency': data['currency'],
                'account': data['premium_payment_account'],
                'physical_asset': '$asset',
                'frequency': rec_freq,
                'start_date': data['start_date'],
                'last_processed_date': last_processed,
                'description': _('%(name)s premium') % {'name': data['name']},
                'is_active': True,
            },
            key='premium',
        )
        return [asset, account, recurring]

    def preview(self, user, cleaned_data) -> dict:
        data = self.derive({**cleaned_data, 'user': user})
        steps = self.plan(data)
        warnings = self.check_limits(user, steps)
        annual_factor = {
            'ANNUAL': 1,
            'SEMI_ANNUAL': 2,
            'QUARTERLY': 4,
            'MONTHLY': 12,
        }.get(data.get('premium_frequency'), 1)
        return {
            'headline': float(data['premium_amount']) * annual_factor,
            'bullets': [
                _('Creates an insurance policy, linked account, and premium schedule'),
            ],
            'warnings': warnings,
        }


def _premium_to_recurring_frequency(premium_frequency: str) -> str:
    return {
        'ANNUAL': 'YEARLY',
        'SEMI_ANNUAL': 'SEMIANNUALLY',
        'QUARTERLY': 'QUARTERLY',
        'MONTHLY': 'MONTHLY',
    }.get(premium_frequency or 'ANNUAL', 'YEARLY')

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.utils import timezone
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from finance_tracker.plans import get_limit

from ..models import CURRENCY_CHOICES, Account, CapitalEvent, Loan, LoanDisbursement, LoanInterestRate, RecurringTransaction
from ..chip_select import ChipSelect
from ..forms import MoneyInput
from ..plan_locks import open_accounts
from ..services import LoanService
from ..services_recurring import RecurringService
from .base import CreateStep, Flow, FlowAddon, FlowSnapshot, FlowWizardStep, default_funding_account
from .registry import register_flow


class NewLoanFlowForm(forms.Form):
    loan_type = forms.ChoiceField(label=_('Loan type'), choices=Loan.LOAN_TYPES, required=False, initial='PERSONAL', widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('Choose the loan category so reports and reminders stay consistent.'))
    repayment_type = forms.ChoiceField(label=_('Repayment type'), choices=Loan.REPAYMENT_TYPE_CHOICES, initial='EMI', widget=forms.Select(attrs={'class': 'form-select'}), help_text=format_lazy('{} <details class="d-inline"><summary class="d-inline text-primary">{}</summary><div class="mt-1"><strong>{}</strong>: {}<br><strong>{}</strong>: {}<br><strong>{}</strong>: {}</div></details>', _('Most home, car and personal loans are EMI Amortizing.'), _('What do these mean?'), _('EMI Amortizing'), _('the same amount every month, part interest and part of the loan itself.'), _('Interest Only'), _('you pay only the interest each month and the whole loan at the end. Common for gold loans.'), _('Bullet Repayment'), _('the whole loan is paid back in one go at the end. It is tracked like Interest Only, with the interest each month.')))
    name = forms.CharField(label=_('Name'), widget=forms.TextInput(attrs={'class': 'form-control'}), help_text=_('A clear label for this loan in dashboards and reports.'))
    currency = forms.ChoiceField(choices=CURRENCY_CHOICES, required=False, label=_('Currency'), widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('The currency the loan is in. Defaults to your profile currency.'))
    principal = forms.DecimalField(label=_('Principal'), min_value=Decimal('0.01'), max_digits=15, decimal_places=2, widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01', 'placeholder': '5,00,000'}), help_text=_('The amount the lender gave you. Leave out any down payment.'))
    annual_rate = forms.DecimalField(label=_('Annual rate (%)'), min_value=Decimal('0.00'), max_value=Decimal('100'), max_digits=7, decimal_places=2, widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'placeholder': '9.5'}), help_text=_('Nominal annual interest rate for EMI estimation.'))
    tenure_months = forms.IntegerField(label=_('Tenure (months)'), min_value=1, max_value=600, widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': '60'}), help_text=_('How long the repayment runs in months.'))
    start_date = forms.DateField(label=_('Start date'), widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}), help_text=_('The date the loan tracking starts.'))
    loan_payout = forms.ChoiceField(
        choices=[('ALL', _('All at once')), ('STAGES', _('In stages'))], required=False, initial='ALL', label=_('How is the money paid out?'),
        widget=ChipSelect({'id': 'id_loan_payout'}),
        help_text=_('Banks often pay a loan out in stages as the work progresses. You then pay interest only on what has been paid out so far (pre-EMI interest) until the full EMI starts.'))
    first_payout_amount = forms.DecimalField(required=False, min_value=Decimal('0.01'), max_digits=15, decimal_places=2, label=_('Amount paid out so far'), widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}), help_text=_('Record the later payouts from the loan page as they arrive. Each is added to that account, not counted as income.'))
    pre_emi_auto = forms.BooleanField(required=False, initial=True, label=_('Post the interest every month'), widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}), help_text=_("Each month's interest is added by itself, worked out from the days each amount was out. You can change any month to the bank's figure."))
    pre_emi_day = forms.IntegerField(required=False, min_value=1, max_value=31, initial=5, label=_('Interest day of the month'), widget=forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 31}), help_text=_('The day the bank takes the interest each month.'))
    emi_start_date = forms.DateField(required=False, label=_('Full EMI starts on'), widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}), help_text=_('The first date the full EMI is due. Until then you pay interest only.'))
    tenure_from = forms.ChoiceField(choices=[('EMI', _('The first full EMI')), ('START', _('The loan start date'))], required=False, initial='EMI', label=_('Tenure counts from'), widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('Most banks count the tenure from the first full EMI, so 180 months means 180 EMIs. Choose the loan start date if your sanction letter counts it from there.'))
    pre_emi_account = forms.ModelChoiceField(queryset=Account.objects.none(), required=False, label=_('Pay interest from'), widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('The account the pre-EMI interest is paid from.'))
    record_loan_received = forms.BooleanField(required=False, initial=True, label=_('Add the loan amount to an account'), widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}), help_text=_('Turn on if the lender paid the money into one of your accounts. It is added to that balance, not counted as income.'))
    loan_received_account = forms.ModelChoiceField(queryset=Account.objects.none(), required=False, label=_('Received in account'), widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('The account the loan amount was paid into.'))
    create_repayment_schedule = forms.BooleanField(label=_('Create repayment schedule'), required=False, initial=True, widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}), help_text=_('Create a recurring repayment schedule for this loan.'))
    payment_account = forms.ModelChoiceField(label=_('Payment account'), queryset=Account.objects.none(), required=False, widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('The account that will be used for loan repayments.'))
    repayment_amount = forms.DecimalField(label=_('Repayment amount'), required=False, min_value=Decimal('0.01'), max_digits=15, decimal_places=2, widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}), help_text=_('Optional override amount per repayment. Leave blank to use calculated EMI.'))
    repayment_frequency = forms.ChoiceField(label=_('Repayment frequency'), choices=[('MONTHLY', _('Monthly'))], required=False, initial='MONTHLY', widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('How often the repayment should be posted.'))
    repayment_start_date = forms.DateField(label=_('Repayment start date'), required=False, widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}), help_text=_('Optional repayment start date. Defaults to first EMI date or loan start date.'))
    create_historical_entries = forms.BooleanField(label=_('Create historical entries'), required=False, initial=False, widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}), help_text=_('If the start date is in the past, add the EMIs that were already due now, so the balance is where it is today. Without this they are left out.'))
    repayment_is_active = forms.BooleanField(label=_('Repayment is active'), required=False, initial=True, widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}), help_text=_('Keep this schedule active for auto-posting.'))
    mid_tenure = forms.BooleanField(label=_("Part of this loan is already repaid"), required=False, widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}), help_text=_('Enable if this loan already had principal repaid before you start tracking.'))
    opening_paid_principal = forms.DecimalField(label=_('Opening paid principal'), required=False, min_value=Decimal('0.00'), max_digits=15, decimal_places=2, widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}), help_text=_('Principal already paid before tracking begins.'))
    first_emi_date = forms.DateField(label=_('First EMI date'), required=False, widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}), help_text=_('Optional EMI start date if the first repayment is not on the loan start date.'))
    include_down_payment = forms.BooleanField(label=_('Include down payment'), required=False, widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}), help_text=_('Enable if you made a down payment at purchase time.'))
    down_payment_amount = forms.DecimalField(label=_('Down payment amount'), required=False, min_value=Decimal('0.00'), max_digits=15, decimal_places=2, widget=MoneyInput(attrs={'class': 'form-control', 'step': '0.01'}), help_text=_('Cash paid upfront toward the purchase. It goes to the seller, so it does not lower the loan.'))
    down_payment_account = forms.ModelChoiceField(label=_('Down payment account'), queryset=Account.objects.none(), required=False, widget=forms.Select(attrs={'class': 'form-select'}), help_text=_('The account from which the down payment was made.'))
    custom_note = forms.CharField(label=_('Custom note'), max_length=255, required=False, widget=forms.TextInput(attrs={'class': 'form-control'}), help_text=_('Optional custom note for the down payment event.'))

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        from ..models import Account

        if user:
            accounts = open_accounts(user).order_by('name')
            self.fields['payment_account'].queryset = accounts
            self.fields['down_payment_account'].queryset = accounts
            self.fields['loan_received_account'].queryset = accounts
            self.fields['pre_emi_account'].queryset = accounts
            if not self.is_bound:           # (a POST does not need the starting value)
                self.fields['currency'].initial = getattr(getattr(user, 'profile', None), 'currency', '₹') or '₹'
                cash_default = default_funding_account(accounts)
                self.fields['payment_account'].initial = cash_default
                self.fields['down_payment_account'].initial = cash_default
                self.fields['loan_received_account'].initial = cash_default
                self.fields['pre_emi_account'].initial = cash_default
            if not accounts.exists():
                self.fields['payment_account'].help_text = _('No active accounts found. <a href="/accounts/add/" target="_blank" class="fw-semibold text-decoration-underline">Add an account</a>.')
        else:
            self.fields['payment_account'].queryset = Account.objects.none()
            self.fields['down_payment_account'].queryset = Account.objects.none()
            self.fields['loan_received_account'].queryset = Account.objects.none()
            self.fields['pre_emi_account'].queryset = Account.objects.none()

    def clean(self):
        cleaned = super().clean()
        staged = cleaned.get('loan_payout') == 'STAGES'
        if staged:
            if cleaned.get('mid_tenure'):
                self.add_error('mid_tenure', _('A loan paid out in stages cannot also be a mid-tenure entry. Turn one of them off.'))
            principal, start = cleaned.get('principal'), cleaned.get('start_date')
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
            cleaned['record_loan_received'] = True           # (a loan paid out in stages always has the first stage received)
        if cleaned.get('mid_tenure'):
            # A loan taken long ago: the money reached the account then, and is already in its balance
            cleaned['record_loan_received'] = False
            cleaned['loan_received_account'] = None
        elif cleaned.get('record_loan_received') and not cleaned.get('loan_received_account'):
            self.add_error('loan_received_account', _('Select the account the loan amount was paid into.'))
        if cleaned.get('mid_tenure') and not cleaned.get('opening_paid_principal'):
            self.add_error('opening_paid_principal', _('Enter the principal already paid before tracking started.'))
        if cleaned.get('include_down_payment') and not cleaned.get('down_payment_amount'):
            self.add_error('down_payment_amount', _('Enter the down payment amount.'))
        if cleaned.get('include_down_payment') and not cleaned.get('down_payment_account'):
            self.add_error('down_payment_account', _('Select the account the down payment was paid from.'))
        principal = cleaned.get('principal')
        opening_paid = cleaned.get('opening_paid_principal')
        if cleaned.get('mid_tenure') and principal is not None and opening_paid and opening_paid >= principal:
            self.add_error('opening_paid_principal', _('Principal already paid must be less than the loan principal.'))
        schedule_enabled = cleaned.get('create_repayment_schedule', True)
        if schedule_enabled and not cleaned.get('payment_account'):
            self.add_error('payment_account', _('Select the account used to pay the loan repayment.'))
        if (
            schedule_enabled
            and not cleaned.get('repayment_amount')
            and principal is not None
            and cleaned.get('annual_rate') is not None
            and cleaned.get('tenure_months')
            and LoanService.calculate_repayment(principal, cleaned['annual_rate'], cleaned['tenure_months'], cleaned.get('repayment_type') or 'EMI') <= 0
        ):
            self.add_error('repayment_amount', _('The calculated repayment is zero. Enter the repayment amount to schedule.'))
        return cleaned


from django.urls import reverse


@register_flow
class NewLoanFlow(Flow):
    key = 'loan'
    label = _('Loan')
    title = _('I took a loan')
    description = _('Home, car or personal. Add it once and EMIs track themselves.')
    category = 'debt'
    icon = 'bi-house'
    tags = [_('Loan'), _('Repayment plan'), _('Monthly EMI')]
    estimated_time = _('About 2 min')
    creates = [
        _('Loan account with balance and rate'),
        _('The amount received, added to your account'),
        _('Repayment schedule'),
        _('Recurring EMI transaction'),
    ]
    limit_map = {
        'loans': Loan,
        'recurring_transactions': RecurringTransaction,
    }
    form_class = NewLoanFlowForm
    addons = {
        'mid_tenure': FlowAddon('mid_tenure', _('Mid-Tenure Entry'), ['opening_paid_principal', 'first_emi_date']),
        'down_payment': FlowAddon('down_payment', _('Down Payment'), ['down_payment_amount', 'down_payment_account', 'custom_note']),
    }
    conditional_fields = {
        'loan_received_account': 'record_loan_received', 'pre_emi_account': 'pre_emi_auto',
        'payment_account': 'create_repayment_schedule', 'repayment_amount': 'create_repayment_schedule',
        'repayment_frequency': 'create_repayment_schedule', 'repayment_start_date': 'create_repayment_schedule',
        'repayment_is_active': 'create_repayment_schedule',
        'opening_paid_principal': 'mid_tenure', 'first_emi_date': 'mid_tenure',
        'down_payment_amount': 'include_down_payment', 'down_payment_account': 'include_down_payment',
        'custom_note': 'include_down_payment',
    }
    wizard_steps = [
        FlowWizardStep('loan_basics', _('Loan basics'), ['loan_type', 'repayment_type', 'name', 'currency', 'principal', 'annual_rate', 'tenure_months', 'start_date', 'loan_payout', 'record_loan_received', 'loan_received_account'], _('Core loan details for principal, rate, and tenure.')),
        FlowWizardStep('loan_pre_emi', _('Payout and pre-EMI'), ['first_payout_amount', 'pre_emi_auto', 'pre_emi_day', 'emi_start_date', 'tenure_from', 'pre_emi_account'], _('For a loan the lender pays out in stages: you pay interest only, on what has been paid out so far, until the full EMI starts.')),
        FlowWizardStep('loan_repayment', _('Repayment schedule'), ['create_repayment_schedule', 'payment_account', 'repayment_amount', 'repayment_frequency', 'repayment_start_date', 'create_historical_entries', 'repayment_is_active'], _('Control if and how recurring loan repayments should be created.')),
        FlowWizardStep('loan_adjustments', _('Adjustments'), ['mid_tenure', 'opening_paid_principal', 'first_emi_date', 'include_down_payment', 'down_payment_amount', 'down_payment_account', 'custom_note'], _('Optional fields for already-started loans or upfront payments.')),
    ]

    def step_applies(self, step, cleaned_data) -> bool:
        if step.key == 'loan_pre_emi':
            return cleaned_data.get('loan_payout') == 'STAGES'
        return True

    def is_configured(self, user, snapshot: FlowSnapshot | None = None) -> bool:
        if snapshot is None:
            snapshot = FlowSnapshot.for_user(user)
        return snapshot.has_active_loan

    def get_edit_url(self, user) -> str:
        return reverse('loan-list')

    def derive(self, cleaned_data) -> dict:
        data = dict(cleaned_data)
        data['repayment_type'] = data.get('repayment_type') or 'EMI'
        data['annual_rate'] = Decimal(str(data.get('annual_rate') or 0))
        data['principal'] = Decimal(str(data.get('principal') or 0))
        data['tenure_months'] = int(data.get('tenure_months') or 0)
        data['start_date'] = data.get('start_date') or timezone.localdate()
        data['name'] = data.get('name') or _('Loan')
        # (a loan paid out in stages: only the months from the full EMI start to the end of the term are EMIs)
        staged = data.get('loan_payout') == 'STAGES' and data.get('emi_start_date')
        data['emi_tenure'] = LoanService.staged_emi_months(data['start_date'], data['tenure_months'], data['emi_start_date'], data.get('tenure_from') or 'EMI') if staged else data['tenure_months']
        # (the lender works the EMI out on what has been paid out so far, and re-works it as each later stage arrives)
        data['emi_principal'] = Decimal(str(data.get('first_payout_amount') or data['principal'])) if staged else data['principal']
        data['payment_account'] = data.get('payment_account')
        data['create_repayment_schedule'] = data.get('create_repayment_schedule', True)
        if data.get('repayment_amount') is not None:
            data['repayment_amount'] = Decimal(str(data.get('repayment_amount') or 0))
        user = data.get('user')
        data['currency'] = data.get('currency') or (
            data['payment_account'].currency
            if data.get('payment_account')
            else (getattr(getattr(user, 'profile', None), 'currency', '₹') if user else '₹')
        )
        return data

    def plan(self, data) -> list[CreateStep]:
        start_date = data['start_date']
        staged = data.get('loan_payout') == 'STAGES'
        # A loan paid out in stages pays interest only until the full EMI starts: the EMI schedule begins then
        repayment_start = data.get('repayment_start_date') or data.get('first_emi_date') or (data.get('emi_start_date') if staged else None) or start_date
        repayment_frequency = data.get('repayment_frequency') or 'MONTHLY'
        repayment_type = data.get('repayment_type') or 'EMI'
        emi = Decimal(str(LoanService.calculate_repayment(data.get('emi_principal') or data['principal'], data['annual_rate'], data.get('emi_tenure') or data['tenure_months'], repayment_type)))
        repayment_amount = data.get('repayment_amount') or emi
        create_historical = data.get('create_historical_entries', False)
        last_processed = None if create_historical else RecurringService.last_due_before_today(repayment_start, repayment_frequency)
        steps = [
            CreateStep(
                Loan,
                {
                    'user': data['user'],
                    'name': data['name'],
                    'loan_type': data.get('loan_type') or 'PERSONAL',
                    'repayment_type': repayment_type,
                    'initial_principal': data['principal'],
                    'opening_paid_principal': data.get('opening_paid_principal') or Decimal('0.00'),
                    'duration_months': data['tenure_months'],
                    'start_date': start_date,
                    'currency': data['currency'],
                    **({'pre_emi_enabled': True, 'emi_start_date': data.get('emi_start_date'), 'pre_emi_day': data.get('pre_emi_day'), 'tenure_from': data.get('tenure_from') or 'EMI',
                        'pre_emi_account': data.get('pre_emi_account') if data.get('pre_emi_auto') else None} if staged else {}),
                },
                key='loan',
            ),
            CreateStep(
                LoanInterestRate,
                {
                    'loan': '$loan',
                    'interest_rate': data['annual_rate'],
                    'effective_date': start_date,
                },
                key='rate',
            ),
            CreateStep(
                RecurringTransaction,
                {
                    'user': data['user'],
                    'transaction_type': 'LOAN',
                    'amount': repayment_amount,
                    'currency': data['currency'],
                    'account': data['payment_account'],
                    'loan': '$loan',
                    'frequency': repayment_frequency,
                    'start_date': repayment_start,
                    'last_processed_date': last_processed,
                    'description': _('Loan EMI: %(name)s') % {'name': data['name']},
                    'is_active': data.get('repayment_is_active', True),
                },
                key='emi',
                condition=data.get('create_repayment_schedule', True),
            ),
        ]

        if data.get('record_loan_received') and data.get('loan_received_account') and not data.get('mid_tenure'):
            steps.append(
                CreateStep(
                    LoanDisbursement,
                    {
                        'loan': '$loan',
                        'account': data['loan_received_account'],
                        'amount': (data.get('first_payout_amount') or data['principal']) if staged else data['principal'],
                        'date': start_date,
                        'note': _('Loan amount received'),
                    },
                    key='received',
                )
            )

        if data.get('include_down_payment') and data.get('down_payment_amount'):
            default_note = _('Loan down payment for %(name)s') % {'name': data['name']}
            note = data.get('custom_note') or default_note
            steps.append(
                CreateStep(
                    CapitalEvent,
                    {
                        'user': data['user'],
                        'amount': data['down_payment_amount'],
                        'date': start_date,
                        'subtype': 'loan_down_payment',
                        'note': note,
                        'linked_loan': '$loan',
                        'currency': data['currency'],
                        'account': data.get('down_payment_account'),
                    },
                    key='down_payment',
                )
            )

        return steps

    @staticmethod
    def _past_emi_count(start, frequency, today):
        """How many scheduled EMIs fall between the schedule's start and today (monthly counting; a close estimate otherwise)."""
        from dateutil.relativedelta import relativedelta
        step = {'WEEKLY': relativedelta(weeks=1), 'YEARLY': relativedelta(years=1), 'QUARTERLY': relativedelta(months=3)}.get(frequency, relativedelta(months=1))
        count, when = 0, start
        while when <= today and count < 600:
            count += 1
            when = start + step * count
        return count

    def preview(self, user, cleaned_data) -> dict:
        data = self.derive({**cleaned_data, 'user': user})
        steps = self.plan(data)
        warnings = self.check_limits(user, steps)
        principal = Decimal(str(data.get('principal') or 0))
        annual_rate = Decimal(str(data.get('annual_rate') or 0))
        tenure = int(data.get('emi_tenure') or data.get('tenure_months') or 1)
        repayment_type = data.get('repayment_type') or 'EMI'
        headline = LoanService.calculate_repayment(Decimal(str(data.get('emi_principal') or principal)), annual_rate, tenure, repayment_type)
        schedule_enabled = cleaned_data.get('create_repayment_schedule', True)
        return {
            'headline': headline,
            'bullets': [
                _('Creates a loan account and interest rate'),
                _('Creates a recurring EMI schedule') if schedule_enabled else _('Skips recurring schedule creation'),
                *([_('Adds the loan amount to %(account)s') % {'account': data['loan_received_account'].name}]
                  if data.get('record_loan_received') and data.get('loan_received_account') and not data.get('mid_tenure')
                  and data.get('loan_payout') != 'STAGES' else []),
                *([_('Adds the first payout to %(account)s') % {'account': data['loan_received_account'].name}]
                  if data.get('loan_payout') == 'STAGES' and data.get('loan_received_account') else []),
                *([_('Posts interest only each month until the full EMI starts on %(date)s') % {'date': data['emi_start_date']}]
                  if data.get('loan_payout') == 'STAGES' and data.get('emi_start_date') and data.get('pre_emi_auto') else []),
            ],
            'warnings': warnings,
        }



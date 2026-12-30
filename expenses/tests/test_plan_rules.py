"""finance_tracker/plans.py is the one place for plan limits: the pages say what it says and the app does what it says. And what
happens to each kind of record when a person's plan drops."""
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from expenses import plan_locks
from expenses.forms import (
    AccountForm, CapitalEventForm, ExpenseForm, GoalContributionForm, IncomeForm, LoanRepaymentForm, RecurringTransactionForm,
    TransferForm,
)
from expenses.models import (
    Account, Category, Expense, GoalContribution, Holding, HoldingTransaction, Income, Loan, LoanRepayment, RecurringTransaction,
    SavingsGoal, Transfer,
)
from finance_tracker import plans
from finance_tracker.plans import PLAN_DETAILS, get_limit

User = get_user_model()
TIERS = ('FREE', 'PLUS', 'PRO')


def limit(tier, **changes):
    """Change numbers in the plan table for one test."""
    return patch.dict(PLAN_DETAILS[tier]['limits'], changes)


def person(name, tier='PRO'):
    user = User.objects.create_user(username=name, email=f'{name}@example.com', password='x')
    profile = user.profile
    profile.has_seen_tutorial = True
    profile.save()
    move_to(user, tier)
    return user


def move_to(user, tier):
    """The person's plan becomes `tier` (a paid one runs for a month)."""
    profile = user.profile
    profile.tier = tier
    profile.is_lifetime = False
    profile.subscription_end_date = timezone.now() + timedelta(days=30) if tier != 'FREE' else None
    profile.save()
    cache.clear()
    fresh = User.objects.get(pk=user.pk)
    user.__dict__.update(fresh.__dict__)
    return user


class PagesFollowThePlanFileTests(TestCase):
    PAGES = ('pricing', 'landing')

    def html(self, page):
        return self.client.get(reverse(page)).content.decode()

    def test_each_card_lists_exactly_what_the_file_says(self):
        for page in self.PAGES:
            lists = re.findall(r'<ul class="feature-list">(.*?)</ul>', self.html(page), re.S)
            self.assertEqual(len(lists), 3, page)
            for tier, found in zip(TIERS, lists):
                lines = [' '.join(x.split()).replace('&amp;', '&') for x in re.findall(r'<span>(.*?)</span>', found, re.S)]
                want = plans.plan_features(tier, ai=settings.MCP_ENABLED and not settings.MCP_ALLOWED_USER_IDS)
                self.assertEqual(lines[:-1], want[:-1], (page, tier))
                self.assertTrue(lines[-1].endswith(want[-1]), (page, tier))

    def test_the_lines_people_see_today(self):
        self.assertEqual(plans.plan_features('FREE'), [
            '90 expenses / month', '2 accounts · 2 recurring', '5 budget categories · 1 goal',
            'Net worth, with 2 months of history', 'Insights on every page', 'Community support'])
        self.assertEqual(plans.plan_features('PLUS'), [
            'Unlimited expenses', '10 accounts · 1 loan · 5 recurring', '15 budget categories · 5 goals',
            'Net worth, with 6 months of history', 'Year in Review + alert emails', 'Email support'])
        self.assertEqual(plans.plan_features('PRO', ai=True), [
            'Unlimited accounts, loans, recurring', 'Unlimited budget categories & goals', 'Full net worth history',
            'Year in Review + alert emails', 'Weekly insights email', 'Family sharing for up to 5 people',
            'Connect Claude or ChatGPT', 'Priority support'])

    def test_changing_the_file_changes_both_pages(self):
        with limit('FREE', accounts=3, expenses_per_month=70), limit('PLUS', loans=4, year_in_review=False, budget_categories=-1), \
                limit('PRO', weekly_email=False, ai_connection=False):
            for page in self.PAGES:
                html = self.html(page)
                for text in ('70 expenses / month', '3 accounts · 2 recurring', '10 accounts · 4 loans · 5 recurring',
                             'Unlimited budget categories · 5 goals', '<span>Alert emails</span>'):
                    self.assertIn(text, html, page)
                self.assertNotIn('Weekly insights email', html)

    def test_prices_on_both_pages_come_from_the_file(self):
        with patch.dict(PLAN_DETAILS['PLUS'], price_monthly=61, price_yearly=611), \
                patch.dict(PLAN_DETAILS['PRO'], price_monthly=122, price_yearly=1222):
            for page in self.PAGES:
                html = self.html(page)
                for text in ('or ₹61/mo', 'or ₹611/yr', 'or ₹122/mo', 'or ₹1222/yr'):
                    self.assertIn(text, html, page)
                for old in ('₹49', '₹499<', '₹99/', '₹999'):
                    self.assertNotIn(old, html, page)

    def test_the_family_size_written_in_sentences_is_the_real_one(self):
        # ("Up to five people" on the home page and the features page is a sentence, not a number the page can fill in)
        self.assertEqual(get_limit('PRO', 'family_members'), 5)

    def test_the_guide_table_agrees_with_the_file(self):
        text = (Path(settings.BASE_DIR) / 'guide-src/23-plans-and-billing/index.md').read_text()
        rows = {}
        for line in text.splitlines():
            cells = [c.strip() for c in line.strip('|').split('|')]
            if len(cells) == 4:
                rows[re.sub(r'\[([^]]*)\]\([^)]*\)', r'\1', cells[0])] = cells[1:]

        def number(value):
            return 'Unlimited' if value == -1 else str(value)

        def yes(value):
            return 'Yes' if value else 'No'
        shown = {
            'Expenses per month': ('expenses_per_month', number), 'Active accounts': ('accounts', number),
            'Budget categories': ('budget_categories', number), 'Savings goals': ('savings_goals', number),
            'Active subscriptions (recurring)': ('recurring_transactions', number),
            'Loans': ('loans', lambda n: {0: 'Not included', 1: '1 active loan'}.get(n) or number(n)),
            'Net worth history': ('net_worth_history', lambda n: 'Full' if n == -1 else f'{n} months'),
            'Alert emails': ('email_notifications', yes), 'Year in Review': ('year_in_review', yes),
            'Weekly insights email': ('weekly_email', yes), 'Connect Claude or ChatGPT': ('ai_connection', yes),
            'Family sharing': ('family_members', lambda n: 'Yes, for every member' if n else 'No'),
        }
        for name, (key, words) in shown.items():
            self.assertEqual(rows.get(name), [words(get_limit(t, key)) for t in TIERS], name)


class UpgradePopUpTests(TestCase):
    def popup(self, tier):
        return render_to_string('components/compare_plans_modal.html', {'user': person(f'popup_{tier.lower()}', tier)})

    def test_free_is_offered_plus_with_its_real_price_and_numbers(self):
        html = self.popup('FREE')
        self.assertIn('all 5 categories of the Free plan', html)
        self.assertIn('Plus starts at ₹49 a month', html)
        self.assertNotIn('Weekly insights email', html)

    def test_plus_is_offered_pro_and_told_the_truth_about_plus(self):
        html = self.popup('PLUS')
        self.assertIn('all 15 categories of the Plus plan', html)
        self.assertIn('Pro starts at ₹99 a month', html)
        self.assertIn('Family sharing for up to 5 people', html)
        for wrong in ('Unlimited Categories', '₹49', 'Forecast'):
            self.assertNotIn(wrong, html)

    def test_pro_has_nothing_above_it(self):
        self.assertEqual(self.popup('PRO').strip(), '')

    def test_it_opens_on_the_category_form_at_the_limit(self):
        user = person('at_limit', 'PLUS')
        Category.objects.filter(user=user).delete()
        for i in range(15):
            Category.objects.create(user=user, name=f'c{i}')
        self.client.force_login(user)
        self.assertContains(self.client.get(reverse('category-create')), 'Pro starts at ₹99 a month')


class FeaturesFollowThePlanFileTests(TestCase):
    def test_year_in_review(self):
        user = person('yir', 'PLUS')
        self.client.force_login(user)
        url = reverse('year_in_review', args=[timezone.localdate().year])
        self.assertEqual(self.client.get(url).status_code, 200)
        with limit('PLUS', year_in_review=False):
            self.assertEqual(self.client.get(url).status_code, 302)

    def test_family_sharing(self):
        from expenses.family import households
        from expenses.family.plan import member_plan
        user = person('fam', 'PLUS')
        self.assertFalse(member_plan(user.profile).is_pro)
        with self.assertRaises(households.FamilyError):
            households.create_household(user)
        with limit('PLUS', family_members=5):
            self.assertTrue(member_plan(user.profile).is_pro)
            self.assertIsNotNone(households.create_household(user))

    @override_settings(MCP_ENABLED=True, MCP_ALLOWED_USER_IDS=set())
    def test_ai_connection(self):
        from connector.access import may_connect
        user = person('ai', 'PLUS')
        self.assertFalse(may_connect(user))
        with limit('PLUS', ai_connection=True):
            self.assertTrue(may_connect(user))

    def test_weekly_email_and_insights(self):
        from expenses.insights.gating import surface_allowed
        from expenses.insights.registry import all_rules
        from expenses.insights.types import Plan, Surface
        self.assertFalse(surface_allowed(Surface.DIGEST, Plan.PLUS))
        with limit('PLUS', weekly_email=True):
            self.assertTrue(surface_allowed(Surface.DIGEST, Plan.PLUS))
            self.assertEqual(plans.tiers_with('weekly_email'), ['PLUS', 'PRO'])
        found = {rule.id: rule.min_plan.name for rule in all_rules()}
        for tier, ids in plans.INSIGHTS_FROM.items():
            for rule_id in ids:                         # (a name that matches no rule would silently open it to everyone)
                self.assertEqual(found.get(rule_id), tier, rule_id)

    def test_no_code_asks_for_a_plan_by_name_instead_of_a_feature(self):
        """is_plus / is_pro are for buying and showing a plan, never for deciding what is included."""
        may = {'expenses/models.py', 'expenses/views_payment.py', 'expenses/views/auth.py'}
        root = Path(settings.BASE_DIR)
        for folder in ('expenses', 'connector'):
            for path in (root / folder).rglob('*.py'):
                name = str(path.relative_to(root))
                if '/tests/' in name or '/migrations/' in name or name in may:
                    continue
                self.assertNotRegex(path.read_text(), r'profile\.is_(pro|plus)\b', name)


class DowngradeTests(TestCase):
    """Someone on Pro with more of everything than a lower plan has, moved down and back up."""

    @classmethod
    def setUpTestData(cls):
        cls.user = person('down')
        today = timezone.localdate()
        cls.today = today
        cls.accounts = [Account.objects.create(user=cls.user, name=f'Bank {i:02}', account_type='SAVINGS_ACCOUNT', balance=50000)
                        for i in range(11)]
        cls.fund = Account.objects.create(user=cls.user, name='Funds', account_type='MUTUAL_FUND', balance=0)
        cls.holding = Holding.objects.create(account=cls.fund, instrument_name='Index fund', units=10, avg_cost=100)
        cls.bought = HoldingTransaction.objects.create(holding=cls.holding, kind='BUY', date=today, units=10, price=100, amount=1000)
        cls.loans = [Loan.objects.create(user=cls.user, name=f'Loan {i}', initial_principal=100000, 
                                         duration_months=24, start_date=today - timedelta(days=90), loan_type='PERSONAL')
                     for i in range(3)]
        cls.paid_off = Loan.objects.create(user=cls.user, name='Old loan', initial_principal=1000,  is_active=False,
                                           duration_months=12, start_date=today - timedelta(days=900), loan_type='PERSONAL')
        cls.repayment = LoanRepayment.objects.create(loan=cls.loans[1], from_account=cls.accounts[0], amount=5000,
                                                     principal_portion=4000, interest_portion=1000, date=today)
        cls.schedules = [RecurringTransaction.objects.create(
            user=cls.user, description=f'Plan {i}', amount=100, transaction_type='EXPENSE', category='Bills', frequency='MONTHLY',
            start_date=today + timedelta(days=3), account=cls.accounts[0], is_active=True) for i in range(7)]
        cls.goals = [SavingsGoal.objects.create(user=cls.user, name=f'Goal {i}', target_amount=1000) for i in range(7)]

    def setUp(self):
        self.client.force_login(self.user)

    def to(self, tier):
        self.user = move_to(User.objects.get(pk=self.user.pk), tier)
        return self.user

    # ── loans ────────────────────────────────────────────────────────────────────────────────────
    def loan_pages(self, loan):
        return [reverse('loan-detail', args=[loan.uuid]), reverse('loan-edit', args=[loan.uuid])]

    def test_plus_keeps_the_oldest_loan_open_and_locks_the_rest(self):
        self.to('PLUS')
        for url in self.loan_pages(self.loans[0]):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        for loan in self.loans[1:]:
            for url in self.loan_pages(loan):
                self.assertRedirects(self.client.get(url), reverse('pricing'), fetch_redirect_response=False)
        self.assertEqual(self.client.get(self.loan_pages(self.paid_off)[0]).status_code, 200)      # history can be looked at

    def test_every_address_of_a_locked_loan_is_closed(self):
        self.to('PLUS')
        from django.urls import get_resolver
        own = {'loan-repayment-delete': self.repayment.uuid}
        skip = {'loan-delete'}
        tried = 0
        for name in {n for n in get_resolver().reverse_dict if isinstance(n, str) and n.startswith('loan')}:
            pk = own.get(name)
            if name in skip or (pk is None and any(part in name for part in ('disbursement-delete', 'topup-delete'))):
                continue
            try:
                url = reverse(name, args=[pk or self.loans[1].uuid])
            except Exception:
                continue                                # (the list and the new-loan form are not about one loan)
            tried += 1
            before = (LoanRepayment.objects.count(), Loan.objects.get(pk=self.loans[1].pk).updated_at)
            response = self.client.post(url, {})
            self.assertRedirects(response, reverse('pricing'), fetch_redirect_response=False, msg_prefix=name)
            self.assertEqual((LoanRepayment.objects.count(), Loan.objects.get(pk=self.loans[1].pk).updated_at), before, name)
        self.assertGreaterEqual(tried, 6)

    def test_the_list_still_shows_and_counts_all_loans(self):
        self.to('PLUS')
        response = self.client.get(reverse('loan-list'))
        self.assertEqual([s['loan'].is_locked for s in sorted(response.context['loan_summaries'], key=lambda s: s['loan'].pk)],
                         [False, True, True])
        self.assertContains(response, 'Locked (Plan Limit)')
        with_all = response.context['total_debt']
        self.to('PRO')
        self.assertEqual(self.client.get(reverse('loan-list')).context['total_debt'], with_all)
        self.assertNotContains(self.client.get(reverse('loan-list')), 'Locked (Plan Limit)')

    def test_free_can_see_the_list_and_delete_but_open_nothing(self):
        self.to('FREE')
        response = self.client.get(reverse('loan-list'), {'status': 'all'})
        self.assertTrue(all(s['loan'].is_locked for s in response.context['loan_summaries']))
        for loan in [*self.loans, self.paid_off]:
            self.assertRedirects(self.client.get(self.loan_pages(loan)[0]), reverse('pricing'), fetch_redirect_response=False)
        self.client.post(reverse('loan-delete', args=[self.loans[2].uuid]))
        self.assertFalse(Loan.objects.filter(pk=self.loans[2].pk, is_active=True).exists())
        self.assertRedirects(self.client.get(reverse('loan-create')), reverse('pricing'), fetch_redirect_response=False)

    def test_free_without_loans_goes_to_the_plans_as_before(self):
        self.client.force_login(person('noloans', 'FREE'))
        self.assertRedirects(self.client.get(reverse('loan-list')), reverse('pricing'), fetch_redirect_response=False)

    def test_deleting_the_open_loan_opens_the_next(self):
        self.to('PLUS')
        Loan.objects.filter(pk=self.loans[0].pk).update(is_active=False)
        self.assertFalse(self.user.profile.is_loan_locked(self.loans[1]))
        self.assertTrue(self.user.profile.is_loan_locked(self.loans[2]))

    def test_forms_offer_only_open_loans_and_keep_the_one_in_use(self):
        self.to('PLUS')
        self.assertEqual(list(RecurringTransactionForm(user=self.user).fields['loan'].queryset), [self.loans[0]])
        self.assertEqual(list(CapitalEventForm(user=self.user).fields['linked_loan'].queryset), [self.loans[0]])
        self.assertEqual(list(AccountForm(user=self.user).fields['linked_loan'].queryset), [self.loans[0]])
        rt = RecurringTransaction.objects.create(user=self.user, description='EMI', amount=100, transaction_type='LOAN',
                                                 loan=self.loans[2], frequency='MONTHLY', start_date=self.today)
        self.assertIn(self.loans[2], RecurringTransactionForm(instance=rt, user=self.user).fields['loan'].queryset)

    # ── accounts ─────────────────────────────────────────────────────────────────────────────────
    def test_no_form_offers_a_locked_account(self):
        for tier, n in (('PLUS', 10), ('FREE', 2)):
            self.to(tier)
            open_ones = {a.pk for a in self.accounts[:n]}
            for form, fields in ((ExpenseForm, ['account']), (IncomeForm, ['account']), (GoalContributionForm, ['account']),
                                 (CapitalEventForm, ['account']), (TransferForm, ['from_account', 'to_account']),
                                 (RecurringTransactionForm, ['account', 'from_account', 'to_account'])):
                for field in fields:
                    offered = set(form(user=self.user).fields[field].queryset.values_list('pk', flat=True))
                    self.assertLessEqual(offered, open_ones, (tier, form.__name__, field))
                    self.assertTrue(offered)

    def test_no_guided_setup_offers_a_locked_account(self):
        from django import forms as django_forms

        from expenses.flows.registry import FlowRegistry
        self.to('FREE')
        open_ones = {a.pk for a in self.accounts[:2]}
        seen = 0
        for flow in FlowRegistry.all().values():
            form = flow.form_class(user=self.user)
            for name, field in form.fields.items():
                if isinstance(field, django_forms.ModelChoiceField) and field.queryset.model is Account:
                    seen += 1
                    self.assertLessEqual(set(field.queryset.values_list('pk', flat=True)), open_ones, (flow.key, name))
        self.assertGreater(seen, 5)

    def test_an_entry_of_a_locked_account_can_be_edited_where_it_is(self):
        locked, day = self.accounts[8], self.today
        expense = Expense.objects.create(user=self.user, account=locked, amount=10, description='Tea', category='Food', date=day)
        income = Income.objects.create(user=self.user, account=locked, amount=10, source='Gift', date=day)
        transfer = Transfer.objects.create(user=self.user, from_account=locked, to_account=self.accounts[9], amount=5, date=day)
        contribution = GoalContribution.objects.create(goal=self.goals[0], account=locked, amount=5, date=day)
        self.to('FREE')
        self.assertIn(locked, ExpenseForm(instance=expense, user=self.user).fields['account'].queryset)
        self.assertIn(locked, IncomeForm(instance=income, user=self.user).fields['account'].queryset)
        self.assertIn(locked, GoalContributionForm(instance=contribution, user=self.user).fields['account'].queryset)
        self.assertIn(self.accounts[9], TransferForm(instance=transfer, user=self.user).fields['to_account'].queryset)
        self.repayment.from_account = locked
        self.assertIn(locked, LoanRepaymentForm(instance=self.repayment, user=self.user,
                                                loan=self.loans[1]).fields['from_account'].queryset)
        url = reverse('expense-edit', args=[expense.uuid])
        page = self.client.get(url)
        self.assertContains(page, f'value="{locked.pk}" selected')
        self.client.post(url, {'amount': '25', 'description': 'Tea', 'category': 'Food', 'date': day.isoformat(),
                               'account': locked.pk, 'currency': '₹', 'payment_method': 'Cash'})
        expense.refresh_from_db()
        self.assertEqual((expense.amount, expense.account_id), (Decimal('25'), locked.pk))
        self.assertNotIn(locked, ExpenseForm(user=self.user).fields['account'].queryset)            # (only for that entry)

    def test_investments_in_a_locked_account_are_locked_with_it(self):
        self.to('FREE')
        h, t = self.holding.pk, self.bought.pk
        before = (Holding.objects.values().get(pk=h), HoldingTransaction.objects.count())
        self.assertRedirects(self.client.get(reverse('holding-detail', args=[h])), reverse('pricing'), fetch_redirect_response=False)
        for name, pk in (('holding-buy', h), ('holding-sell', h), ('holding-correct', h), ('holding-rename', h), ('holding-delete', h),
                         ('holding-valuation', h), ('holding-purchase-edit', t), ('holding-purchase-delete', t)):
            response = self.client.post(reverse(name, args=[pk]), {
                'units': '1', 'price': '1', 'amount': '1', 'invested': '1', 'instrument_name': 'x', 'date': self.today.isoformat()})
            self.assertRedirects(response, reverse('pricing'), fetch_redirect_response=False, msg_prefix=name)
        self.assertEqual((Holding.objects.values().get(pk=h), HoldingTransaction.objects.count()), before)
        self.to('PRO')
        self.assertEqual(self.client.get(reverse('holding-detail', args=[h])).status_code, 200)

    # ── schedules ────────────────────────────────────────────────────────────────────────────────
    def test_locked_schedules_are_not_shown_as_coming_up(self):
        from expenses.calendar_data import pending_by_day
        from expenses.context_processors import global_badge_data_cache_key
        for tier, n in (('PRO', 7), ('PLUS', 5), ('FREE', 2)):
            self.to(tier)
            self.assertEqual(plan_locks.open_schedules(self.user).count(), n)
            due = pending_by_day(self.user, self.today, self.today + timedelta(days=5))
            self.assertEqual(sum(len(rows) for rows in due.values()), n, tier)
        self.assertTrue(global_badge_data_cache_key(self.user.pk))

    def test_a_locked_schedule_posts_nothing_and_catches_up_after_an_upgrade(self):
        from expenses.views.mixins import process_user_recurring_transactions
        self.to('FREE')
        RecurringTransaction.objects.filter(user=self.user).update(
            start_date=self.today - timedelta(days=1), next_due_date=self.today - timedelta(days=1), last_processed_date=None)
        locked = self.schedules[6]
        process_user_recurring_transactions(self.user)

        def posted():
            return {text[:6] for text in Expense.objects.filter(user=self.user).values_list('description', flat=True)}
        self.assertEqual(posted(), {'Plan 0', 'Plan 1'})
        with patch('sys.argv', ['web']), override_settings(TESTING=False), self.assertNumQueries(4):      # nothing is due among the open ones: the long run does not start again on each page
            process_user_recurring_transactions(User.objects.get(pk=self.user.pk))
        response = self.client.post(reverse('recurring-run-now', args=[locked.uuid]))
        self.assertEqual(response.status_code, 302)
        locked.refresh_from_db()
        self.assertIsNone(locked.last_processed_date)
        self.assertNotIn('Plan 6', posted())
        self.to('PRO')
        process_user_recurring_transactions(self.user)
        self.assertIn('Plan 6', posted())

    # ── goals, history, nothing lost ─────────────────────────────────────────────────────────────
    def test_goals_beyond_the_plan_are_locked(self):
        for tier, n in (('PLUS', 5), ('FREE', 1)):
            self.to(tier)
            self.assertEqual([self.user.profile.is_goal_locked(g) for g in self.goals], [i >= n for i in range(7)])

    def test_nothing_is_deleted_and_everything_opens_again(self):
        def counts():
            return [k.objects.filter(**f).count() for k, f in (
                (Account, {'user': self.user}), (Loan, {'user': self.user}), (RecurringTransaction, {'user': self.user}),
                (SavingsGoal, {'user': self.user}), (Holding, {'account__user': self.user}), (Category, {'user': self.user}))]
        before = counts()
        for tier in ('PLUS', 'FREE', 'PRO'):
            self.to(tier)
            for name in ('home', 'account-list', 'loan-list', 'recurring-list', 'goal-list', 'budget-dashboard', 'holding-list',
                         'net-worth', 'calendar', 'analytics', 'transaction-list'):
                try:
                    url = reverse(name)
                except Exception:
                    continue
                self.assertIn(self.client.get(url, follow=True).status_code, (200,), (tier, name))
            self.assertEqual(counts(), before, tier)
        profile = self.user.profile
        self.assertFalse(any(profile.is_loan_locked(x) for x in self.loans) or any(profile.is_account_locked(x) for x in self.accounts))

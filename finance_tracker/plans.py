from django.utils.translation import gettext, ngettext
from django.utils.translation import gettext_lazy as _

# Plan Tiers Configuration
# The one place for what each plan costs and includes. The app reads its rules from here (get_limit, UserProfile.plan_has,
# expenses/plan_locks.py) and the pricing page, the home page, the emails and the upgrade pop-up read their words from here
# (plan_features, plan_unlocks). Do not test is_pro / is_plus for a feature: give it a line in `limits`.
#
# In `limits`: a number is how many (-1 no limit, 0 not included), True / False is included or not.

PLAN_DETAILS = {
    'FREE': {
        'name': _('Free'),
        'tagline': _('Try it at your own pace'),
        'price_yearly': 0,
        'price_monthly': 0,
        'pricing_note': _('forever'),
        'limits': {
            'expenses_per_month': 90,
            'accounts': 2,
            'loans': 0,
            'recurring_transactions': 2,
            'budget_categories': 5,
            'savings_goals': 1,
            'email_notifications': False,
            'net_worth': True,
            'net_worth_history': 2,
            'ai_insights': True,
            'year_in_review': False,
            'weekly_email': False,
            'family_members': 0,  # how many people a family can have (settings.FAMILY_MAX_MEMBERS starts from it)
            'ai_connection': False,  # connecting Claude or ChatGPT
            'support': _('Community support'),
        }
    },
    'PLUS': {
        'name': _('Plus'),
        'tagline': _('For the serious saver'),
        'price_yearly': 499,
        'price_monthly': 49,
        'pricing_note': _('per year'),
        'limits': {
            'expenses_per_month': -1,  # -1 for Unlimited
            'accounts': 10,
            'loans': 1,
            'recurring_transactions': 5,
            'budget_categories': 15,
            'savings_goals': 5,
            'email_notifications': True,
            'net_worth': True,
            'net_worth_history': 6,
            'ai_insights': True,
            'year_in_review': True,
            'weekly_email': False,
            'family_members': 0,
            'ai_connection': False,
            'support': _('Email support'),
        }
    },
    'PRO': {
        'name': _('Pro'),
        'tagline': _('Everything, unlimited'),
        'price_yearly': 999,
        'price_monthly': 99,
        'pricing_note': _('per year'),
        'limits': {
            'expenses_per_month': -1,
            'accounts': -1,
            'loans': -1,
            'recurring_transactions': -1,
            'budget_categories': -1,
            'savings_goals': -1,
            'email_notifications': True,
            'net_worth': True,
            'net_worth_history': -1,
            'ai_insights': True,
            'year_in_review': True,
            'weekly_email': True,
            'family_members': 5,
            'ai_connection': True,
            'support': _('Priority support'),
        }
    }
}

# Insights a plan has to include before they are shown (every other insight is in all plans; a lower plan gets at most a
# preview without figures). By the rule's id in expenses/insights/rules.
INSIGHTS_FROM = {
    'PLUS': (
        'accounts.card_utilisation', 'accounts.idle_cash', 'accounts.not_reconciled', 'budgets.limit_often_over',
        'budgets.limit_often_under', 'calendar.heavy_week', 'capital_events.rate_effect',
        'cashflow.low_point_before_salary', 'expenses.unusual_amount', 'goals.small_change', 'goals.stalled',
        'holdings.concentration', 'holdings.sip_missed', 'income.gap', 'income.salary_late', 'income.steady_vs_variable',
        'loans.extra_emi_effect', 'loans.interest_paid_year', 'loans.milestone_ahead', 'networth.what_moved',
        'networth.what_moved_period', 'recurring.fixed_costs', 'recurring.price_change', 'transfers.invested_share',
    ),
    'PRO': ('loans.rate_gap',),
}


def insight_tier(rule_id):
    """The lowest plan an insight is in."""
    return next((tier for tier, rules in INSIGHTS_FROM.items() if rule_id in rules), 'FREE')


def tiers_with(limit_key):
    """The plans that include a feature, for a database filter."""
    return [tier for tier in PLAN_DETAILS if get_limit(tier, limit_key)]


def get_limit(tier, limit_key):
    """Utility to get a specific limit for a tier."""
    return PLAN_DETAILS.get(tier, PLAN_DETAILS['FREE'])['limits'].get(limit_key)



def yearly_saving():
    """What paying for a year saves, in whole percent: the smaller of the two plans', rounded down, so it is never too much."""
    paid = [plan for plan in PLAN_DETAILS.values() if plan['price_monthly']]
    return min(int(100 - 100 * plan['price_yearly'] / (12 * plan['price_monthly'])) for plan in paid)


NEXT_TIER = {'FREE': 'PLUS', 'PLUS': 'PRO'}


def lowest_tier_with(limit_key):
    """The cheapest plan where `limit_key` is not zero (a feature the lower plans do not have), or None."""
    for tier in ('FREE', 'PLUS', 'PRO'):
        if get_limit(tier, limit_key) != 0:
            return tier
    return None


def _family_size():
    from django.conf import settings
    return settings.FAMILY_MAX_MEMBERS


def plan_features(tier, ai=False):
    """What a plan includes, as the short lines the pricing page, the home page and the upgrade pop-up list. Built from the
    limits above in the active language, so no page can say something else. ``ai``: AI connections are switched on."""
    limits = PLAN_DETAILS[tier]['limits']
    lower = {'PLUS': 'FREE', 'PRO': 'PLUS'}.get(tier)
    lines = []

    per_month = limits['expenses_per_month']
    if per_month != -1:
        lines.append(gettext('%(n)s expenses / month') % {'n': per_month})
    elif lower is None or get_limit(lower, 'expenses_per_month') != -1:        # (said once, on the first plan that has it)
        lines.append(gettext('Unlimited expenses'))

    def joined(parts):
        text = ' · '.join(part for part in parts if part)
        if text:
            lines.append(text)

    def counted(key, one, many, unlimited):
        n = limits[key]
        if n == 0:
            return ''
        return gettext(unlimited) if n == -1 else ngettext(one, many, n) % {'n': n}

    if limits['accounts'] == limits['loans'] == limits['recurring_transactions'] == -1:
        lines.append(gettext('Unlimited accounts, loans, recurring'))
    else:
        joined([counted('accounts', '%(n)s account', '%(n)s accounts', 'Unlimited accounts'),
                counted('loans', '%(n)s loan', '%(n)s loans', 'Unlimited loans'),
                counted('recurring_transactions', '%(n)s recurring', '%(n)s recurring', 'Unlimited recurring')])
    if limits['budget_categories'] == limits['savings_goals'] == -1:
        lines.append(gettext('Unlimited budget categories & goals'))
    else:
        joined([counted('budget_categories', '%(n)s budget category', '%(n)s budget categories', 'Unlimited budget categories'),
                counted('savings_goals', '%(n)s goal', '%(n)s goals', 'Unlimited goals')])

    months = limits['net_worth_history']
    if limits['net_worth']:
        lines.append(gettext('Full net worth history') if months == -1 else ngettext(
            'Net worth, with %(n)s month of history', 'Net worth, with %(n)s months of history', months) % {'n': months})
    if limits['year_in_review'] and limits['email_notifications']:
        lines.append(gettext('Year in Review + alert emails'))
    elif limits['year_in_review']:
        lines.append(gettext('Year in Review'))
    elif limits['email_notifications']:
        lines.append(gettext('Alert emails'))
    if lower is None and limits['ai_insights']:
        lines.append(gettext('Insights on every page'))
    if limits['weekly_email']:
        lines.append(gettext('Weekly insights email'))
    if limits['family_members']:
        lines.append(gettext('Family sharing for up to %(n)s people') % {'n': _family_size()})
    if ai and limits['ai_connection']:
        lines.append(gettext('Connect Claude or ChatGPT'))
    lines.append(str(limits['support']))
    return lines


def plan_unlocks(tier, ai=False, first=None):
    """What the next plan adds to `tier`, as short plain sentences in the active language, most useful first.
    Empty for the top plan. Built from the limits above, so the list never disagrees with the pricing page.
    ``first``: the limit someone has just reached, to lead with."""
    next_tier = NEXT_TIER.get(tier)
    if next_tier is None:
        return []
    cur = PLAN_DETAILS[tier]['limits']
    new = PLAN_DETAILS[next_tier]['limits']
    lines = []

    if cur['loans'] == 0 and new['loans'] != 0:
        lines.append(gettext('Track loans: the balance left, the interest and the end date'))
    elif new['loans'] == -1 and cur['loans'] != -1:
        lines.append(gettext('Unlimited loans'))

    def counted(key, unlimited, limited):
        before, after = cur[key], new[key]
        if after == before or before == -1:
            return
        line = gettext(unlimited) % {'cur': before} if after == -1 else gettext(limited) % {'cur': before, 'new': after}
        lines.insert(0 if key == first else len(lines), line)

    counted('accounts', 'Unlimited accounts, instead of %(cur)s',
            'Up to %(new)s accounts, instead of %(cur)s')
    counted('recurring_transactions', 'Unlimited recurring payments, instead of %(cur)s',
            'Up to %(new)s recurring payments, instead of %(cur)s')
    counted('budget_categories', 'Unlimited budget categories, instead of %(cur)s',
            'Up to %(new)s budget categories, instead of %(cur)s')
    counted('savings_goals', 'Unlimited savings goals, instead of %(cur)s',
            'Up to %(new)s savings goals, instead of %(cur)s')
    if cur['expenses_per_month'] != -1 and new['expenses_per_month'] == -1:
        lines.append(gettext('Unlimited expenses each month, instead of %(cur)s') % {'cur': cur['expenses_per_month']})
    counted('net_worth_history', 'Your whole net worth history, instead of the last %(cur)s months',
            'Net worth history for %(new)s months, instead of %(cur)s')
    if not cur['email_notifications'] and new['email_notifications']:
        lines.append(gettext('Reminders and alerts by email'))
    if not cur['year_in_review'] and new['year_in_review']:
        lines.append(gettext('Your yearly review, with the year in numbers'))
    if not cur['weekly_email'] and new['weekly_email']:
        lines.append(gettext('Weekly insights email'))
    if not cur['family_members'] and new['family_members']:
        lines.append(gettext('Family sharing for up to %(n)s people') % {'n': _family_size()})
    if ai and not cur['ai_connection'] and new['ai_connection']:
        lines.append(gettext('Connect Claude or ChatGPT'))
    return lines


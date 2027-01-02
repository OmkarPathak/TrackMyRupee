"""The Cashflow tab: where income went (a Sankey), four plain health numbers, and the period against its comparison."""
from __future__ import annotations

from decimal import Decimal

from django.utils.translation import gettext as _

from .common import Page
from .facts import earliest_date
from .links import CAPITAL_EVENT, EXPENSE, INCOME, LOAN, TRANSFER
from .money import change, percent
from .networth import net_worth_points
from .periods import buckets
from .spending import headline

ZERO = Decimal('0')
SANKEY_CATEGORIES = 5
SANKEY_ACCOUNTS = 3


def _node(node_id, label, value, level, tone, page: Page, income, href=None, before=None, bad_when_up=True):
    pct, direction = change(value, before) if before is not None else (None, 'flat')
    tone_change = 'flat' if direction == 'flat' else ('bad' if (direction == 'up') == bad_when_up else 'good')
    return {
        'id': node_id, 'label': label, 'value': float(value), 'value_text': page.money.full(value), 'level': level,
        'tone': tone, 'href': href, 'share': float(value / income * 100) if income else 0.0,
        'share_text': percent(value / income * 100) if income else '',
        'delta': {'text': (('▲ ' if direction == 'up' else '▼ ') + percent(abs(pct))) if pct is not None else '',
                  'tone': tone_change},
    }


def sankey(page: Page) -> dict:
    """Income flowing into what it paid for: costs, interest, investing and what was kept; costs and investing
    split one level further into the biggest categories and the accounts the money went to."""
    now, before = page.summary, page.compare
    start, end = page.period.range
    links = page.links
    income = now.income
    living = now.spending - now.savings.loan_interest
    interest, invested = now.savings.loan_interest, max(ZERO, now.invested)       # (a net withdrawal is not income)
    needs = living + interest + invested
    kept = max(ZERO, income - needs)
    shortfall = max(ZERO, needs - income)
    before_living = (before.spending - before.savings.loan_interest) if before else None
    base = income + shortfall

    nodes: list[dict] = []
    flows: list[dict] = []

    def add(node):
        nodes.append(node)
        return node

    if income > 0:
        add(_node('income', _('Income'), income, 0, 'income', page, base,
                  links.transactions(start, end, (INCOME,), accounts=page.account_ids), before and before.income, False))
    if shortfall > 0:
        add(_node('shortfall', _('Paid from savings'), shortfall, 0, 'shortfall', page, base))
    if living > 0:
        add(_node('living', _('Living costs'), living, 1, 'spend', page, base,
                  links.transactions(start, end, (EXPENSE, CAPITAL_EVENT)), before_living))
    if interest > 0:
        add(_node('interest', _('Loan interest'), interest, 1, 'interest', page, base,
                  links.transactions(start, end, (LOAN,)), before and before.savings.loan_interest))
    if invested > 0:
        add(_node('invested', _('Invested'), invested, 1, 'invest', page, base,
                  links.transactions(start, end, (TRANSFER,), accounts=page._investment_account_ids()),
                  before and before.invested, False))
    if kept > 0:
        add(_node('kept', _('Kept as cash'), kept, 1, 'kept', page, base, links.transactions(start, end)))

    # income pays for costs first, in this order; whatever it cannot cover is the shortfall
    available = income
    for node_id, amount in (('living', living), ('interest', interest), ('invested', invested)):
        if amount <= 0:
            continue
        from_income = min(amount, available)
        available -= from_income
        if from_income > 0:
            flows.append({'source': 'income', 'target': node_id, 'value': float(from_income)})
        if amount - from_income > 0:
            flows.append({'source': 'shortfall', 'target': node_id, 'value': float(amount - from_income)})
    if kept > 0:
        flows.append({'source': 'income', 'target': 'kept', 'value': float(kept)})

    if living > 0:
        ranked = sorted(now.categories.items(), key=lambda item: item[1], reverse=True)
        for key, amount in ranked[:SANKEY_CATEGORIES]:
            name = page.facts.names.get(key, key)
            add(_node(f'cat:{key}', page.category_name(key), amount, 2, 'cat', page, base,
                      links.transactions(start, end, (EXPENSE, CAPITAL_EVENT), category=name),
                      before.categories.get(key, ZERO) if before else None))
            flows.append({'source': 'living', 'target': f'cat:{key}', 'value': float(amount)})
        rest = sum((amount for _k, amount in ranked[SANKEY_CATEGORIES:]), ZERO)
        if rest > 0:
            add(_node('cat:rest', _('Other costs'), rest, 2, 'cat', page, base,
                      links.transactions(start, end, (EXPENSE, CAPITAL_EVENT))))
            flows.append({'source': 'living', 'target': 'cat:rest', 'value': float(rest)})
    if invested > 0 and now.invested_to:
        ranked = sorted(((k, v) for k, v in now.invested_to.items() if v > 0), key=lambda item: item[1], reverse=True)
        # "Invested" is a net figure (money put in less money taken out), while each account shows what went into it,
        # so the accounts can add up to more. Their blocks and ribbons are drawn to fit the Invested block, and keep the
        # real amounts in their labels: otherwise the ribbons spill past it and look as if they leave "Kept as cash".
        gross = sum((amount for _k, amount in ranked), ZERO)
        fit = min(Decimal(1), invested / gross) if gross else Decimal(1)
        for (account_id, name), amount in ranked[:SANKEY_ACCOUNTS]:
            node = add(_node(f'acc:{account_id}', name, amount, 2, 'invest', page, base,
                             links.transactions(start, end, (TRANSFER,), accounts=[account_id])))
            node['value'] = float(amount * fit)
            flows.append({'source': 'invested', 'target': f'acc:{account_id}', 'value': float(amount * fit),
                          'value_text': page.money.full(amount)})
        rest = sum((amount for _k, amount in ranked[SANKEY_ACCOUNTS:]), ZERO)
        if rest > 0:
            node = add(_node('acc:rest', _('Other accounts'), rest, 2, 'invest', page, base,
                             links.transactions(start, end, (TRANSFER,), accounts=page._investment_account_ids())))
            node['value'] = float(rest * fit)
            flows.append({'source': 'invested', 'target': 'acc:rest', 'value': float(rest * fit),
                          'value_text': page.money.full(rest)})

    by_id = {node['id']: node for node in nodes}
    rows = []
    for node in nodes:
        if node['level'] == 1:
            rows.append(node)
            rows.extend(by_id[f['target']] for f in flows if f['source'] == node['id'] and by_id[f['target']]['level'] == 2)
    groups = [{'node': node, 'children': [by_id[f['target']] for f in flows
                                          if f['source'] == node['id'] and by_id[f['target']]['level'] == 2]}
              for node in nodes if node['level'] == 1]
    for flow in flows:
        flow.setdefault('value_text', page.money.full(flow['value']))
    return {'nodes': nodes, 'links': flows, 'rows': rows, 'groups': groups, 'total': float(base), 'symbol': page.money.symbol,
            'labels': {'amount': _('Amount'), 'share': _('Share of income'), 'change': _('Change'),
                       'cta': _('View transactions')},
            'takeaways': takeaways(page)}


TAKEAWAY_RULES = ('cashflow.biggest_cost', 'cashflow.spent_beyond_income', 'cashflow.invested_and_kept',
                  'cashflow.category_moved')


def takeaways(page: Page) -> list[str]:
    """Up to three plain sentences about the flow: the biggest cost, what happened to the money, the biggest mover.
    Each is an inline insight rule (expenses/insights/rules/cashflow.py), best first."""
    from ..insights import engine
    from ..insights.pagectx import PageContext
    return [i.message for i in engine.inline(PageContext(page), TAKEAWAY_RULES, limit=3)]


def monthly_spending(page: Page) -> Decimal:
    """What a month costs, over the page's period."""
    now = page.summary
    start, end = page.period.range
    # (the days before the first entry were not days of spending nothing: they are not counted)
    first_entry = earliest_date(page.user) if now.spending and page.period.days > 31 else None
    counted_from = max(start, first_entry) if first_entry and first_entry <= end else start
    months = max(((end - counted_from).days + 1) / 30.4, 1)
    return now.spending / Decimal(str(months)) if now.spending else ZERO


def health(page: Page) -> list[dict]:
    """Four plain numbers instead of one invented score; each says what it measures."""
    now, before = page.summary, page.compare
    start, end = page.period.range
    rows = []

    rate = float(now.rate)
    rows.append({'label': _('Savings rate'), 'hint': _('How much of your income you kept.'), 'goal': _('Good is 20% or more.'),
                 'value': percent(rate), 'tone': 'good' if rate >= 20 else 'warn' if rate > 0 else 'bad',
                 'href': page.links.transactions(start, end)})

    pct, _direction = change(now.spending, before.spending) if before else (None, 'flat')
    if pct is None:
        rows.append({'label': _('Spending trend'), 'hint': _('Needs an earlier period to compare with.'),
                     'value': '—', 'tone': 'none', 'href': page.links.transactions(start, end, (EXPENSE,))})
    else:
        value = float(pct)
        rows.append({'label': _('Spending trend'), 'hint': _('Against %(then)s.') % {'then': page.compare_name()},
                     'goal': _('Good is flat or falling.'),
                     'value': ('+' if value > 0 else '−' if value < 0 else '') + percent(abs(value)),
                     'tone': 'good' if value <= 0 else 'warn' if value <= 15 else 'bad',
                     'href': page.links.transactions(start, end, (EXPENSE,))})

    monthly = monthly_spending(page)
    cash = net_worth_points(page.user, [page.today], page.today)[0].groups.get('cash', ZERO)
    if monthly > 0:
        runway = float(cash / monthly)
        rows.append({'label': _('Emergency fund'), 'hint': _('Cash and bank balances, in months of your spending.'),
                     'goal': _('Good is 6 months or more.'),
                     'value': _('%(n)s months') % {'n': f'{max(runway, 0):.1f}'},
                     'tone': 'good' if runway >= 6 else 'warn' if runway >= 3 else 'bad',
                     'href': page.links.accounts(['SAVINGS_ACCOUNT', 'SALARY_ACCOUNT', 'CURRENT_ACCOUNT', 'CASH_WALLET'])})
    else:
        rows.append({'label': _('Emergency fund'), 'hint': _('Needs some spending in this period.'), 'value': '—',
                     'tone': 'none', 'href': page.links.accounts()})

    active = [s for s in (page.facts.summarize(b.start, b.end) for b in buckets(start, end, 'month'))
              if s.income > 0 or s.spending > 0]
    if len(active) >= 2:
        in_black = sum(1 for s in active if s.saved > 0)
        share = in_black / len(active)
        rows.append({'label': _('Months in the black'), 'hint': _('Months you spent less than you earned.'),
                     'goal': _('Good is 7 in 10 months or more.'),
                     'value': _('%(a)s of %(b)s') % {'a': in_black, 'b': len(active)},
                     'tone': 'good' if share >= 0.7 else 'warn' if share >= 0.5 else 'bad',
                     'href': page.links.transactions(start, end)})
    else:
        rows.append({'label': _('Months in the black'), 'hint': _('Needs at least two months of activity.'),
                     'value': '—', 'tone': 'none', 'href': page.links.transactions(start, end)})
    paid = page.facts.loan_paid(start, end)
    if paid > 0 and now.income > 0:
        share = float(paid / now.income * 100)
        rows.append({'label': _('Loan payments to income'), 'hint': _('EMIs paid, interest and principal, against what you earned.'),
                     'goal': _('Good is under 35%.'), 'value': percent(share),
                     'tone': 'good' if share < 35 else 'warn' if share < 50 else 'bad',
                     'href': page.links.transactions(start, end, (LOAN,))})
    words = {'good': _('Good'), 'warn': _('Watch'), 'bad': _('Needs attention'), 'none': ''}
    for row in rows:
        row['value'] = str(row['value'])
        row['status'] = words[row['tone']]
        row.setdefault('goal', '')
    return rows


def comparison_chart(page: Page) -> dict | None:
    """Spending per bar, this period against its comparison, bar for bar."""
    period = page.period
    current = page.bucket_list()
    other = buckets(period.compare[0], period.compare[1], period.granularity) if period.compare else []
    money, cta = page.money, _('View transactions')
    now_values = [page.facts.summarize(b.start, b.end).spending for b in current]
    then_values = [page.facts.summarize(b.start, b.end).spending for b in other]
    if not any(then_values):
        then_values, other = [], []                # nothing was spent then, so there is nothing to compare with
    tips = []
    for i, bucket in enumerate(current):
        lines = [{'k': _('This period'), 'v': money.full(now_values[i]), 'c': 'income'}]
        if i < len(then_values):
            lines.append({'k': _('Comparison'), 'v': money.full(then_values[i]), 'c': 'muted'})
        tips.append({'title': page.bucket_label(bucket, long=True), 'lines': lines, 'cta': cta,
                     'href': page.link_for(bucket, (EXPENSE, CAPITAL_EVENT, LOAN))})
    title = {'last_year': _('This year against last year'), 'last_month': _('This month against last month'),
             'before': _('This period against the one before')}.get(period.compare_kind or '', _('Spending over the period'))
    return {'labels': [page.bucket_label(b) for b in current], 'current': [float(v) for v in now_values],
            'compare': [float(v) for v in then_values][:len(current)] if then_values else None, 'tips': tips,
            'title': title,
            'hint': (_('%(a)s against %(b)s.') % {'a': page.range_text(*period.range),
                                                     'b': page.range_text(*period.compare)}) if then_values
            else (_('Nothing was recorded in the period to compare with.') if period.compare
                  else _('There is no earlier period to compare with.'))}


MONTHS_SHOWN = 12


def _active_months(page: Page, needs_income: bool = True):
    """(bucket, summary) for the last months of the period that have anything to show, oldest first."""
    out = []
    for bucket in buckets(*page.period.range, 'month'):
        summary = page.facts.summarize(bucket.start, bucket.end)
        if summary.income > 0 or (not needs_income and summary.spending > 0):
            out.append((bucket, summary))
    return out[-MONTHS_SHOWN:]


def income_split(page: Page) -> dict | None:
    """Each month's income, split into living costs, loan interest, investing and what was kept, as shares of it.
    Replaces nothing: it sits beside the flow diagram, which shows the whole period at once."""
    months = _active_months(page)
    if len(months) < 2:
        return None
    rows, cta = [], _('View transactions')
    with_year = months[0][0].start.year != months[-1][0].start.year
    for bucket, s in months:
        living = max(ZERO, s.spending - s.savings.loan_interest)
        interest, invested = s.savings.loan_interest, max(ZERO, s.invested)
        needs = living + interest + invested
        base = max(s.income, needs)                              # a month that spent more than it earned still sums to 100
        parts = [('spend', _('Living costs'), living), ('interest', _('Loan interest'), interest),
                 ('invest', _('Invested'), invested), ('kept', _('Kept as cash'), max(ZERO, s.income - needs))]
        segments = [{'tone': tone, 'label': label, 'pct': float(amount / base * 100), 'text': percent(amount / base * 100),
                     'amount': page.money.full(amount)} for tone, label, amount in parts if amount > 0]
        kept_pct = float((s.income - needs) / s.income * 100) if s.income else 0.0
        rows.append({'label': page.month_label(bucket, with_year=with_year), 'title': page.month_label(bucket, long=True),
                     'segments': segments, 'kept_text': percent(kept_pct) if kept_pct >= 0 else '−' + percent(abs(kept_pct)),
                     'over': needs > s.income, 'href': page.link_for(bucket), 'cta': cta})
    tones = ('spend', 'interest', 'invest', 'kept')
    series = [{'tone': tone, 'label': next((seg['label'] for row in rows for seg in row['segments'] if seg['tone'] == tone), tone),
               'values': [round(next((seg['pct'] for seg in row['segments'] if seg['tone'] == tone), 0.0), 2) for row in rows]}
              for tone in tones]
    tips = [{'title': row['title'], 'cta': row['cta'], 'href': row['href'],
             'lines': [{'k': seg['label'], 'v': f"{seg['amount']} · {seg['text']}", 'c': seg['tone']} for seg in row['segments']]}
            for row in rows]
    return {'rows': rows, 'labels': [row['label'] for row in rows], 'series': series, 'tips': tips,
            'legend': [{'tone': t, 'label': l} for t, l in
                                     (('spend', _('Living costs')), ('interest', _('Loan interest')),
                                      ('invest', _('Invested')), ('kept', _('Kept as cash')))]}


def rate_by_month(page: Page) -> dict | None:
    """The savings rate of each month with income, against the rate for the whole period. A month with a big
    purchase in it is marked, so a low month is not mistaken for a change in habit."""
    months = _active_months(page)
    if len(months) < 2:
        return None
    money, cta = page.money, _('View transactions')
    labels, values, flagged, tips = [], [], [], []
    with_year = months[0][0].start.year != months[-1][0].start.year
    for bucket, s in months:
        big = page.facts.big_purchases(bucket.start, bucket.end) > 0
        labels.append(page.month_label(bucket, with_year=with_year))
        values.append(round(float(s.rate), 1))
        flagged.append(big)
        lines = [{'k': _('Savings rate'), 'v': percent(s.rate, 1), 'c': 'kept'},
                 {'k': _('Income'), 'v': money.full(s.income), 'c': 'income'},
                 {'k': _('Spending'), 'v': money.full(s.spending), 'c': 'spend'}]
        if big:
            lines.append({'k': _('Includes a big purchase'), 'v': '', 'c': 'budget'})
        tips.append({'title': page.month_label(bucket, long=True), 'lines': lines, 'cta': cta, 'href': page.link_for(bucket)})
    split = income_split(page)
    if split and len(split['tips']) == len(tips):                  # the split of each month's income rides in its tooltip
        for tip, parts in zip(tips, split['tips']):
            tip['lines'] = tip['lines'][:1] + parts['lines'] + tip['lines'][3:]
    overall = float(page.summary.rate)
    return {'labels': labels, 'values': values, 'flagged': flagged, 'overall': round(overall, 1),
            'overall_text': percent(overall, 1), 'has_big': any(flagged), 'tips': tips}


def income_sources(page: Page) -> dict | None:
    """Where the period's income came from, by kind of income. Not shown while an account filter is on, because an
    income entry's account is not part of what this reads."""
    if page.account_ids:
        return None
    from ..models import Income
    from .facts import load_income_rows
    start, end = page.period.range
    totals: dict[str, Decimal] = {}
    for row in load_income_rows(page.user, start, end):
        totals[row.source_type] = totals.get(row.source_type, ZERO) + row.amount
    total = sum(totals.values(), ZERO)
    if total <= 0 or len(totals) < 2:
        return None
    names = dict(Income.SOURCE_TYPE_CHOICES)
    ranked = sorted(totals.items(), key=lambda item: item[1], reverse=True)
    rows = []
    for kind, amount in ranked[:5]:
        rows.append({'name': str(names.get(kind, kind.replace('_', ' ').title())), 'amount': page.money.full(amount),
                     'share': float(amount / total * 100), 'share_text': percent(amount / total * 100)})
    rest = sum((a for _k, a in ranked[5:]), ZERO)
    if rest > 0:
        rows.append({'name': _('Everything else'), 'amount': page.money.full(rest), 'share': float(rest / total * 100),
                     'share_text': percent(rest / total * 100)})
    return {'rows': rows, 'href': page.links.transactions(start, end, (INCOME,)), 'total': page.money.full(total)}


def build(page: Page) -> dict:
    from . import phone
    flow = sankey(page)
    rows = health(page)
    built = {'tiles': page.tiles(), 'counting_loan_payments': page.summary.savings.count_loan_payments,
             'insight': page.insight(), 'headline': headline(page), 'sankey': flow, 'health': rows,
             'attention': sum(1 for r in rows if r['tone'] in ('warn', 'bad')),
             'comparison': comparison_chart(page), 'has_flow': bool(flow['nodes']),
             'income_split': income_split(page), 'rate_months': rate_by_month(page), 'sources': income_sources(page)}
    built['phone'] = phone.cashflow(page, built)
    return built

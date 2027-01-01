"""The pages behind "Look closer" on a phone. Each is worked out on its own, when it is opened, so a tab never waits for them."""
from __future__ import annotations

from . import cashflow, phone, screens_cashflow, screens_spend, screens_worth, spending, wealth
from .common import Page


def _changes(page: Page):
    return screens_spend.changes(page, {'rising': spending.rising_categories(page), 'trend': spending.top_category_chart(page)})


def _categories(page: Page):
    rows = phone.category_rows(page)
    return screens_spend.categories(page, rows) if rows else None


def _map(page: Page):
    flow = cashflow.sankey(page)
    return screens_cashflow.money_map(page, flow) if flow['nodes'] else None


def _compare(page: Page):
    chart = cashflow.comparison_chart(page)
    return screens_cashflow.compare(page, chart) if chart else None


def _worth(draw):
    """Net worth's pages start from the same points as the tab; they are kept in the cache, one by one."""
    def build(page: Page):
        limit, start = wealth.history_start(page), page.period.start
        if limit is not None and start < limit:
            start = min(limit, page.period.end)
        series = wealth.series(page, start)
        points = series['points']
        return draw(page, points, limit, series) if points and any(series['total']) else None
    return build


def _over(page, points, limit):
    return screens_worth.Worth(page, phone.line_points(page, points, limit))


SCREENS = {
    'spend': {
        'categories': _categories, 'changes': _changes, 'weekdays': screens_spend.weekdays,
        'over-time': lambda page: screens_spend.over_time(page, {'cumulative': spending.cumulative_chart(page)}),
        'payment': screens_spend.payment, 'planned': screens_spend.planned,
        'budget': lambda page: screens_spend.budget(page, spending.budget_vs_actual(page)), 'next': screens_spend.coming,
    },
    'cashflow': {
        'income': lambda page: screens_cashflow.income(page, cashflow.income_sources(page), phone.month_windows(page)),
        'map': _map, 'rate': lambda page: screens_cashflow.rate(page, cashflow.rate_by_month(page)), 'compare': _compare,
    },
    'networth': {
        'worth': _worth(lambda page, points, limit, _series: screens_worth.worth(page, _over(page, points, limit))),
        'bridge': _worth(lambda page, points, _limit, _series: screens_worth.bridge(page, screens_worth.Worth(page, points))),
        'idle': _worth(lambda page, points, _limit, _series: screens_worth.idle(page, screens_worth.Worth(page, points))),
        'mix': _worth(lambda page, points, limit, _series: screens_worth.mix(page, _over(page, points, limit))),
        'debt': _worth(lambda page, points, limit, series: screens_worth.debt(page, _over(page, points, limit), wealth.debt_chart(page, series))),
    },
}


def build(page: Page, key: str) -> dict | None:
    """One page of the tab ``page.tab``, or None when there is nothing to show in this period."""
    if page.tab == 'spend' and page.summary.spending <= 0:
        return None
    return SCREENS[page.tab][key](page)

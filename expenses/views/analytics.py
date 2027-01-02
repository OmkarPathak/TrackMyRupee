"""The Analytics page: Spending, Cashflow and Net worth tabs under the app's unified filter toolbar.

Each tab is its own address (so the toolbar, which keeps the path and rewrites the query, works unchanged) and is
swapped over htmx; only the tab being looked at is computed. A finished tab is kept for a few minutes, per user,
language and filter combination, and any write by the user makes the next visit recompute it.
"""
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.cache import cache
from django.http import Http404
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.generic import TemplateView

from ..analytics import cashflow, heatmap, screens, spending, wealth, year_phone
from ..analytics.common import Page, cache_key, cache_seconds
from ..filters.definitions import ANALYTICS_FILTERS
from ..models import Expense, Income
from .mixins import HtmxPartialTemplateMixin

BUILDERS = {'spend': spending.build, 'cashflow': cashflow.build, 'networth': wealth.build}
TAB_URLS = {'spend': 'analytics', 'cashflow': 'analytics-cashflow', 'networth': 'analytics-networth'}


def _tab_label(tab: str) -> str:
    return {'spend': _('Spending'), 'cashflow': _('Cashflow'), 'networth': _('Net worth')}[tab]


class AnalyticsView(HtmxPartialTemplateMixin, LoginRequiredMixin, TemplateView):
    template_name = 'expenses/analytics.html'
    htmx_template_name = 'expenses/partials/_analytics_shell.html'
    tab = 'spend'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['tab'] = self.tab
        page = Page(self.request, self.tab)
        key = cache_key(page) if cache_seconds() else None
        data = cache.get(key) if key else None
        if data is None:
            data = BUILDERS[self.tab](page)
            if key:
                cache.set(key, data, cache_seconds())

        query = self.request.GET.urlencode()
        context.update(data)
        context.update({
            'filter_config': ANALYTICS_FILTERS,
            'applied_state': page.state,
            'phone_filter_count': len(page.state.get('filters', {})),
            'tabs': [{'key': t, 'label': _tab_label(t), 'active': t == self.tab,
                      'url': reverse(TAB_URLS[t]) + (f'?{query}' if query else '')} for t in BUILDERS],
            'range_text': page.range_text(*page.period.range),
            'compare_text': page.range_text(*page.period.compare) if page.period.compare else '',
            'compare_name': page.compare_name(),
            'granularity': page.period.granularity,
            'currency_symbol': page.money.symbol,
            'filters_active': page.filters_active,
            'include_capital_events': page.include_capital_events,
            'wrapped_year': page.period.end.year,
            # the Wrapped shortcut is only worth showing for a year that has something to tell
            'heat_url': self._heat_url(page),
            'screen_url': reverse('analytics-page', args=[self.tab, 'KEY']) + (f'?{query}' if query else ''),
            'nothing_yet': not (Expense.objects.filter(user=self.request.user).exists()
                                or Income.objects.filter(user=self.request.user).exists()),
            'wrapped_available': Expense.objects.filter(user=self.request.user, date__year=page.period.end.year).exists(),
        })
        return context

    def _heat_url(self, page) -> str:
        """Where the Spending tab fetches its year heatmap from: the same filters, and the year the period ends in."""
        query = self.request.GET.copy()
        query['year'] = page.period.end.year
        return reverse('analytics-heatmap') + '?' + query.urlencode()


class AnalyticsHeatmapView(LoginRequiredMixin, TemplateView):
    """The year heatmap card, fetched by the Spending tab after the page has drawn so it never holds the page up.

    It answers with the finished card, or with nothing at all when the year has no spending, and with a small
    "could not load" note if something goes wrong, so a problem here never reaches the rest of the tab.
    """
    template_name = 'expenses/partials/_analytics_heatmap.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        page = Page(self.request, 'spend')
        year = page.period.end.year
        asked = self.request.GET.get('year', '')
        if asked.isdigit() and 2000 <= int(asked) <= page.today.year:
            year = int(asked)
        try:
            context['heat'] = heatmap.build(page, year)
        except Exception:                                  # noqa: BLE001  (the rest of the page must not suffer)
            import logging
            logging.getLogger(__name__).exception('analytics heatmap failed')
            context['failed'] = True
        return context


class AnalyticsPhonePageView(LoginRequiredMixin, TemplateView):
    """One page behind "Look closer" on a phone, fetched when it is opened (expenses/analytics/screens.py)."""
    template_name = 'expenses/partials/_phone_page.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        tab, key = self.kwargs['tab'], self.kwargs['key']
        if key not in screens.SCREENS.get(tab, {}) and (tab, key) != ('spend', 'year'):
            raise Http404
        page = Page(self.request, tab)
        context['applied_state'] = page.state
        if key == 'year':
            context['year'] = year_phone.build(page, min(page.period.end.year, page.today.year))
            return context
        kept = f'{cache_key(page)}:{key}' if cache_seconds() else None
        found = cache.get(kept) if kept else None
        if found is None:
            found = screens.build(page, key) or {}
            if kept:
                cache.set(kept, found, cache_seconds())
        context['s'] = found
        return context

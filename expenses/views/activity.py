"""Settings, Activity: what was added, changed or deleted in the account."""
from datetime import timedelta

from django.contrib.auth.mixins import LoginRequiredMixin
from django.utils import timezone
from django.views.generic import ListView

from ..activity_page import GROUPS, dress
from ..filters import ACTIVITY_FILTERS, apply_filter_config
from ..models import Activity
from .mixins import HtmxPartialTemplateMixin

__all__ = ['ActivityView']


class ActivityView(LoginRequiredMixin, HtmxPartialTemplateMixin, ListView):
    template_name = 'expenses/activity.html'
    htmx_template_name = 'expenses/partials/_activity_list.html'
    paginate_by = 25

    def get_queryset(self):
        rows, self.applied_state = apply_filter_config(Activity.objects.filter(user=self.request.user), self.request, ACTIVITY_FILTERS)
        return rows

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        chosen = self.applied_state['filters'].get('about', [])
        today = timezone.localdate()
        context.update(
            rows=dress(context['object_list']), filter_config=ACTIVITY_FILTERS, applied_state=self.applied_state, groups=GROUPS,
            group=next((g for g in GROUPS if chosen == [g[0]]), None), today=today, yesterday=today - timedelta(days=1),
            narrowed=bool(self.applied_state['filters'] or self.applied_state['search'] or self.applied_state['time_period'] != 'all'),
        )
        return context

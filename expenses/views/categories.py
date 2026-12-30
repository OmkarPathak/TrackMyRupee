from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views import View
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from expenses.views.utils import bulk_problem_message, bulk_target_ids, get_safe_redirect_url

from ..filters import CATEGORY_LIST_FILTERS, apply_filter_config
from ..forms import CategoryForm
from ..models import Category
from ..posthog_utils import ph_capture
from .mixins import HtmxPartialTemplateMixin, UUIDOrIntLookupMixin, phone_filter_count


class CategoryListView(HtmxPartialTemplateMixin, LoginRequiredMixin, ListView):
    model = Category
    template_name = 'expenses/category_list.html'
    htmx_template_name = 'expenses/partials/_category_list.html'
    context_object_name = 'categories'
    paginate_by = 10

    paginate_queryset = ListView.paginate_queryset      # (get() below sends an old page link to the last page's own address)

    def get(self, request, *args, **kwargs):
        if request.GET.get('count_only'):
            return JsonResponse({'count': self.get_queryset().count()})
        try:
            return super().get(request, *args, **kwargs)
        except Http404 as exc:
            # When records are deleted, requested page can become out of range.
            if 'Invalid page' not in str(exc):
                raise

            queryset = self.get_queryset()
            paginator = Paginator(queryset, self.paginate_by)
            last_page = paginator.num_pages

            query_params = request.GET.copy()
            if last_page <= 1:
                query_params.pop('page', None)
            else:
                query_params['page'] = str(last_page)

            target_url = reverse('category-list')
            encoded = query_params.urlencode()
            if encoded:
                target_url = f"{target_url}?{encoded}"

            return redirect(target_url)

    def get_queryset(self):
        from ..budget_resolver import annotate_current_limit
        from ..budget_cycle import current_budget_month
        base_qs = annotate_current_limit(Category.objects.filter(user=self.request.user),
                                         current_budget_month(self.request.user, timezone.localdate()))
        queryset, self.applied_state = apply_filter_config(base_qs, self.request, CATEGORY_LIST_FILTERS)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['filter_config'] = CATEGORY_LIST_FILTERS
        context['applied_state'] = getattr(self, 'applied_state', {})
        context['search_query'] = (getattr(self, 'applied_state', {}) or {}).get('search', '')
        context['phone_filter_count'] = phone_filter_count(context['applied_state'], CATEGORY_LIST_FILTERS.default_sort)
        
        # Nudge context for upgrade banner
        profile = self.request.user.profile
        from finance_tracker.plans import get_limit
        limit = get_limit(profile.active_tier, 'budget_categories')
        
        reached_limit = not profile.can_add_category()
        context['reached_limit'] = reached_limit

        if limit != -1:
            total_categories = Category.objects.filter(user=self.request.user).count()
            if profile.active_tier == 'PLUS':
                upgrade_tier = 'PRO'
            else:
                upgrade_tier = 'PLUS'
            context['current_count'] = total_categories
            context['limit'] = limit
            context['nudge_current'] = total_categories
            context['nudge_limit'] = limit
            context['nudge_feature_name'] = 'categories'
            context['nudge_upgrade_tier'] = upgrade_tier
            context['nudge_at_limit'] = reached_limit
            if limit == 0:
                context['show_nudge'] = True
            else:
                context['show_nudge'] = total_categories >= max(1, int(limit * 0.6))
        
        from ..utils import BOOTSTRAP_ICONS
        context['bootstrap_icons'] = BOOTSTRAP_ICONS
        return context

@login_required
def create_category_ajax(request):
    import json
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            name = data.get('name', '').strip()
            if not name:
                return JsonResponse({'success': False, 'error': _('Name is required.')})
                
            profile = request.user.profile
            if not profile.can_add_category():
                return JsonResponse({'success': False, 'error': _('Category limit reached.')}, status=403)

            if Category.objects.filter(user=request.user, name__iexact=name).exists():
                return JsonResponse({'success': False, 'error': _('A category with this name already exists.')})
                
            category = Category.objects.create(user=request.user, name=name)
            return JsonResponse({'success': True, 'id': category.id, 'name': category.name})
        except Exception:
            return JsonResponse({'success': False, 'error': _('Something went wrong. Please try again.')}, status=400)
    return JsonResponse({'success': False}, status=405)

class CategoryCreateView(LoginRequiredMixin, CreateView):
    model = Category
    form_class = CategoryForm
    template_name = 'expenses/category_form.html'
    success_url = reverse_lazy('category-list')

    def form_valid(self, form):
        if not self.request.user.profile.can_add_category():
            messages.error(self.request, _("Category limit reached. Please upgrade."))
            return redirect('pricing')
        form.instance.user = self.request.user
        messages.success(self.request, _("Category created successfully!"))
        response = super().form_valid(form)
        ph_capture(self.request.user, 'category_created', {'has_budget_limit': bool(form.instance.limit)})
        return response

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.instance.user = self.request.user
        return form

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from ..utils import BOOTSTRAP_ICONS
        context['bootstrap_icons'] = BOOTSTRAP_ICONS
        # Check Limits
        current_count = Category.objects.filter(user=self.request.user).count()
        from finance_tracker.plans import get_limit
        limit = get_limit(self.request.user.profile.active_tier, 'budget_categories')

        context['reached_limit'] = not self.request.user.profile.can_add_category()
        context['category_limit'] = limit if limit != -1 else _('Unlimited')
        return context

class CategoryUpdateView(LoginRequiredMixin, UUIDOrIntLookupMixin, UpdateView):
    model = Category
    form_class = CategoryForm
    template_name = 'expenses/category_form.html'
    success_url = reverse_lazy('category-list')

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
            
        obj = self.get_object()
        profile = request.user.profile
        from finance_tracker.plans import get_limit
        limit = get_limit(profile.active_tier, 'budget_categories')
        if limit == -1: return super().dispatch(request, *args, **kwargs)
        categories = list(Category.objects.filter(user=request.user).order_by('id'))
        if obj in categories and categories.index(obj) >= limit:
            messages.error(request, _("This category is locked."))
            return redirect('category-list')
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        return Category.objects.filter(user=self.request.user)

    def get_success_url(self):
        next_url = self.request.POST.get('next') or self.request.GET.get('next')
        if next_url:
            return get_safe_redirect_url(self.request, next_url, super().get_success_url())
        return super().get_success_url()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from ..utils import BOOTSTRAP_ICONS
        context['bootstrap_icons'] = BOOTSTRAP_ICONS
        context['next_url'] = self.request.POST.get('next') or self.request.GET.get('next') or ''
        return context

    def form_valid(self, form):
        from django.contrib import messages
        from django.db import IntegrityError
        try:
            # Store old name to update related expenses
            old_name = self.get_object().name
            messages.success(self.request, _("Category updated successfully!"))
            response = super().form_valid(form)
            new_name = self.object.name
            
            if old_name != new_name:
                from ..models import CapitalEvent, Expense, ExpenseKeywordHint, RecurringTransaction
                # Budgets and reports match category names regardless of case, so the rename does too.
                for model in (Expense, RecurringTransaction, CapitalEvent, ExpenseKeywordHint):
                    model.objects.filter(user=self.request.user, category__iexact=old_name).update(category=new_name)
                
            ph_capture(self.request.user, 'category_updated', {})
            return response
        except IntegrityError:
            messages.error(self.request, _("This category already exists."))
            return self.form_invalid(form)

class CategoryDeleteView(LoginRequiredMixin, UUIDOrIntLookupMixin, DeleteView):
    model = Category
    success_url = reverse_lazy('category-list')
    def get_queryset(self): return Category.objects.filter(user=self.request.user)

    def form_valid(self, form):
        messages.success(self.request, _("Category deleted successfully."))
        ph_capture(self.request.user, 'category_deleted', {})
        return super().form_valid(form)


def _matching_categories(request):
    """Every category the list shows for its current filters, across all pages."""
    from ..budget_resolver import annotate_current_limit
    from ..budget_cycle import current_budget_month
    base = annotate_current_limit(Category.objects.filter(user=request.user),
                                  current_budget_month(request.user, timezone.localdate()))
    return apply_filter_config(base, request, CATEGORY_LIST_FILTERS)[0]


class CategoryBulkDeleteView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        category_ids, problem = bulk_target_ids(request, 'category_ids', lambda: _matching_categories(request))
        if problem:
            messages.error(request, bulk_problem_message(problem))
            return redirect(self.get_success_url())
        if not category_ids:
            messages.error(request, _('No categories selected for deletion.'))
            return redirect(self.get_success_url())

        categories_to_delete = list(Category.objects.filter(id__in=category_ids, user=request.user))
        deleted_count = len(categories_to_delete)

        if deleted_count > 0:
            for category in categories_to_delete:
                category.delete()   # per object so the category caches are cleared
            messages.success(request, ngettext(
                '%(count)d category deleted successfully.',
                '%(count)d categories deleted successfully.', deleted_count) % {'count': deleted_count})
            ph_capture(request.user, 'category_bulk_deleted', {'count': deleted_count})
        else:
            messages.warning(request, _('No valid categories found to delete.'))

        return redirect(self.get_success_url())

    def get_success_url(self):
        url = reverse('category-list')
        query = self.request.GET.copy()
        if self.request.POST.get('select_all_matching') == '1':
            query.pop('page', None)
        query_params = query.urlencode()
        if query_params:
            return f"{url}?{query_params}"
        return url

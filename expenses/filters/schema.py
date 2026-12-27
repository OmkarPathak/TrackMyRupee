import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Union

from django.utils.translation import gettext


def _translated(options):
    """Choices whose labels are written in the code (not the person's own names), in the page's language."""
    return [{**o, 'label': gettext(str(o['label']))} for o in options or []]


@dataclass
class FilterDef:
    key: str
    label: str
    type: str = 'multi_select'  # multi_select, single_select, range, boolean
    source: str = 'static'  # static, dynamic
    options: Optional[List[Union[str, Dict[str, str]]]] = None
    options_fn: Optional[Callable[..., List[Dict[str, str]]]] = None
    searchable: Optional[bool] = None
    field_name: Optional[str] = None
    lookup_expr: Optional[str] = None
    custom_filter_fn: Optional[Callable[..., Any]] = None

    def is_searchable(self) -> bool:
        if self.searchable is not None:
            return self.searchable
        if self.source == 'dynamic':
            return True
        if self.options and len(self.options) > 10:
            return True
        return False

    def get_options_list(self, user=None, q: str = '') -> List[Dict[str, str]]:
        """Returns option objects formatted as [{'value': val, 'label': label}, ...]"""
        raw_options = []
        if self.source == 'dynamic' and self.options_fn:
            raw_options = self.options_fn(user=user, q=q)
        elif self.options:
            raw_options = self.options

        formatted = []
        for opt in raw_options:
            if isinstance(opt, dict):
                val = str(opt.get('value', ''))
                lbl = str(opt.get('label', val))
                item = {**opt, 'value': val, 'label': lbl}
            elif isinstance(opt, (list, tuple)) and len(opt) == 2:
                val = str(opt[0])
                lbl = str(opt[1])
                item = {'value': val, 'label': lbl}
            else:
                val = str(opt)
                lbl = str(opt)
                item = {'value': val, 'label': lbl}
            
            if q and q.strip():
                query = q.strip().lower()
                if query not in val.lower() and query not in lbl.lower():
                    continue

            formatted.append(item)
        return formatted

    def to_dict(self) -> Dict[str, Any]:
        static_opts = []
        if self.source == 'static' and self.options:
            static_opts = _translated(self.get_options_list())
        
        return {
            'key': self.key,
            'label': gettext(self.label),
            'type': self.type,
            'source': self.source,
            'searchable': self.is_searchable(),
            'options': static_opts,
        }


@dataclass
class FilterSetConfig:
    page_key: str
    filters: List[FilterDef]
    sort_options: List[Dict[str, str]] = field(default_factory=list)
    default_sort: str = 'date_desc'
    # A page whose sort choices depend on a tab that is open: a function giving {tab: [{key, label}, ...]} (the first is the default)
    sort_groups: Optional[Any] = None
    default_time_range: str = 'this_month'
    supports_search: bool = True
    search_placeholder: str = 'Search description...'
    search_field: str = 'description'
    search_fields: Optional[List[str]] = None
    supports_time_period: bool = True
    supports_sort: bool = True
    external_chip_row: bool = False
    # Pages that are not lists of dated rows (the Budget page) can narrow the time-period menu to the
    # periods that make sense, skip the queryset date filter, and ignore the salary cycle.
    time_periods: Optional[List[str]] = None
    date_field: Optional[str] = 'date'
    calendar_months_only: bool = False
    # On a phone, "+ Filter" opens one sheet with every filter in it, instead of picking a filter and then its values
    phone_sheet: bool = False
    # False where the page has no one list to count (charts): the sheet's button just says "Show results"
    sheet_count: bool = True
    # The phone's filter sheet also offers the sort order (a page that hides the toolbar's Sort button on phones)
    sheet_sort: bool = False

    def get_filter(self, key: str) -> Optional[FilterDef]:
        for f in self.filters:
            if f.key == key:
                return f
        return None

    def _translated_sort_groups(self):
        groups = self.sort_groups() if callable(self.sort_groups) else self.sort_groups
        return {key: _translated(options) for key, options in groups.items()} if groups else groups

    def to_dict(self) -> Dict[str, Any]:
        return {
            'page_key': self.page_key,
            'phone_sheet': self.phone_sheet,
            'sheet_count': self.sheet_count,
            'sheet_sort': self.sheet_sort,
            'supports_search': self.supports_search,
            'search_placeholder': self.search_placeholder,
            'supports_time_period': self.supports_time_period,
            'supports_sort': self.supports_sort,
            'external_chip_row': self.external_chip_row,
            'time_periods': self.time_periods,
            'default_time_range': self.default_time_range,
            'default_sort': self.default_sort,
            'sort_options': _translated(self.sort_options),
            'sort_groups': self._translated_sort_groups(),
            'filters': [f.to_dict() for f in self.filters],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict())

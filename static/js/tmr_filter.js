/**
 * TrackMyRupee - Declarative Chip-Based Filter Toolbar System
 */

// Every value interpolated into an innerHTML template goes through this: option labels are
// user-named (categories, accounts), and filter values can arrive from the URL.
function escapeHtml(value) {
  return String(value === undefined || value === null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

const SHOWN_AT_FIRST = 7;      // values of a filter before "Show more"; a longer list also gets a search box

// A chip shows its value alone ("Account transfers", "UPI"). These filters keep their name in front, because the value
// does not say what it filters: "500 to 2,000", which side of a transfer an account is on, "Include in spending".
const CHIP_LABEL_PREFIX = new Set(['amount_range', 'from_account', 'to_account', 'capital_events']);
const FOLD_CHIPS_AT = 3;       // this many chosen filters fold into one pill on a phone (the CSS folds only there)

// The values of the filters that are asked for (accounts, categories), kept for a minute while the page stays open: a list
// that is filtered brings a new toolbar, which need not ask again. Saving anything forgets them.
const OPTIONS_LAST = 60000;
const sharedOptions = new Map();
document.addEventListener('htmx:afterRequest', (e) => {
  const config = e.detail && e.detail.requestConfig;
  if (config && String(config.verb).toLowerCase() !== 'get') sharedOptions.clear();
});

class TMRFilterSystem {
  constructor(pageKey) {
    this.pageKey = pageKey;
    this.storageKey = `tmr_filters:${pageKey}`;
    this.container = document.getElementById(`tmr-toolbar-${pageKey}`);
    if (!this.container) return;

    this.configScript = document.getElementById(`tmr-filter-config-${pageKey}`);
    this.stateScript = document.getElementById(`tmr-applied-state-${pageKey}`);
    this.chipRow = document.getElementById(`tmr-chip-row-${pageKey}`);

    this.config = this.configScript ? JSON.parse(this.configScript.textContent) : {};
    this.serverState = this.stateScript ? JSON.parse(this.stateScript.textContent) : {};
    this.state = this.sanitizeState(this.serverState);

    this.activePopover = null;
    this.dynamicOptionsCache = {};
    this.optionLabelCache = {};
    (this.config.filters || []).forEach(f => this.cacheOptionLabels(f.key, f.chosen));      // (the names of the values chosen)

    // Bound once so they can be added/removed cleanly across htmx re-inits
    this._onDocumentClick = this.handleDocumentClick.bind(this);
    this._onDocumentKeydown = this.handleDocumentKeydown.bind(this);

    this.init();
  }

  init() {
    this.restoreStateFromStorageOrURL();
    this.bindStaticEvents();
    this.renderChipRow();
  }

  // Called before a fresh instance takes over (e.g. after an htmx swap replaces the toolbar DOM)
  destroy() {
    clearTimeout(this._searchTimer);
    document.removeEventListener('click', this._onDocumentClick);
    document.removeEventListener('keydown', this._onDocumentKeydown);
    if (this._onTabShown) document.removeEventListener('shown.bs.tab', this._onTabShown);
    if (this._onTabKeydown) {
      document.removeEventListener('keydown', this._onTabKeydown);
    }
    this.closePopover();
  }

  handleDocumentClick(e) {
    if (this.activePopover && !this.activePopover.contains(e.target)) {
      this.closePopover();
    }
  }

  handleDocumentKeydown(e) {
    if (e.key === 'Escape' && this.activePopover) {
      this.closePopover();
    }
  }

  restoreStateFromStorageOrURL() {
    const urlParams = new URLSearchParams(window.location.search);
    const hasUrlParams = Array.from(urlParams.keys()).some(k => 
      k === 'search' || k === 'time_period' || k === 'sort' || k === 'year' || k === 'month' || this.isKnownFilterKey(k)
    );

    if (hasUrlParams) {
      // URL params present: read from URL and sync to sessionStorage
      this.syncStateFromURL(urlParams);
      this.saveStateToStorage();
    } else {
      // No URL params: check sessionStorage
      const stored = sessionStorage.getItem(this.storageKey);
      if (stored) {
        try {
          const parsed = JSON.parse(stored);
          this.state = this.sanitizeState(parsed);
          Object.entries(parsed.labels || {}).forEach(([key, opts]) => this.cacheOptionLabels(key, opts));
          // If stored state is non-default, trigger URL update and data reload if needed
          if (this.hasActiveFilters(this.state)) {
            this.applyStateToURLAndFetch(true);
          }
        } catch (e) {
          console.warn('Failed to parse stored filter state:', e);
        }
      }
    }
  }

  isKnownFilterKey(key) {
    return this.config.filters && this.config.filters.some(f => f.key === key);
  }

  sanitizeState(rawState) {
    const s = this.serverState || {};
    const clean = {
      search: rawState.search || '',
      time_period: rawState.time_period || this.config.default_time_range || 'this_month',
      start_date: rawState.start_date || '',
      end_date: rawState.end_date || '',
      whole_month: rawState.whole_month || null,
      sort: rawState.sort || this.config.default_sort || 'date_desc',
      cycle_active: s.cycle_active !== undefined ? s.cycle_active : (rawState.cycle_active || false),
      cycle_range: s.cycle_range !== undefined ? s.cycle_range : (rawState.cycle_range || ''),
      prev_cycle_range: s.prev_cycle_range !== undefined ? s.prev_cycle_range : (rawState.prev_cycle_range || ''),
      calendar_month_range: s.calendar_month_range !== undefined ? s.calendar_month_range : (rawState.calendar_month_range || ''),
      last_month_range: s.last_month_range !== undefined ? s.last_month_range : (rawState.last_month_range || ''),
      last_3_months_range: s.last_3_months_range !== undefined ? s.last_3_months_range : (rawState.last_3_months_range || ''),
      today_range: s.today_range !== undefined ? s.today_range : (rawState.today_range || ''),
      this_year_range: s.this_year_range !== undefined ? s.this_year_range : (rawState.this_year_range || ''),
      cycle_day: s.cycle_day !== undefined ? s.cycle_day : (rawState.cycle_day || 0),
      cycle_total_days: s.cycle_total_days !== undefined ? s.cycle_total_days : (rawState.cycle_total_days || 0),
      cycle_pct: s.cycle_pct !== undefined ? s.cycle_pct : (rawState.cycle_pct || 0),
      salary_date: s.salary_date !== undefined ? s.salary_date : (rawState.salary_date || 1),
      is_current_period_cycle: s.is_current_period_cycle !== undefined ? s.is_current_period_cycle : (rawState.is_current_period_cycle || false),
      filters: {},
    };

    if (rawState.filters && typeof rawState.filters === 'object') {
      for (const [key, vals] of Object.entries(rawState.filters)) {
        if (this.isKnownFilterKey(key)) {
          clean.filters[key] = Array.isArray(vals) ? vals : [vals];
        }
      }
    }
    return clean;
  }

  syncStateFromURL(urlParams) {
    this.state.search = urlParams.get('search') || urlParams.get('q') || '';
    this.state.time_period = urlParams.get('time_period') || this.config.default_time_range || 'this_month';
    this.state.start_date = urlParams.get('start_date') || '';
    this.state.end_date = urlParams.get('end_date') || '';
    // A month named in the address (?year=2026&month=11, as the month arrows do): the server says which days that is
    const [year, month, server] = [urlParams.get('year'), urlParams.get('month'), this.serverState];
    this.state.whole_month = null;
    if (year && month && !urlParams.get('time_period') && !this.state.start_date && !this.state.end_date
        && server.time_period === 'custom' && server.start_date && server.end_date) {
      Object.assign(this.state, { time_period: 'custom', start_date: server.start_date, end_date: server.end_date });
      this.state.whole_month = { year, month, start: server.start_date, end: server.end_date };
    }
    this.state.sort = urlParams.get('sort') || this.config.default_sort || 'date_desc';

    this.state.filters = {};
    if (this.config.filters) {
      for (const f of this.config.filters) {
        const vals = urlParams.getAll(f.key).filter(v => v && v.trim());
        if (vals.length > 0) {
          this.state.filters[f.key] = vals;
        }
      }
    }
  }

  saveStateToStorage() {
    const toStore = {
      search: this.state.search,
      time_period: this.state.time_period,
      start_date: this.state.start_date,
      end_date: this.state.end_date,
      whole_month: this.state.whole_month,
      sort: this.state.sort,
      filters: this.state.filters,
      labels: this.chosenLabels(),
    };
    sessionStorage.setItem(this.storageKey, JSON.stringify(toStore));
  }

  // What the chosen values are called, kept with them: coming back to the page draws the chips before the server has answered
  chosenLabels() {
    const out = {};
    for (const [key, values] of Object.entries(this.state.filters || {})) {
      const known = this.optionLabelCache[key] || {};
      out[key] = values.filter(v => known[v]).map(v => ({ value: v, label: known[v] }));
    }
    return out;
  }

  hasActiveFilters(state) {
    if (!state) state = this.state;
    const hasSearch = !!(state.search && state.search.trim());
    const hasTime = this.config.supports_time_period !== false && state.time_period && state.time_period !== (this.config.default_time_range || 'this_month');
    const hasChips = Object.keys(state.filters || {}).length > 0;
    return hasSearch || hasTime || hasChips;
  }

  bindStaticEvents() {
    // Search input
    const searchInput = this.container.querySelector('.tmr-search-input');
    const searchBox = this.container.querySelector('.tmr-search-box');
    const searchClearBtn = this.container.querySelector('.tmr-search-clear-btn');
    if (searchInput) {
      let isExplicitUserInteraction = !!window.__tmrPreserveSearchFocus;

      const allowFocus = () => {
        isExplicitUserInteraction = true;
        searchInput.dataset.userActive = '1';
      };

      if (searchBox) {
        searchBox.addEventListener('pointerdown', allowFocus);
        searchBox.addEventListener('mousedown', allowFocus);
        searchBox.addEventListener('touchstart', allowFocus, { passive: true });
      }

      searchInput.addEventListener('pointerdown', allowFocus);
      searchInput.addEventListener('mousedown', allowFocus);
      searchInput.addEventListener('touchstart', allowFocus, { passive: true });

      // Support explicit keyboard Tab navigation into the search input
      this._onTabKeydown = (e) => {
        if (e.key === 'Tab') {
          isExplicitUserInteraction = true;
          searchInput.dataset.userActive = '1';
          setTimeout(() => {
            if (document.activeElement !== searchInput) {
              delete searchInput.dataset.userActive;
              isExplicitUserInteraction = false;
            }
          }, 200);
        }
      };
      document.addEventListener('keydown', this._onTabKeydown);

      // Prevent any automatic focusing on initial load, bfcache, or swaps
      searchInput.addEventListener('focus', (e) => {
        if (!isExplicitUserInteraction && !window.__tmrPreserveSearchFocus) {
          e.preventDefault();
          delete searchInput.dataset.userActive;
          searchInput.blur();
        }
      });

      searchInput.addEventListener('blur', () => {
        isExplicitUserInteraction = false;
        delete searchInput.dataset.userActive;
      });

      // If preserved from an active search input debounce swap, restore focus & caret
      if (window.__tmrPreserveSearchFocus) {
        window.__tmrPreserveSearchFocus = false;
        isExplicitUserInteraction = true;
        searchInput.dataset.userActive = '1';
        // (already in it: the cursor, or the text they have selected, is left as it is)
        if (document.activeElement !== searchInput) {
          searchInput.focus();
          const len = searchInput.value.length;
          searchInput.setSelectionRange(len, len);
        }
      } else {
        // Enforce blur across initial execution, microtasks, and page lifecycle events
        if (document.activeElement === searchInput) {
          searchInput.blur();
        }
        [0, 50, 150, 300].forEach(delay => {
          setTimeout(() => {
            if (!isExplicitUserInteraction && document.activeElement === searchInput) {
              searchInput.blur();
            }
          }, delay);
        });

        window.addEventListener('load', () => {
          if (!isExplicitUserInteraction && document.activeElement === searchInput) {
            searchInput.blur();
          }
        }, { once: true });

        window.addEventListener('pageshow', () => {
          if (!isExplicitUserInteraction && document.activeElement === searchInput) {
            searchInput.blur();
          }
        });
      }

      const updateSearchClearVisibility = () => {
        if (searchClearBtn) {
          const hasText = !!(searchInput.value && searchInput.value.length > 0);
          searchClearBtn.style.display = hasText ? 'inline-flex' : 'none';
        }
      };

      searchInput.addEventListener('input', (e) => {
        updateSearchClearVisibility();
        clearTimeout(this._searchTimer);
        this._searchTimer = setTimeout(() => {
          const newSearch = e.target.value.trim();
          const prevSearch = (this.state.search || '').trim();
          if (newSearch === prevSearch) return;

          this.state.search = newSearch;
          if (newSearch) {
            this.trackFilterEvent('filter_search_entered', { query_length: newSearch.length });
          }
          if (document.activeElement === searchInput) {
            window.__tmrPreserveSearchFocus = true;
          }
          this.onStateChanged();
        }, 450);
      });

      searchInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          clearTimeout(this._searchTimer);
          const newSearch = searchInput.value.trim();
          const prevSearch = (this.state.search || '').trim();
          if (newSearch !== prevSearch) {
            this.state.search = newSearch;
            if (document.activeElement === searchInput) {
              window.__tmrPreserveSearchFocus = true;
            }
            this.onStateChanged();
          }
        }
      });

      const clearSearch = () => {
        if (!searchInput.value && !this.state.search) return;
        this.trackFilterEvent('filter_search_cleared');
        searchInput.value = '';
        updateSearchClearVisibility();
        this.state.search = '';
        if (this._searchTimer) {
          clearTimeout(this._searchTimer);
        }
        const isFinePointer = window.matchMedia && window.matchMedia('(pointer: fine)').matches;
        if (isFinePointer) {
          window.__tmrPreserveSearchFocus = true;
          allowFocus();
          searchInput.focus();
        } else {
          window.__tmrPreserveSearchFocus = false;
        }
        this.onStateChanged();
      };

      if (searchClearBtn) {
        updateSearchClearVisibility();
        searchClearBtn.addEventListener('pointerdown', (e) => e.stopPropagation());
        searchClearBtn.addEventListener('mousedown', (e) => e.stopPropagation());
        searchClearBtn.addEventListener('touchstart', (e) => e.stopPropagation(), { passive: true });
        searchClearBtn.addEventListener('click', (e) => {
          e.preventDefault();
          e.stopPropagation();
          clearSearch();
        });
      }

      searchInput.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && searchInput.value) {
          e.preventDefault();
          e.stopPropagation();
          clearSearch();
        }
      });
    }

    // Time Dropdown
    const timeBtn = this.container.querySelector('#tmr-time-dropdown-btn');
    if (timeBtn) {
      const labelSpan = timeBtn.querySelector('.tmr-time-label');
      const timeIcon = timeBtn.querySelector('.tmr-btn-icon');
      if (labelSpan) {
        if (this.state.time_period === 'custom') {
          labelSpan.textContent = this.formatDateRange(this.state.start_date, this.state.end_date);
          if (timeIcon) timeIcon.className = 'bi bi-calendar3 tmr-btn-icon';
        } else if (this.state.time_period === 'today') {
          labelSpan.textContent = gettext('Today');
          if (timeIcon) timeIcon.className = 'bi bi-calendar3 tmr-btn-icon';
        } else if (this.state.cycle_active) {
          if (this.state.time_period === 'this_month' && this.state.cycle_range) {
            labelSpan.innerHTML = `<span class="tmr-cycle-prefix d-none d-md-inline">${gettext('Salary Cycle')} •&nbsp;</span>${escapeHtml(this.state.cycle_range)}`;
            if (timeIcon) timeIcon.className = 'bi bi-arrow-repeat text-teal tmr-btn-icon';
          } else if (this.state.time_period === 'last_month' && this.state.prev_cycle_range) {
            labelSpan.innerHTML = `<span class="tmr-cycle-prefix d-none d-md-inline">${gettext('Previous Cycle')} •&nbsp;</span>${escapeHtml(this.state.prev_cycle_range)}`;
            if (timeIcon) timeIcon.className = 'bi bi-arrow-repeat text-teal tmr-btn-icon';
          } else if (this.state.time_period === 'calendar_month' && this.state.calendar_month_range) {
            labelSpan.innerHTML = `<span class="tmr-cycle-prefix d-none d-md-inline">${gettext('Calendar Month')} •&nbsp;</span>${escapeHtml(this.state.calendar_month_range)}`;
            if (timeIcon) timeIcon.className = 'bi bi-calendar3 tmr-btn-icon';
          } else {
            const plain = this.plainPeriodLabel(this.state.time_period);
            if (plain) labelSpan.textContent = plain;
          }
        } else {
          if (timeIcon) timeIcon.className = 'bi bi-calendar3 tmr-btn-icon';
          const plain = this.plainPeriodLabel(this.state.time_period);
          if (plain) labelSpan.textContent = plain;
        }
      }
      if (this.state.cycle_active && this.state.cycle_range) {
        timeBtn.title = `Salary cycle active (Day ${this.state.salary_date || 1}): ${this.state.cycle_range}`;
      } else {
        timeBtn.title = gettext('Time period');
      }
      timeBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.toggleTimePopover(timeBtn);
      });
    }

    // + Filter Button
    const addFilterBtn = this.container.querySelector('#tmr-add-filter-btn');
    if (addFilterBtn) {
      this.askAheadFor(addFilterBtn, this.config.filters || []);
      addFilterBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.toggleAddFilterPopover(addFilterBtn);
      });
    }

    // Sort Dropdown
    const sortBtn = this.container.querySelector('#tmr-sort-dropdown-btn');
    if (sortBtn) {
      sortBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.toggleSortPopover(sortBtn);
      });
    }

    // The Sort label follows the tab that is open (a page with sort groups)
    if (this.config.sort_groups) {
      this.refreshSortLabel();
      this._onTabShown = () => this.refreshSortLabel();
      document.addEventListener('shown.bs.tab', this._onTabShown);
    }

    // Document Outside Click & Escape Key
    document.addEventListener('click', this._onDocumentClick);
    document.addEventListener('keydown', this._onDocumentKeydown);
  }

  renderChipRow() {
    if (!this.chipRow) return;
    this.chipRow.innerHTML = '';

    const activeKeys = Object.keys(this.state.filters || {});
    if (activeKeys.length === 0) return;

    activeKeys.forEach(filterKey => {
      const filterDef = this.getFilterDef(filterKey);
      if (!filterDef) return;

      const selectedVals = this.state.filters[filterKey] || [];
      const isUnset = selectedVals.length === 0;

      const chip = document.createElement('div');
      chip.className = `tmr-chip ${isUnset ? 'tmr-chip-unset' : ''}`;
      chip.dataset.filterKey = filterKey;

      // A filter with no value yet is named too: "Any" alone says nothing
      const showPrefix = isUnset || CHIP_LABEL_PREFIX.has(filterKey);

      // Value Button
      const valBtn = document.createElement('button');
      valBtn.type = 'button';
      valBtn.className = 'tmr-chip-value-btn';

      const valText = this.formatChipValueText(filterDef, selectedVals);
      const prefixHtml = showPrefix
        ? `<span class="tmr-chip-prefix">${escapeHtml(filterDef.label)}</span>`
        : '';
      valBtn.innerHTML = `${prefixHtml}<span class="tmr-chip-text">${escapeHtml(valText)}</span><i class="bi bi-caret-down-fill" aria-hidden="true"></i>`;
      const nameChip = (text) => {                                 // the field is still named for a screen reader and on hover
        valBtn.title = `${filterDef.label}: ${text}`;
        valBtn.setAttribute('aria-label', valBtn.title);
      };
      nameChip(valText);
      valBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.toggleChipValuePopover(valBtn, filterDef);
      });
      this.askAheadFor(valBtn, [filterDef]);
      chip.appendChild(valBtn);

      // Async fetch dynamic options if label is currently uncached (showing raw ID)
      if (!isUnset && filterDef.source === 'dynamic') {
        const firstVal = String(selectedVals[0]);
        if (!this.optionLabelCache[filterKey] || !this.optionLabelCache[filterKey][firstVal]) {
          this.fetchFilterOptions(filterDef).then(() => {
            const updatedText = this.formatChipValueText(filterDef, selectedVals);
            const textSpan = valBtn.querySelector('.tmr-chip-text');
            if (textSpan) {
              textSpan.textContent = updatedText;
              nameChip(updatedText);
              this.nameFoldedChips();
            }
          });
        }
      }

      // Remove X Button
      const removeBtn = document.createElement('button');
      removeBtn.type = 'button';
      removeBtn.className = 'tmr-chip-remove-btn';
      removeBtn.innerHTML = '<i class="bi bi-x-lg" aria-hidden="true"></i>';
      removeBtn.setAttribute('aria-label', `${gettext('Remove')}: ${filterDef.label}`);
      removeBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.removeFilterChip(filterKey);
      });
      chip.appendChild(removeBtn);

      this.chipRow.appendChild(chip);
    });

    // Clear All Button
    const clearAllBtn = document.createElement('button');
    clearAllBtn.type = 'button';
    clearAllBtn.className = 'tmr-clear-all-btn';
    clearAllBtn.textContent = gettext('Clear all');
    clearAllBtn.addEventListener('click', () => {
      this.clearAllChips();
    });
    this.chipRow.appendChild(clearAllBtn);
    this.foldChips(clearAllBtn);
  }

  /* On a phone, three or more chosen filters are one pill, "3 filters  HDFC, Cash, ...", that opens to the pills themselves.
     Opened stays opened for this tab: taking filters off one by one reloads the page each time. */
  foldChips(clearAllBtn) {
    const chips = this.chipRow.querySelectorAll('.tmr-chip');
    const openKey = `tmr_chips_open:${this.pageKey}`;
    let open = false;
    try { open = sessionStorage.getItem(openKey) === '1'; } catch (e) { /* private mode */ }
    this.chipRow.classList.remove('tmr-chips-folded');
    if (chips.length < FOLD_CHIPS_AT) {
      try { sessionStorage.removeItem(openKey); } catch (e) { /* private mode */ }
      return;
    }
    if (this.chipRow.querySelector('.tmr-chip-unset')) return;        // its value is being picked

    const summary = document.createElement('div');
    summary.className = 'tmr-chip tmr-chip-summary';
    summary.innerHTML = `<button type="button" class="tmr-chip-value-btn"><span class="tmr-chip-count">${escapeHtml(interpolate(gettext('%s filters'), [chips.length]))}</span>`
      + '<span class="tmr-chip-names"></span><i class="bi bi-caret-down-fill" aria-hidden="true"></i></button>';
    const less = document.createElement('button');
    less.type = 'button';
    less.className = 'tmr-clear-all-btn tmr-chips-less';
    less.textContent = gettext('Show less');
    this.chipRow.prepend(summary);
    clearAllBtn.before(less);
    this.nameFoldedChips();

    const more = summary.querySelector('button');
    const show = (opened) => {
      this.chipRow.classList.toggle('tmr-chips-folded', !opened);
      more.setAttribute('aria-expanded', String(opened));
      less.setAttribute('aria-expanded', String(opened));
    };
    const choose = (opened) => {
      try { sessionStorage.setItem(openKey, opened ? '1' : '0'); } catch (e) { /* private mode */ }
      show(opened);
      (opened ? chips[0].querySelector('button') : more).focus({ preventScroll: true });
    };
    more.addEventListener('click', () => choose(true));
    less.addEventListener('click', () => choose(false));
    show(open);
  }

  nameFoldedChips() {
    const summary = this.chipRow.querySelector('.tmr-chip-summary');
    if (!summary) return;
    const chips = [...this.chipRow.querySelectorAll('.tmr-chip[data-filter-key] .tmr-chip-value-btn')];
    summary.querySelector('.tmr-chip-names').textContent = chips.map(c => c.querySelector('.tmr-chip-text').textContent).join(', ');
    summary.querySelector('button').setAttribute('aria-label',
      `${summary.querySelector('.tmr-chip-count').textContent}. ${chips.map(c => c.title).join(', ')}`);
  }

  cacheOptionLabels(filterKey, opts) {
    if (!this.optionLabelCache[filterKey]) {
      this.optionLabelCache[filterKey] = {};
    }
    if (Array.isArray(opts)) {
      opts.forEach(opt => {
        if (typeof opt === 'object' && opt !== null && opt.value !== undefined) {
          this.optionLabelCache[filterKey][String(opt.value)] = String(opt.label || opt.value);
        } else if (opt !== undefined && opt !== null) {
          this.optionLabelCache[filterKey][String(opt)] = String(opt);
        }
      });
    }
  }

  getOptionLabel(filterDef, val) {
    if (val === undefined || val === null || val === '') return '';
    const key = filterDef.key;
    const strVal = String(val);

    if (this.optionLabelCache[key] && this.optionLabelCache[key][strVal]) {
      return this.optionLabelCache[key][strVal];
    }

    if (filterDef.options && Array.isArray(filterDef.options)) {
      for (const opt of filterDef.options) {
        if (typeof opt === 'object' && opt !== null) {
          if (String(opt.value) === strVal) {
            const lbl = String(opt.label || opt.value);
            this.cacheOptionLabels(key, [opt]);
            return lbl;
          }
        } else if (String(opt) === strVal) {
          return String(opt);
        }
      }
    }
    return strVal;
  }

  formatChipValueText(filterDef, selectedVals) {
    if (!selectedVals || selectedVals.length === 0) {
      return 'Any';
    }
    const firstVal = selectedVals[0];
    // Not known yet, or not in the list any more (an account that was removed): the name of the filter, never the code it is stored as
    const known = (this.optionLabelCache[filterDef.key] || {})[String(firstVal)];
    const isCode = /^(none|\d+|[A-Z0-9]+(_[A-Z0-9]+)+)$/.test(String(firstVal));
    const named = filterDef.source !== 'dynamic' || known || (this.dynamicOptionsCache[`${filterDef.key}:`] && !isCode);
    const firstLabel = named ? this.getOptionLabel(filterDef, firstVal) : filterDef.label;
    const displayFirst = firstLabel.length > 18 ? firstLabel.substring(0, 18) + '...' : firstLabel;

    if (selectedVals.length === 1) {
      return displayFirst;
    }
    return `${displayFirst} +${selectedVals.length - 1}`;
  }

  getFilterDef(key) {
    return this.config.filters ? this.config.filters.find(f => f.key === key) : null;
  }

  removeFilterChip(key) {
    this.trackFilterEvent('filter_chip_removed', { filter_key: key });
    delete this.state.filters[key];
    this.onStateChanged();
  }

  clearAllChips() {
    this.trackFilterEvent('filter_cleared_all');
    this.state.filters = {};
    this.onStateChanged();
  }

  closePopover() {
    if (this.activePopover) {
      this.activePopover.remove();
      this.activePopover = null;
    }
    if (this.activeBackdrop) {
      this.activeBackdrop.remove();
      this.activeBackdrop = null;
      document.body.style.overflow = '';
    }
  }

  isMobileViewport() {
    return window.innerWidth < 768;
  }

  trackFilterEvent(eventName, properties = {}) {
    try {
      const consentGranted = localStorage.getItem('cookieConsent') === 'accepted';
      const eventData = {
        page: this.pageKey,
        device: this.isMobileViewport() ? 'mobile' : 'desktop',
        ...properties,
      };

      // PostHog Product Analytics
      if (typeof window.posthog !== 'undefined' && typeof window.posthog.capture === 'function' && consentGranted) {
        window.posthog.capture(eventName, eventData);
      }

      // Google Analytics 4
      if (typeof window.gtag === 'function' && consentGranted) {
        window.gtag('event', eventName, eventData);
      }
    } catch (e) {
      // Analytics failures must never break the filter UI
    }
  }

  openPopover(anchorEl, contentHtml, onMounted, extraClass = '', title = '') {
    this.closePopover();

    const popover = document.createElement('div');
    popover.className = `tmr-popover-menu ${extraClass}`.trim();
    popover.innerHTML = contentHtml;

    // On a phone the menu is a drawer, dressed like the add-expense one: handle, title, round close button
    if (this.isMobileViewport() && title) {
      popover.classList.add('tmr-drawer');
      popover.setAttribute('role', 'dialog');
      popover.setAttribute('aria-label', title);
      popover.insertAdjacentHTML('afterbegin', `
        <div class="tmr-drawer-head">
          <div class="drawer-handle-pill" aria-hidden="true"></div>
          <div class="tmr-drawer-bar">
            <span class="tmr-drawer-title">${escapeHtml(title)}</span>
            <button type="button" class="btn-close-drawer" aria-label="${gettext('Close')}"><i class="bi bi-x-lg" aria-hidden="true"></i></button>
          </div>
        </div>`);
      popover.querySelector('.btn-close-drawer').addEventListener('click', (e) => { e.stopPropagation(); this.closePopover(); });
    }

    if (this.isMobileViewport()) {
      // On mobile the popover becomes a floating bottom sheet (see tmr_filter.css),
      // so it doesn't need anchor-relative positioning - just a dimming backdrop.
      const backdrop = document.createElement('div');
      backdrop.className = 'tmr-popover-backdrop';
      backdrop.addEventListener('click', () => this.closePopover());
      document.body.appendChild(backdrop);
      this.activeBackdrop = backdrop;
      document.body.style.overflow = 'hidden';
    }

    document.body.appendChild(popover);
    this.activePopover = popover;

    if (!this.isMobileViewport()) {
      this.positionPopover(anchorEl, popover);
    }

    if (onMounted) {
      onMounted(popover);
    }
  }

  positionPopover(anchorEl, popover) {
    const rect = anchorEl.getBoundingClientRect();
    const scrollTop = window.pageYOffset || document.documentElement.scrollTop;
    const scrollLeft = window.pageXOffset || document.documentElement.scrollLeft;
    const popoverWidth = popover.offsetWidth || 310;
    const viewportWidth = document.documentElement.clientWidth || window.innerWidth;

    let left = rect.left + scrollLeft;
    if (rect.left + popoverWidth > viewportWidth - 12) {
      left = Math.max(12 + scrollLeft, viewportWidth - popoverWidth - 12 + scrollLeft);
    }

    popover.style.top = `${rect.bottom + scrollTop + 6}px`;
    popover.style.left = `${left}px`;
  }

  // --- Popover 1: + Filter Menu ---
  // A phone, on a page that asks for it: every filter in one sheet; nothing changes until "Show results"
  // It opens at the tap. Values that have to be asked for (accounts, categories) fill in as they arrive.
  openFilterSheet(anchorEl) {
    const filters = this.config.filters || [];
    const options = filters.map(f => this.knownFilterOptions(f));       // null: still to be asked for
    options.forEach((known, i) => { if (known) this.cacheOptionLabels(filters[i].key, known); });
    const draft = {};
    Object.entries(this.state.filters || {}).forEach(([k, v]) => { draft[k] = [...v]; });
    const chip = (f, o) => {
      const on = (draft[f.key] || []).includes(String(o.value));
      return `<button type="button" class="btn btn-sm rounded-pill fw-semibold px-3 text-nowrap tmr-sheet-chip" aria-pressed="${on}" data-filter-key="${escapeHtml(f.key)}" data-value="${escapeHtml(o.value)}">${escapeHtml(o.label)}</button>`;
    };
    const optionsHtml = (f, i) => {
      const { lead, rest } = this.splitOptions(options[i], draft[f.key] || []);
      const more = rest.map(o => chip(f, o).replace('<button ', '<button data-extra hidden ')).join('');
      return lead.map(o => chip(f, o)).join('') + more
        + (rest.length ? `<button type="button" class="btn btn-link btn-sm text-decoration-none tmr-sheet-more" aria-expanded="false">${gettext('Show more')}</button>` : '');
    };
    const chosen = (i) => (options[i] || []).filter(o => (draft[filters[i].key] || []).includes(String(o.value))).map(o => o.label).join(', ');
    const withSort = !!this.config.sheet_sort;
    // a long list (accounts, categories) gets a box that narrows its pills as the person types
    const searchBox = (f) => {
      const words = escapeHtml(interpolate(gettext('Search %s...'), [f.label.toLowerCase()]));
      return `<input type="search" class="form-control tmr-sheet-search" autocomplete="off" enterkeyhint="search" placeholder="${words}" aria-label="${words}">
        <div class="tmr-sheet-none text-muted small" hidden>${gettext('No matches')}</div>`;
    };
    // one section is open at a time: the first with a choice made, else the first
    const isShown = (i) => !options[i] || options[i].length > 0;
    const firstOpen = () => {
      const shown = filters.map((f, i) => i).filter(isShown);
      return shown.find(i => draft[filters[i].key]) ?? (withSort ? undefined : shown[0]);
    };
    const first = firstOpen();
    const panelHtml = (f, i) => options[i]
      ? `${options[i].length > SHOWN_AT_FIRST ? searchBox(f) : ''}<div class="tmr-sheet-options">${optionsHtml(f, i)}</div>`
      : `<div class="text-muted small pb-3" role="status">${gettext('Loading options...')}</div>`;
    const nothing = `<div class="text-muted py-3">${gettext('Nothing to filter yet')}</div>`;
    const defaultSort = this.config.default_sort || 'date_desc';
    const sortChoices = this.config.sort_groups ? this.sortGroupChoices() : (this.config.sort_options || []);
    let draftSort = this.config.sort_groups ? this.currentSortKey() : (this.state.sort || defaultSort);
    const sortHtml = withSort && sortChoices.length ? `
      <div class="tmr-sheet-group" role="group" aria-label="${escapeHtml(gettext('Sort by'))}">
        <div class="tmr-sheet-label tmr-sheet-sort-label">${escapeHtml(gettext('Sort by'))}</div>
        <div class="tmr-sheet-options">${sortChoices.map(o =>
          `<button type="button" class="btn btn-sm rounded-pill fw-semibold px-3 text-nowrap tmr-sheet-chip tmr-sheet-sort" aria-pressed="${o.key === draftSort}" data-sort-key="${escapeHtml(o.key)}">${escapeHtml(o.label)}</button>`).join('')}</div>
      </div>` : '';
    const html = `
      <div class="tmr-sheet-body">
        ${sortHtml}
        ${filters.map((f, i) => isShown(i) ? `
          <div class="tmr-sheet-group" role="group" aria-label="${escapeHtml(f.label)}" data-group="${i}">
            <button type="button" class="tmr-sheet-head" aria-expanded="${i === first && !!options[i]}">
              <span class="tmr-sheet-label">${escapeHtml(f.label)}</span>
              <span class="tmr-sheet-chosen">${escapeHtml(chosen(i))}</span>
              <i class="bi bi-chevron-down" aria-hidden="true"></i>
            </button>
            <div class="tmr-sheet-panel${i === first && options[i] ? ' open' : ''}"><div>${panelHtml(f, i)}</div></div>
          </div>` : '').join('')}
        ${filters.some((f, i) => isShown(i)) ? '' : nothing}
      </div>
      <div class="tmr-popover-footer tmr-sheet-foot">
        <button type="button" class="btn btn-action-cancel tmr-sheet-clear">${gettext('Clear all')}</button>
        <button type="button" class="btn btn-action-primary tmr-sheet-apply">${gettext('Show results')}</button>
      </div>`;

    this.openPopover(anchorEl, html, (popover) => {
      const apply = popover.querySelector('.tmr-sheet-apply');
      let asked = 0;
      const count = () => {
        if (this.config.sheet_count === false) return;
        const kept = this.state.filters;
        this.state.filters = draft;
        const query = this.buildQueryString();
        this.state.filters = kept;
        const turn = ++asked;
        fetch(`${window.location.pathname}?${query}${query ? '&' : ''}count_only=1`, { credentials: 'same-origin' })
          .then(r => r.json())
          .then(j => {
            if (turn === asked) apply.textContent = interpolate(ngettext('Show %s result', 'Show %s results', j.count), [j.count_text || j.count]);
          })
          .catch(() => { apply.textContent = gettext('Show results'); });
      };
      // A search looks at every value; without one, the values used less are hidden until "Show more" (a chosen one never is)
      const narrow = (list, typed) => {
        const more = list.querySelector('.tmr-sheet-more');
        const all = !more || more.getAttribute('aria-expanded') === 'true';
        let shownCount = 0;
        list.querySelectorAll('.tmr-sheet-chip').forEach(c => {
          c.hidden = typed ? !c.textContent.toLowerCase().includes(typed)
            : !all && 'extra' in c.dataset && c.getAttribute('aria-pressed') !== 'true';
          if (!c.hidden) shownCount++;
        });
        if (more) more.hidden = !!typed;
        return shownCount;
      };
      popover.addEventListener('input', (e) => {
        if (!e.target.classList.contains('tmr-sheet-search')) return;
        const panel = e.target.parentElement;
        const list = panel.querySelector('.tmr-sheet-options');
        // the sheet keeps its height while the list narrows, or it would drop behind the phone's keyboard. (The sheet,
        // not this section: the filters below move up to follow the matches.)
        if (!popover.style.height) popover.style.height = `${popover.offsetHeight}px`;
        const typed = e.target.value.trim().toLowerCase();
        const shownCount = narrow(list, typed);
        panel.querySelector('.tmr-sheet-none').hidden = shownCount > 0;
        e.target.closest('.tmr-sheet-group').scrollIntoView({ block: 'nearest' });
      });
      popover.addEventListener('focusin', (e) => {
        if (e.target.classList.contains('tmr-sheet-search')) e.target.closest('.tmr-sheet-group').scrollIntoView({ block: 'start' });
      });
      popover.addEventListener('click', (e) => {
        e.stopPropagation();
        const button = e.target.closest('button');
        if (!button) return;
        if (button.classList.contains('tmr-sheet-head')) {
          const open = button.getAttribute('aria-expanded') !== 'true';
          popover.querySelectorAll('.tmr-sheet-head').forEach(head => {
            const on = open && head === button;
            head.setAttribute('aria-expanded', String(on));
            head.nextElementSibling.classList.toggle('open', on);
          });
          // once it has finished opening, make sure the whole section is in view
          if (open) button.nextElementSibling.addEventListener('transitionend', () => button.parentElement.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), { once: true });
        } else if (button.classList.contains('tmr-sheet-more')) {
          const open = button.getAttribute('aria-expanded') !== 'true';
          button.setAttribute('aria-expanded', String(open));
          button.textContent = open ? gettext('Show less') : gettext('Show more');
          narrow(button.parentElement, '');
        } else if (button.classList.contains('tmr-sheet-sort')) {
          draftSort = button.dataset.sortKey;
          popover.querySelectorAll('.tmr-sheet-sort').forEach(c => c.setAttribute('aria-pressed', String(c === button)));
        } else if (button.classList.contains('tmr-sheet-chip')) {
          const f = this.getFilterDef(button.dataset.filterKey);
          const value = button.dataset.value;
          const had = (draft[f.key] || []).includes(value);
          draft[f.key] = had ? draft[f.key].filter(v => v !== value)
            : (f.type === 'single_select' ? [value] : [...(draft[f.key] || []), value]);
          if (!draft[f.key].length) delete draft[f.key];
          button.parentElement.querySelectorAll('.tmr-sheet-chip').forEach(c => c.setAttribute('aria-pressed', String((draft[f.key] || []).includes(c.dataset.value))));
          button.closest('.tmr-sheet-group').querySelector('.tmr-sheet-chosen').textContent = chosen(filters.indexOf(f));
          count();
        } else if (button === apply || button.classList.contains('tmr-sheet-clear')) {
          // "Clear all" takes effect at once: no second tap on "Show results"
          if (button !== apply) Object.keys(draft).forEach(k => delete draft[k]);
          this.state.filters = draft;
          if (withSort) {
            if (this.config.sort_groups) {
              if (button !== apply) this.state.sort = defaultSort;      // (every tab back to its own order)
              else if (draftSort) this.chooseSort(draftSort);
            } else this.state.sort = button !== apply ? defaultSort : draftSort;
          }
          this.closePopover();
          this.renderChipRow();
          this.onStateChanged();
        }
      });
      count();
      // The section that opens by itself waits for its values, so it slides open once, at its full height
      let touched = false;
      popover.addEventListener('click', (e) => { if (e.target.closest('.tmr-sheet-head')) touched = true; }, true);
      const openFirst = () => {
        const i = firstOpen();
        if (touched || i === undefined || !options[i]) return;
        const head = popover.querySelector(`[data-group="${i}"] .tmr-sheet-head`);
        if (popover.querySelector('.tmr-sheet-head[aria-expanded="true"]')) return;
        head.setAttribute('aria-expanded', 'true');
        head.nextElementSibling.classList.add('open');
      };
      filters.forEach((f, i) => {
        if (options[i]) return;
        this.fetchFilterOptions(f).then((found) => {
          options[i] = found;
          if (!popover.isConnected) return;
          const group = popover.querySelector(`[data-group="${i}"]`);
          if (found.length) {
            group.querySelector('.tmr-sheet-panel > div').innerHTML = panelHtml(f, i);
            group.querySelector('.tmr-sheet-chosen').textContent = chosen(i);
          } else {
            const body = group.parentElement;
            group.remove();
            if (!body.querySelector('.tmr-sheet-group')) body.insertAdjacentHTML('beforeend', nothing);
          }
          openFirst();
        });
      });
    }, 'tmr-filter-sheet', withSort ? gettext('Filter and sort') : gettext('Filter'));
  }

  toggleAddFilterPopover(anchorEl) {
    this.trackFilterEvent('filter_menu_opened');
    if (this.config.phone_sheet && this.isMobileViewport()) {
      this.openFilterSheet(anchorEl);
      return;
    }
    const filters = this.config.filters || [];
    const html = `
      <div class="tmr-popover-header">
        <input type="text" class="tmr-popover-search" placeholder="${gettext('Search filters...')}">
      </div>
      <ul class="tmr-popover-list">
        ${filters.map(f => {
          const isAdded = Object.prototype.hasOwnProperty.call(this.state.filters, f.key);
          return `
            <li class="tmr-popover-item ${isAdded ? 'selected' : ''}" data-filter-key="${escapeHtml(f.key)}">
              <span>${isAdded ? '<i class="bi bi-check-lg tmr-check-icon"></i>' : ''} ${escapeHtml(f.label)}</span>
            </li>
          `;
        }).join('')}
      </ul>
    `;

    this.openPopover(anchorEl, html, (popover) => {
      const searchInput = popover.querySelector('.tmr-popover-search');
      const items = popover.querySelectorAll('.tmr-popover-item');

      if (searchInput) {
        let popoverDebounce = null;
        searchInput.addEventListener('input', (e) => {
          clearTimeout(popoverDebounce);
          popoverDebounce = setTimeout(() => {
            const q = e.target.value.toLowerCase().trim();
            items.forEach(item => {
              const text = item.textContent.toLowerCase();
              item.style.display = text.includes(q) ? 'flex' : 'none';
            });
          }, 200);
        });
      }

      items.forEach(item => {
        item.addEventListener('click', (e) => {
          e.stopPropagation();
          const key = item.dataset.filterKey;
          const filterDef = this.getFilterDef(key);

          this.trackFilterEvent('filter_added', {
            filter_key: key,
            filter_label: filterDef ? filterDef.label : key,
          });

          // Add filter chip as unset if not already present
          if (!this.state.filters[key]) {
            this.state.filters[key] = [];
            this.renderChipRow();
            this.saveStateToStorage();
          }

          this.closePopover();

          // Auto-open chip value popover for seamless value picking
          setTimeout(() => {
            const chipEl = this.chipRow.querySelector(`[data-filter-key="${key}"] .tmr-chip-value-btn`);
            if (chipEl && filterDef) {
              this.toggleChipValuePopover(chipEl, filterDef);
            }
          }, 50);
        });
      });
    }, '', gettext('Filter'));
  }

  // --- Popover 2: Chip Value Selection ---
  async toggleChipValuePopover(anchorEl, filterDef) {
    const currentSelected = this.state.filters[filterDef.key] || [];

    const loadingHtml = `
      <div class="tmr-popover-header">
        <input type="text" class="tmr-popover-search" placeholder="${interpolate(gettext('Search %s...'), [escapeHtml(filterDef.label.toLowerCase())])}">
      </div>
      <div class="p-3 text-center text-muted small"><i class="bi bi-arrow-repeat spin"></i> ${gettext('Loading options...')}</div>
    `;

    this.openPopover(anchorEl, loadingHtml, null, '', filterDef.label);

    // Fetch options
    const options = await this.fetchFilterOptions(filterDef);

    // Multi-select menus always get a search box; single-select only when the config asks for it
    const showSearchBox = filterDef.type === 'multi_select' || filterDef.searchable === true;
    const menuHtml = `
      ${showSearchBox ? `
      <div class="tmr-popover-header">
        <input type="text" class="tmr-popover-search" placeholder="${interpolate(gettext('Search %s...'), [escapeHtml(filterDef.label.toLowerCase())])}">
      </div>` : ''}
      <ul class="tmr-popover-list">
        ${this.renderFewOptionsHtml(options, currentSelected)}
      </ul>
      <div class="tmr-popover-footer">
        <button type="button" class="tmr-popover-footer-btn clear">${gettext('Clear')}</button>
        <button type="button" class="tmr-popover-footer-btn done">${gettext('Done')}</button>
      </div>
    `;

    this.openPopover(anchorEl, menuHtml, (popover) => {
      const searchInput = popover.querySelector('.tmr-popover-search');
      const listEl = popover.querySelector('.tmr-popover-list');
      const draw = (html) => {
        listEl.innerHTML = html;
        this.bindOptionItemClick(popover, filterDef);
      };
      const now = () => this.state.filters[filterDef.key] || [];
      listEl.addEventListener('click', (e) => {
        const more = e.target.closest('.tmr-popover-more');
        if (!more) return;
        e.stopPropagation();
        const { lead, rest } = this.splitOptions(options, now());
        draw(this.renderOptionsListHtml([...lead, ...rest], now()));
        const next = listEl.querySelectorAll('.tmr-popover-item')[lead.length];
        if (next) next.scrollIntoView({ block: 'nearest' });
      });
      const clearBtn = popover.querySelector('.tmr-popover-footer-btn.clear');
      const doneBtn = popover.querySelector('.tmr-popover-footer-btn.done');

      if (searchInput) {
        let valuesDebounce = null;
        searchInput.addEventListener('input', (e) => {
          const rawVal = e.target.value;
          clearTimeout(valuesDebounce);
          valuesDebounce = setTimeout(async () => {
            const q = rawVal.trim();
            if (q && filterDef.source === 'dynamic' && options.length > 50) {
              // Dynamic server-side search
              const filteredOpts = await this.fetchFilterOptions(filterDef, q);
              draw(this.renderOptionsListHtml(filteredOpts, now()));
            } else if (q) {
              draw(this.renderOptionsListHtml(options.filter(o => String(o.label).toLowerCase().includes(q.toLowerCase())), now()));
            } else {
              draw(this.renderFewOptionsHtml(options, now()));
            }
          }, 250);
        });
      }

      this.bindOptionItemClick(popover, filterDef);

      if (clearBtn) {
        clearBtn.addEventListener('click', () => {
          this.trackFilterEvent('filter_values_cleared', { filter_key: filterDef.key });
          this.state.filters[filterDef.key] = [];
          this.renderChipRow();
          this.onStateChanged();
          this.closePopover();
        });
      }

      if (doneBtn) {
        doneBtn.addEventListener('click', () => {
          this.closePopover();
        });
      }
    }, '', filterDef.label);
  }

  // A long list opens with what is chosen and what was used last, 7 in all; the rest waits under "Show more"
  splitOptions(options, selected) {
    if (options.length <= SHOWN_AT_FIRST) return { lead: options, rest: [] };
    const lead = options.filter(o => selected.includes(String(o.value)));
    const recent = (options.recent || []).map(v => options.find(o => String(o.value) === v));
    [...recent, ...options].forEach(o => {
      if (o && lead.length < SHOWN_AT_FIRST && !lead.includes(o) && o.is_active !== false) lead.push(o);
    });
    return { lead, rest: options.filter(o => !lead.includes(o)) };
  }

  renderOptionsListHtml(options, currentSelected) {
    let html = '';
    let seenInactive = false;
    let hasActiveBefore = false;

    options = [...options].sort((a, b) => (a.is_active === false) - (b.is_active === false));      // (inactive ones last)
    for (let i = 0; i < options.length; i++) {
      const opt = options[i];
      const valStr = String(opt.value);
      const isChecked = currentSelected.includes(valStr);
      const isInactive = opt.is_active === false;

      if (!isInactive) {
        hasActiveBefore = true;
      } else if (!seenInactive) {
        seenInactive = true;
        if (hasActiveBefore) {
          html += `<li class="tmr-popover-divider"></li>`;
          html += `<li class="tmr-popover-section-header">${gettext('Inactive')}</li>`;
        }
      }

      html += `
        <li class="tmr-popover-item ${isChecked ? 'selected' : ''} ${isInactive ? 'tmr-popover-item-inactive' : ''}" data-value="${escapeHtml(opt.value)}">
          <span>
            ${isChecked ? '<i class="bi bi-check-lg tmr-check-icon"></i>' : ''}
            ${isInactive && !isChecked ? '<i class="bi bi-slash-circle text-muted" style="font-size: 0.85em;"></i>' : ''}
            <span class="tmr-option-text">${escapeHtml(opt.label)}</span>
          </span>
        </li>
      `;
    }
    return html;
  }

  renderFewOptionsHtml(options, selected) {
    const { lead, rest } = this.splitOptions(options, selected);
    return this.renderOptionsListHtml(lead, selected)
      + (rest.length ? `<li><button type="button" class="btn btn-link btn-sm text-decoration-none tmr-popover-more">${gettext('Show more')}</button></li>` : '');
  }

  bindOptionItemClick(popover, filterDef) {
    const items = popover.querySelectorAll('.tmr-popover-item');
    items.forEach(item => {
      item.addEventListener('click', (e) => {
        e.stopPropagation();
        const val = item.dataset.value;
        let selected = this.state.filters[filterDef.key] || [];

        if (filterDef.type === 'single_select') {
          selected = [val];
        } else {
          if (selected.includes(val)) {
            selected = selected.filter(v => v !== val);
          } else {
            selected = [...selected, val];
          }
        }

        this.trackFilterEvent('filter_value_selected', {
          filter_key: filterDef.key,
          filter_label: filterDef.label,
          selected_count: selected.length,
          value: val,
        });

        this.state.filters[filterDef.key] = selected;
        this.renderChipRow();

        // Update option item UI
        const isChecked = selected.includes(val);
        if (filterDef.type === 'single_select') {
          items.forEach(i => i.classList.remove('selected'));
        }
        item.classList.toggle('selected', isChecked);
        const isInactive = item.classList.contains('tmr-popover-item-inactive');
        const textSpan = item.querySelector('.tmr-option-text');
        const labelText = textSpan ? textSpan.textContent.trim() : item.textContent.replace('✓', '').trim();
        item.innerHTML = `
          <span>
            ${isChecked ? '<i class="bi bi-check-lg tmr-check-icon"></i>' : ''}
            ${isInactive && !isChecked ? '<i class="bi bi-slash-circle text-muted" style="font-size: 0.85em;"></i>' : ''}
            <span class="tmr-option-text">${escapeHtml(labelText)}</span>
          </span>
        `;

        // Live apply changes
        this.onStateChanged();
      });
    });
  }

  // The values of a filter that are here already: written with the page, or asked for before. Else null.
  knownFilterOptions(filterDef) {
    if (filterDef.source === 'static' && filterDef.options) {
      return filterDef.options.map(opt => (typeof opt === 'object' ? opt : { value: opt, label: opt }));
    }
    return this.dynamicOptionsCache[`${filterDef.key}:`] || null;
  }

  async askForOptions(filterDef, query) {
    try {
      const resp = await fetch(`/api/filters/options/?page=${this.pageKey}&filter=${filterDef.key}&q=${encodeURIComponent(query)}`);
      if (!resp.ok) return null;
      const data = await resp.json();
      const opts = data.options || [];
      opts.recent = data.recent || [];
      return opts;
    } catch (err) {
      console.error('Error fetching filter options:', err);
      return null;
    }
  }

  // Every value of a filter: the answer of the last minute, the one on its way, or a new one
  sharedFilterOptions(filterDef) {
    const key = `${this.pageKey}:${filterDef.key}`;
    const kept = sharedOptions.get(key);
    if (kept && Date.now() - kept.at < OPTIONS_LAST) return kept.answer;
    const answer = this.askForOptions(filterDef, '');
    const entry = { at: Date.now(), answer };
    sharedOptions.set(key, entry);
    answer.then(opts => { if (!opts && sharedOptions.get(key) === entry) sharedOptions.delete(key); });      // (a failure is not kept)
    return answer;
  }

  // Somebody is reaching for a filter: its values are asked for now, so they are there when it opens
  askAheadFor(button, filterDefs) {
    const ask = () => filterDefs.filter(f => f && f.source === 'dynamic').forEach(f => this.fetchFilterOptions(f));
    button.addEventListener('pointerenter', ask, { once: true });
    button.addEventListener('touchstart', ask, { once: true, passive: true });
    button.addEventListener('focus', ask, { once: true });
  }

  async fetchFilterOptions(filterDef, query = '') {
    const written = filterDef.source === 'static' && filterDef.options;
    let opts = written ? this.knownFilterOptions(filterDef) : [];
    if (!written) {
      const cacheKey = `${filterDef.key}:${query}`;
      if (this.dynamicOptionsCache[cacheKey]) {
        opts = this.dynamicOptionsCache[cacheKey];
      } else {
        const found = await (query ? this.askForOptions(filterDef, query) : this.sharedFilterOptions(filterDef));
        if (found) opts = this.dynamicOptionsCache[cacheKey] = found;
      }
    }
    this.cacheOptionLabels(filterDef.key, opts);
    return opts;
  }

  formatDateRange(startDateStr, endDateStr) {
    if (!startDateStr && !endDateStr) return gettext('Custom range');
    if (startDateStr && !endDateStr) return `From ${startDateStr}`;
    if (!startDateStr && endDateStr) return `Until ${endDateStr}`;

    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    try {
      const [sY, sM, sD] = startDateStr.split('-').map(Number);
      const [eY, eM, eD] = endDateStr.split('-').map(Number);
      if (sY && sM && sD && eY && eM && eD) {
        if (sY === eY) {
          if (sM === eM) {
            if (sD === eD) return `${sD} ${months[sM - 1]} ${sY}`;   // a single day
            return `${sD}–${eD} ${months[sM - 1]} ${sY}`;
          }
          return `${sD} ${months[sM - 1]} – ${eD} ${months[eM - 1]} ${sY}`;
        }
        return `${sD} ${months[sM - 1]} ${sY} – ${eD} ${months[eM - 1]} ${eY}`;
      }
    } catch (e) {}
    return `${startDateStr} – ${endDateStr}`;
  }

  getDayOrdinal(d) {
    const n = parseInt(d, 10);
    if (isNaN(n)) return '';
    const s = ['th', 'st', 'nd', 'rd'];
    const v = n % 100;
    return s[(v - 20) % 10] || s[v] || s[0];
  }

  // The words on the time button for a period that is not a salary cycle: every place that writes the label uses these, so a
  // period reads the same however it was reached and is translated the same way
  plainPeriodLabel(key) {
    const labels = {
      today: gettext('Today'),
      this_month: gettext('This month'),
      last_month: gettext('Last month'),
      last_3_months: gettext('Last 3 months'),
      last_6_months: gettext('Last 6 months'),
      this_year: gettext('This year'),
      all: gettext('All time'),
      calendar_last_month: gettext('Last Calendar Month'),
    };
    return labels[key] || '';
  }

  // --- Popover 3: Time Period Menu ---
  toggleTimePopover(anchorEl) {
    const salaryDate = this.state.salary_date || 1;
    const ordinal = this.getDayOrdinal(salaryDate);
    const currentKey = this.state.time_period || 'this_month';
    const isCustom = currentKey === 'custom';

    // Calculate dates & fallbacks for ranges
    const now = new Date();
    const formatShort = (d) => {
      const day = String(d.getDate()).padStart(2, '0');
      const month = d.toLocaleString('en-US', { month: 'short' });
      return `${day} ${month}`;
    };
    const calStart = new Date(now.getFullYear(), now.getMonth(), 1);
    const calEnd = new Date(now.getFullYear(), now.getMonth() + 1, 0);
    const defaultCalMonthRange = `${formatShort(calStart)} – ${formatShort(calEnd)}`;
    const lastMonthStart = new Date(now.getFullYear(), now.getMonth() - 1, 1);
    const lastMonthEnd = new Date(now.getFullYear(), now.getMonth(), 0);
    const defaultLastMonthRange = `${formatShort(lastMonthStart)} – ${formatShort(lastMonthEnd)}`;
    const last3Start = new Date(now.getTime() - 90 * 24 * 60 * 60 * 1000);
    const defaultLast3Range = `${formatShort(last3Start)} – ${formatShort(now)}`;
    const defaultThisYearRange = '01 Jan – 31 Dec';
    const todayRange = this.state.today_range || formatShort(now);          // (the server's day, like the other ranges)

    const calMonthRange = this.state.calendar_month_range || defaultCalMonthRange;
    const lastMonthRange = this.state.last_month_range || defaultLastMonthRange;
    const last3MonthsRange = this.state.last_3_months_range || defaultLast3Range;
    const thisYearRange = this.state.this_year_range || defaultThisYearRange;

    let listHtml = '';
    let headerHtml = '';

    if (this.state.cycle_active) {
      headerHtml = `
        <div class="tmr-popover-header-row">
          <div class="tmr-section-label">
            <i class="bi bi-arrow-repeat" aria-hidden="true"></i>
            <span>${gettext('SALARY CYCLE')}</span>
          </div>
          <a href="/settings/profile/" class="tmr-payday-badge" title="${gettext('Edit salary date in settings')}">
            <span>Payday ${salaryDate}${ordinal}</span>
            <i class="bi bi-pencil" aria-hidden="true"></i>
          </a>
        </div>
      `;

      const isCurrentSelected = currentKey === 'this_month';
      const isPrevSelected = currentKey === 'last_month';

      listHtml = `
        <!-- Current cycle option -->
        <li class="tmr-popover-item ${isCurrentSelected ? 'selected' : ''}" data-time-key="this_month">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${isCurrentSelected 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('Current cycle')}</span>
            </div>
            <span class="tmr-item-range">${escapeHtml(this.state.cycle_range)}</span>
          </div>
        </li>

        <!-- Previous cycle option -->
        <li class="tmr-popover-item ${isPrevSelected ? 'selected' : ''}" data-time-key="last_month">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${isPrevSelected 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('Previous cycle')}</span>
            </div>
            <span class="tmr-item-range">${escapeHtml(this.state.prev_cycle_range)}</span>
          </div>
        </li>

        <li class="tmr-popover-divider"></li>

        <!-- Calendar Section Header -->
        <div class="tmr-popover-header-row pt-2 pb-1">
          <div class="tmr-section-label">
            <i class="bi bi-calendar" aria-hidden="true"></i>
            <span>${gettext('CALENDAR')}</span>
          </div>
        </div>

        <!-- Calendar options -->
        <li class="tmr-popover-item ${currentKey === 'today' ? 'selected' : ''}" data-time-key="today">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'today' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('Today')}</span>
            </div>
            <span class="tmr-item-range">${todayRange}</span>
          </div>
        </li>

        <li class="tmr-popover-item ${currentKey === 'calendar_month' ? 'selected' : ''}" data-time-key="calendar_month">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'calendar_month' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('This month')}</span>
            </div>
            <span class="tmr-item-range">${calMonthRange}</span>
          </div>
        </li>

        <li class="tmr-popover-item ${currentKey === 'last_3_months' ? 'selected' : ''}" data-time-key="last_3_months">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'last_3_months' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('Last 3 months')}</span>
            </div>
            <span class="tmr-item-range">${last3MonthsRange}</span>
          </div>
        </li>

        <li class="tmr-popover-item ${currentKey === 'this_year' ? 'selected' : ''}" data-time-key="this_year">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'this_year' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('This year')}</span>
            </div>
            <span class="tmr-item-range">${escapeHtml(thisYearRange)}</span>
          </div>
        </li>

        <li class="tmr-popover-item ${currentKey === 'all' ? 'selected' : ''}" data-time-key="all">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'all' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('All time')}</span>
            </div>
            <span class="tmr-item-range">${gettext('Every transaction')}</span>
          </div>
        </li>

        <li class="tmr-popover-divider"></li>

        <!-- Custom range row -->
        <li class="tmr-popover-item tmr-custom-range-row ${isCustom ? 'selected' : ''}" data-time-key="custom">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              <span class="tmr-custom-icon"><i class="bi bi-calendar3" aria-hidden="true"></i></span>
              <span class="tmr-item-label">${gettext('Custom range')}</span>
            </div>
            <span class="tmr-custom-chevron"><i class="bi bi-chevron-right" aria-hidden="true"></i></span>
          </div>
        </li>
      `;
    } else {
      headerHtml = `
        <div class="tmr-popover-header-row">
          <div class="tmr-section-label">
            <i class="bi bi-calendar" aria-hidden="true"></i>
            <span>${gettext('TIME PERIOD')}</span>
          </div>
          <a href="/settings/profile/" class="tmr-payday-badge" title="${gettext('Set salary payday in settings')}">
            <span>${gettext('Set Payday')}</span>
            <i class="bi bi-pencil" aria-hidden="true"></i>
          </a>
        </div>
      `;

      listHtml = `
        <li class="tmr-popover-item ${currentKey === 'today' ? 'selected' : ''}" data-time-key="today">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'today' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('Today')}</span>
            </div>
            <span class="tmr-item-range">${todayRange}</span>
          </div>
        </li>

        <li class="tmr-popover-item ${currentKey === 'this_month' ? 'selected' : ''}" data-time-key="this_month">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'this_month' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('This month')}</span>
            </div>
            <span class="tmr-item-range">${calMonthRange}</span>
          </div>
        </li>

        <li class="tmr-popover-item ${currentKey === 'last_month' ? 'selected' : ''}" data-time-key="last_month">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'last_month' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('Last month')}</span>
            </div>
            <span class="tmr-item-range">${lastMonthRange}</span>
          </div>
        </li>

        <li class="tmr-popover-item ${currentKey === 'last_3_months' ? 'selected' : ''}" data-time-key="last_3_months">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'last_3_months' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('Last 3 months')}</span>
            </div>
            <span class="tmr-item-range">${last3MonthsRange}</span>
          </div>
        </li>

        <li class="tmr-popover-item ${currentKey === 'this_year' ? 'selected' : ''}" data-time-key="this_year">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'this_year' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('This year')}</span>
            </div>
            <span class="tmr-item-range">${escapeHtml(thisYearRange)}</span>
          </div>
        </li>

        <li class="tmr-popover-item ${currentKey === 'all' ? 'selected' : ''}" data-time-key="all">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              ${currentKey === 'all' 
                ? '<span class="tmr-check-icon"><i class="bi bi-check-lg" aria-hidden="true"></i></span>' 
                : '<span class="tmr-check-spacer"></span>'
              }
              <span class="tmr-item-label">${gettext('All time')}</span>
            </div>
            <span class="tmr-item-range">${gettext('Every transaction')}</span>
          </div>
        </li>

        <li class="tmr-popover-divider"></li>

        <li class="tmr-popover-item tmr-custom-range-row ${isCustom ? 'selected' : ''}" data-time-key="custom">
          <div class="tmr-item-main">
            <div class="tmr-item-left">
              <span class="tmr-custom-icon"><i class="bi bi-calendar3" aria-hidden="true"></i></span>
              <span class="tmr-item-label">${gettext('Custom range')}</span>
            </div>
            <span class="tmr-custom-chevron"><i class="bi bi-chevron-right" aria-hidden="true"></i></span>
          </div>
        </li>
      `;
    }

    const html = `
      ${headerHtml}
      <ul class="tmr-popover-list">
        ${listHtml}
      </ul>
      <div class="tmr-custom-date-container" id="tmr-custom-date-drawer" style="display: ${isCustom ? 'block' : 'none'};">
        <div class="tmr-custom-date-row">
          <div class="tmr-custom-date-field">
            <label class="tmr-custom-date-label">${gettext('From')}</label>
            <input type="date" class="tmr-custom-date-input tmr-custom-start" data-placeholder="${gettext('Select date')}" value="${escapeHtml(this.state.start_date)}">
          </div>
          <div class="tmr-custom-date-field">
            <label class="tmr-custom-date-label">${gettext('To')}</label>
            <input type="date" class="tmr-custom-date-input tmr-custom-end" data-placeholder="${gettext('Select date')}" value="${escapeHtml(this.state.end_date)}">
          </div>
        </div>
        <div class="tmr-custom-date-actions">
          <button type="button" class="tmr-popover-footer-btn clear tmr-custom-cancel">${gettext('Cancel')}</button>
          <button type="button" class="tmr-popover-footer-btn done tmr-custom-apply">${gettext('Apply')}</button>
        </div>
      </div>
    `;

    this.openPopover(anchorEl, html, (popover) => {
      // pages like Budget only make sense for some periods (config.time_periods)
      if (Array.isArray(this.config.time_periods)) {
        popover.querySelectorAll('.tmr-popover-item[data-time-key]').forEach((li) => {
          if (!this.config.time_periods.includes(li.dataset.timeKey)) li.remove();
        });
      }
      const customDrawer = popover.querySelector('#tmr-custom-date-drawer');
      const startInput = popover.querySelector('.tmr-custom-start');
      const endInput = popover.querySelector('.tmr-custom-end');
      const customItem = popover.querySelector('[data-time-key="custom"]');

      // a date field that is empty shows a hint (iOS leaves it blank), and "To" cannot be before "From"
      const syncDates = () => {
        [startInput, endInput].forEach((input) => { if (input) input.classList.toggle('is-empty', !input.value); });
        if (endInput && startInput) endInput.min = startInput.value || '';
      };
      [startInput, endInput].forEach((input) => { if (input) input.addEventListener('input', syncDates); });
      syncDates();

      // On a phone "Custom range" is a second step of the drawer: only the two dates, with a way back
      const isDrawer = popover.classList.contains('tmr-drawer');
      let customStep = () => {};
      if (isDrawer && customDrawer) {
        const title = popover.querySelector('.tmr-drawer-title');
        title.insertAdjacentHTML('beforebegin', `<button type="button" class="btn-close-drawer tmr-drawer-back d-none" aria-label="${gettext('Back')}"><i class="bi bi-arrow-left" aria-hidden="true"></i></button>`);
        const back = popover.querySelector('.tmr-drawer-back');
        customStep = (on) => {
          popover.classList.toggle('tmr-step-custom', on);
          back.classList.toggle('d-none', !on);
          title.textContent = on ? gettext('Custom range') : gettext('Time period');
          customDrawer.style.display = on ? 'block' : 'none';
        };
        back.addEventListener('click', (e) => { e.stopPropagation(); customStep(false); });
        popover.querySelector('.tmr-custom-cancel').className = 'btn btn-action-cancel tmr-custom-cancel';
        popover.querySelector('.tmr-custom-apply').className = 'btn btn-action-primary tmr-custom-apply';
        customDrawer.style.display = 'none';
      }

      if (isCustom && customDrawer && !isDrawer) {
        setTimeout(() => {
          customDrawer.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        }, 60);
      }

      popover.querySelectorAll('.tmr-popover-item').forEach(item => {
        item.addEventListener('click', (e) => {
          e.stopPropagation();
          const key = item.dataset.timeKey;

          if (key === 'custom' && isDrawer) {
            customStep(true);
            return;
          }

          if (key === 'custom') {
            const isHidden = customDrawer.style.display === 'none';
            if (isHidden) {
              customDrawer.style.display = 'block';
              customItem.classList.add('selected');
              customItem.classList.add('drawer-open');
              if (!this.isMobileViewport()) {
                this.positionPopover(anchorEl, popover);
              }
              setTimeout(() => {
                customDrawer.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
                // on a phone, focusing a date field opens the picker with today pre-filled: let them tap it
                if (!this.isMobileViewport()) startInput.focus();
              }, 60);
            } else {
              if (this.state.time_period !== 'custom') {
                customDrawer.style.display = 'none';
                customItem.classList.remove('selected');
                customItem.classList.remove('drawer-open');
              } else {
                startInput.focus();
              }
            }
            return;
          }

          // Selecting a standard preset
          this.trackFilterEvent('filter_time_period_selected', { time_period: key });
          this.state.time_period = key;
          this.state.start_date = '';
          this.state.end_date = '';

          const labelSpan = this.container.querySelector('.tmr-time-label');
          const timeIcon = this.container.querySelector('.tmr-time-btn .tmr-btn-icon');
          if (labelSpan) {
            let isCycle = false;
            if (this.state.cycle_active) {
              if (key === 'this_month') {
                labelSpan.innerHTML = this.state.cycle_range 
                  ? `<span class="tmr-cycle-prefix d-none d-md-inline">${gettext('Salary Cycle')} •&nbsp;</span>${escapeHtml(this.state.cycle_range)}` 
                  : gettext('Salary Cycle');
                isCycle = true;
              } else if (key === 'last_month') {
                labelSpan.innerHTML = this.state.prev_cycle_range 
                  ? `<span class="tmr-cycle-prefix d-none d-md-inline">${gettext('Previous Cycle')} •&nbsp;</span>${escapeHtml(this.state.prev_cycle_range)}` 
                  : gettext('Previous Cycle');
                isCycle = true;
              } else if (key === 'calendar_month') {
                labelSpan.innerHTML = this.state.calendar_month_range 
                  ? `<span class="tmr-cycle-prefix d-none d-md-inline">${gettext('Calendar Month')} •&nbsp;</span>${escapeHtml(this.state.calendar_month_range)}` 
                  : gettext('Calendar Month');
              } else {
                labelSpan.textContent = this.plainPeriodLabel(key);
              }
            } else {
              labelSpan.textContent = this.plainPeriodLabel(key);
            }

            if (timeIcon) {
              if (isCycle) {
                timeIcon.className = 'bi bi-arrow-repeat text-teal tmr-btn-icon';
              } else {
                timeIcon.className = 'bi bi-calendar3 tmr-btn-icon';
              }
            }
          }

          this.closePopover();
          this.onStateChanged();
        });
      });

      // On a phone "Set Payday" is the last row of the list, not a badge floating over it (added after the rows above are bound)
      const payday = popover.querySelector('.tmr-payday-badge');
      if (isDrawer && payday) {
        popover.querySelector('.tmr-popover-list').insertAdjacentHTML('beforeend', `
          <li class="tmr-popover-item tmr-custom-range-row tmr-drawer-payday">
            <a class="tmr-item-main" href="${payday.getAttribute('href')}">
              <div class="tmr-item-left">
                <span class="tmr-custom-icon"><i class="bi bi-wallet2" aria-hidden="true"></i></span>
                <span class="tmr-item-label">${payday.textContent.trim()}</span>
              </div>
              <span class="tmr-custom-chevron"><i class="bi bi-chevron-right" aria-hidden="true"></i></span>
            </a>
          </li>`);
        popover.querySelector('.tmr-popover-header-row').remove();
      }

      // Custom drawer buttons
      const cancelBtn = popover.querySelector('.tmr-custom-cancel');
      if (cancelBtn) {
        cancelBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (isDrawer) {
            customStep(false);
          } else if (this.state.time_period !== 'custom') {
            customDrawer.style.display = 'none';
            customItem.classList.remove('selected');
            customItem.classList.remove('drawer-open');
          } else {
            this.closePopover();
          }
        });
      }

      const applyBtn = popover.querySelector('.tmr-custom-apply');
      if (applyBtn) {
        applyBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          let sVal = startInput.value ? startInput.value.trim() : '';
          let eVal = endInput.value ? endInput.value.trim() : '';

          if (!sVal && !eVal) {
            startInput.focus();
            return;
          }

          if (sVal && eVal && sVal > eVal) {
            const tmp = sVal;
            sVal = eVal;
            eVal = tmp;
            startInput.value = sVal;
            endInput.value = eVal;
          }

          this.state.time_period = 'custom';
          this.state.start_date = sVal;
          this.state.end_date = eVal;

          this.trackFilterEvent('filter_time_period_selected', {
            time_period: 'custom',
            start_date: sVal,
            end_date: eVal,
          });

          const labelSpan = this.container.querySelector('.tmr-time-label');
          if (labelSpan) {
            labelSpan.textContent = this.formatDateRange(sVal, eVal);
          }
          const timeIcon = this.container.querySelector('.tmr-time-btn .tmr-btn-icon');
          if (timeIcon) {
            timeIcon.className = 'bi bi-calendar3 tmr-btn-icon';
          }

          this.closePopover();
          this.onStateChanged();
        });
      }

      const onEnter = (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          if (applyBtn) applyBtn.click();
        }
      };
      if (startInput) startInput.addEventListener('keydown', onEnter);
      if (endInput) endInput.addEventListener('keydown', onEnter);
    }, 'tmr-time-popover', gettext('Time period'));
  }

  // --- Popover 4: Sort Menu ---
  // A page with sort groups (Investments) offers the choices of the tab that is open, and keeps one choice per tab in
  // the single sort value ("market.gain_desc,sold.name_asc"); the first choice of a tab is its default.
  sortGroupName() {
    const groups = this.config.sort_groups || {};
    const active = document.querySelector('#investmentTabs .active');
    const name = active && active.id ? active.id.replace('iv-tab-', '') : '';
    return groups[name] ? name : Object.keys(groups)[0];
  }

  sortGroupChoices() {
    const groups = this.config.sort_groups || {};
    return groups[this.sortGroupName()] || [];
  }

  sortGroupMap() {
    const map = {};
    String(this.state.sort || '').split(',').forEach(token => {
      const parts = token.trim().split('.');
      if (parts.length === 2 && parts[0] && parts[1]) map[parts[0]] = parts[1];
    });
    return map;
  }

  currentSortKey() {
    if (!this.config.sort_groups) return this.state.sort || 'date_desc';
    const choices = this.sortGroupChoices();
    const chosen = this.sortGroupMap()[this.sortGroupName()];
    return choices.some(c => c.key === chosen) ? chosen : (choices[0] ? choices[0].key : '');
  }

  chooseSort(key) {
    if (!this.config.sort_groups) { this.state.sort = key; return; }
    const map = this.sortGroupMap();
    const choices = this.sortGroupChoices();
    if (choices[0] && key === choices[0].key) delete map[this.sortGroupName()]; else map[this.sortGroupName()] = key;
    const text = Object.keys(map).map(tab => tab + '.' + map[tab]).join(',');
    this.state.sort = text || this.config.default_sort || 'date_desc';      // (nothing chosen = the default, left out of the address)
  }

  refreshSortLabel() {
    const labelSpan = this.container.querySelector('.tmr-sort-label');
    if (!labelSpan || !this.config.sort_groups) return;
    const key = this.currentSortKey();
    const match = this.sortGroupChoices().find(o => o.key === key);
    if (match) labelSpan.textContent = match.label;
  }

  toggleSortPopover(anchorEl) {
    const sortOptions = this.config.sort_groups ? this.sortGroupChoices() : (this.config.sort_options || [
      { key: 'date_desc', label: 'Date, newest' },
      { key: 'date_asc', label: 'Date, oldest' },
      { key: 'amount_desc', label: gettext('Amount, highest') },
      { key: 'amount_asc', label: gettext('Amount, lowest') },
    ]);

    const currentKey = this.currentSortKey();
    const html = `
      <ul class="tmr-popover-list">
        ${sortOptions.map(opt => `
          <li class="tmr-popover-item ${opt.key === currentKey ? 'selected' : ''}" data-sort-key="${escapeHtml(opt.key)}">
            <span>${escapeHtml(opt.label)}</span>
          </li>
        `).join('')}
      </ul>
    `;

    this.openPopover(anchorEl, html, (popover) => {
      popover.querySelectorAll('.tmr-popover-item').forEach(item => {
        item.addEventListener('click', (e) => {
          e.stopPropagation();
          const key = item.dataset.sortKey;
          this.trackFilterEvent('filter_sort_selected', { sort: key });
          this.chooseSort(key);

          const labelSpan = this.container.querySelector('.tmr-sort-label');
          if (labelSpan) {
            const match = sortOptions.find(o => o.key === key);
            labelSpan.textContent = match ? match.label : 'Date, newest';
          }

          this.closePopover();
          this.onStateChanged();
        });
      });
    }, '', gettext('Sort by'));
  }

  onStateChanged() {
    this.saveStateToStorage();
    this.applyStateToURLAndFetch(true);
  }

  buildQueryString() {
    const params = new URLSearchParams();

    // one kind of account's own page (?kind=) stays that page while it is searched, sorted or filtered
    const kind = this.pageKey === 'accounts' && new URLSearchParams(window.location.search).get('kind');
    if (kind) params.set('kind', kind);

    if (this.state.search) {
      params.set('search', this.state.search);
    }
    const whole = this.state.whole_month;
    if (whole && this.state.time_period === 'custom' && whole.start === this.state.start_date && whole.end === this.state.end_date) {
      params.set('year', whole.year);          // (still that month: its arrows stay when a filter is added)
      params.set('month', whole.month);
    } else {
      if (this.config.supports_time_period !== false && this.state.time_period && this.state.time_period !== (this.config.default_time_range || 'this_month')) {
        params.set('time_period', this.state.time_period);
      }
      if (this.state.start_date) params.set('start_date', this.state.start_date);
      if (this.state.end_date) params.set('end_date', this.state.end_date);
    }
    if (this.state.sort && this.state.sort !== (this.config.default_sort || 'date_desc')) {
      params.set('sort', this.state.sort);
    }

    if (this.state.filters) {
      for (const [key, vals] of Object.entries(this.state.filters)) {
        if (Array.isArray(vals)) {
          vals.forEach(v => {
            if (v && String(v).trim()) {
              params.append(key, v);
            }
          });
        }
      }
    }
    return params.toString();
  }

  applyStateToURLAndFetch(triggerFetch = true) {
    const queryString = this.buildQueryString();
    const newRelativePathQuery = window.location.pathname + (queryString ? '?' + queryString : '');
    window.history.replaceState(null, '', newRelativePathQuery);

    if (triggerFetch) {
      const activeFilterKeys = Object.keys(this.state.filters || {}).filter(k => (this.state.filters[k] || []).length > 0);
      const hasSearch = !!(this.state.search && this.state.search.trim());
      const hasTime = this.config.supports_time_period !== false &&
        this.state.time_period &&
        this.state.time_period !== (this.config.default_time_range || 'this_month');
      const hasSort = !!(this.state.sort && this.state.sort !== (this.config.default_sort || 'date_desc'));

      this.trackFilterEvent('filter_applied', {
        has_search: hasSearch,
        time_period: this.state.time_period || 'this_month',
        is_custom_time: hasTime,
        active_filters: activeFilterKeys,
        active_filters_count: activeFilterKeys.length,
        sort: this.state.sort || 'date_desc',
        is_custom_sort: hasSort,
        total_active_criteria: activeFilterKeys.length + (hasSearch ? 1 : 0) + (hasTime ? 1 : 0) + (hasSort ? 1 : 0),
      });

      // HTMX / AJAX refresh shell
      const shell = document.getElementById(`${this.pageKey}-list-shell`) || 
                    document.getElementById(`${this.pageKey}-shell`) || 
                    document.getElementById(`${this.pageKey.replace(/s$/, '')}-list-shell`) ||
                    document.getElementById(`${this.pageKey.replace(/s$/, '')}-detail-shell`) ||
                    document.getElementById('category-list-shell') ||
                    document.getElementById('account-list-shell') || 
                    document.getElementById('account-detail-shell') || 
                    document.getElementById('capital-event-list-shell') || 
                    document.getElementById('recurring-list-shell') || 
                    document.getElementById('expense-list-shell') || 
                    document.getElementById('income-list-shell') ||
                    document.getElementById('goal-detail-shell');
      if (shell && window.htmx) {
        window.htmx.ajax('GET', newRelativePathQuery, {
          target: shell,
          swap: 'outerHTML show:none',
          // a goal's page always answers with the whole page: only its list is taken from it
          ...(shell.id === 'goal-detail-shell' ? { select: '#goal-detail-shell' } : {}),
          indicator: '#global-progress-bar'
        }).catch(() => {});       // (typing on gives up the list that was asked for a moment ago: not an error)
      } else {
        // Fallback page navigation if HTMX unavailable
        window.location.href = newRelativePathQuery;
      }
    }
  }
}

// Auto-initialize filter systems on page load, and re-initialize whenever htmx swaps
// actually replace a toolbar's own DOM (e.g. after applying a filter), so chips reflect
// the applied state immediately instead of only after a full page reload.
window.__tmrFilterInstances = window.__tmrFilterInstances || {};
window.__tmrFilterContainers = window.__tmrFilterContainers || {};

function initTMRFilterToolbar(container) {
  const pageKey = container.dataset.pageKey;
  if (!pageKey) return;

  // htmx can fire afterSettle more than once for a single swap; skip re-init if this
  // exact DOM node is already the active one, otherwise buttons end up with duplicate
  // listeners (stray popovers that never close on outside click).
  if (window.__tmrFilterContainers[pageKey] === container) return;

  const existing = window.__tmrFilterInstances[pageKey];
  const box = window.__tmrPreserveSearchFocus ? container.querySelector('.tmr-search-input') : null;
  const typed = box ? box.value : null;
  if (existing && typeof existing.destroy === 'function') {
    existing.destroy();
  }

  window.__tmrFilterContainers[pageKey] = container;
  window.__tmrFilterInstances[pageKey] = new TMRFilterSystem(pageKey);

  if (box && typed.trim() !== box.defaultValue.trim()) {      // more was typed than this list was searched for
    if (box.value !== typed) {
      box.value = typed;
      box.setSelectionRange(typed.length, typed.length);
    }
    box.dispatchEvent(new Event('input', { bubbles: true }));
  }
}

document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.tmr-toolbar-container[data-page-key]').forEach(initTMRFilterToolbar);
});

// Only reinit toolbars whose DOM was actually part of THIS swap. Re-running for every
// unrelated htmx swap on the page would rebind listeners onto buttons that were never
// replaced, stacking duplicate handlers and leaving orphaned, un-closeable popovers.
//
// NOTE: for "outerHTML" swaps, evt.detail.target still refers to the OLD (now-detached)
// element that was replaced, not the freshly-inserted one - using it here would silently
// no-op forever. evt.target (the native event dispatch target) is the actually-connected,
// newly-settled element, so that's what we use to find the toolbar to (re)initialize.
// Somebody typing in the search box while the list is replaced: the new box gets their text and cursor at once, not when
// it is set up a moment later, or a letter typed in between would be lost.
document.body.addEventListener('htmx:beforeSwap', function () {
  const active = document.activeElement;
  if (active && active.classList.contains('tmr-search-input') && active.dataset.userActive === '1') {
    window.__tmrPreserveSearchFocus = true;
  }
});

document.body.addEventListener('htmx:afterSwap', function (evt) {
  if (!window.__tmrPreserveSearchFocus || !evt.target || !evt.target.querySelectorAll) return;
  evt.target.querySelectorAll('.tmr-toolbar-container[data-page-key]').forEach(function (container) {
    const old = window.__tmrFilterContainers[container.dataset.pageKey];
    const oldBox = old && old !== container && old.querySelector('.tmr-search-input');
    const box = container.querySelector('.tmr-search-input');
    if (!oldBox || !box) return;
    const from = oldBox.selectionStart, to = oldBox.selectionEnd;      // (what was selected stays selected)
    box.value = oldBox.value;
    box.dataset.userActive = '1';
    box.focus();
    box.setSelectionRange(from, to);
  });
});

document.body.addEventListener('htmx:afterSettle', function (evt) {
  const swappedEl = evt.target;
  if (!swappedEl) return;

  if (swappedEl.matches && swappedEl.matches('.tmr-toolbar-container[data-page-key]')) {
    initTMRFilterToolbar(swappedEl);
  } else if (swappedEl.querySelectorAll) {
    swappedEl.querySelectorAll('.tmr-toolbar-container[data-page-key]').forEach(initTMRFilterToolbar);
  }
});

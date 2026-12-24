/* "Select all" on a paged list: first the rows on this page, then (one click more) every record matching the filters.
   The server re-runs the list's filters for that second case; the page only sends the flag and the count it showed. */
(function () {
    if (window.__tmrBulkSelect) return;
    window.__tmrBulkSelect = true;

    var allMatching = false;
    var ROWS = '.expense-checkbox, .category-checkbox';
    var q = function (s) { return document.querySelector(s); };
    var fill = function (text, vals) { return text.replace('{n}', vals.n).replace('{total}', vals.total); };

    // One record can have a desktop row and a phone card: count each record once.
    function state() {
        var seen = {};
        document.querySelectorAll(ROWS).forEach(function (b) { seen[b.value] = (seen[b.value] || b.checked); });
        var values = Object.keys(seen);
        return { page: values.length, checked: values.filter(function (v) { return seen[v]; }).length };
    }

    function setFields(meta, on) {
        ['bulkDeleteForm', 'bulkEditForm'].forEach(function (id) {
            var form = document.getElementById(id);
            if (!form) return;
            form.querySelectorAll('[data-bulk-all]').forEach(function (el) { el.remove(); });
            if (form.dataset.baseAction === undefined) form.dataset.baseAction = form.getAttribute('action') || '';
            var base = form.dataset.baseAction;
            if (id === 'bulkEditForm') {   // this form sits outside the list, so it must be given the current filters
                form.setAttribute('action', on && meta.dataset.query ? base.split('?')[0] + '?' + meta.dataset.query : base);
            }
            if (!on) return;
            [['select_all_matching', '1'], ['expected_count', meta.dataset.total]].forEach(function (pair) {
                var input = document.createElement('input');
                input.type = 'hidden'; input.name = pair[0]; input.value = pair[1]; input.setAttribute('data-bulk-all', '');
                form.appendChild(input);
            });
        });
    }

    function sync() {
        var meta = q('#bulkMeta'), banners = document.querySelectorAll('.tmr-bulk-banner');
        if (!meta || !banners.length) return;
        var total = parseInt(meta.dataset.total, 10) || 0, s = state();
        var allOnPage = s.page > 0 && s.checked === s.page;
        if (!allOnPage) allMatching = false;
        setFields(meta, allMatching);
        document.querySelectorAll('.tmr-bulk-count').forEach(function (el) {
            el.textContent = fill(el.dataset.text, { n: allMatching ? total : s.checked });
        });
        var show = allOnPage && total > s.page;
        banners.forEach(function (banner) {
            banner.textContent = '';
            banner.hidden = !show;
            if (!show) return;
            var button = document.createElement('button');
            button.type = 'button'; button.className = 'btn btn-link p-0 align-baseline no-loader';
            if (allMatching) {
                banner.appendChild(document.createTextNode(fill(meta.dataset.allText, { total: total }) + ' '));
                button.textContent = meta.dataset.clear; button.setAttribute('data-bulk-clear', '');
            } else {
                banner.appendChild(document.createTextNode(fill(meta.dataset.pageText, { n: s.page }) + ' '));
                button.textContent = fill(meta.dataset.allLink, { total: total }); button.setAttribute('data-bulk-all-link', '');
            }
            banner.appendChild(button);
        });
    }

    document.addEventListener('change', function (e) {
        if (e.target.matches('#selectAll, #selectAllMobile, ' + ROWS)) setTimeout(sync, 0);
    });

    document.addEventListener('click', function (e) {
        if (e.target.closest('[data-bulk-all-link]')) { allMatching = true; sync(); return; }
        if (e.target.closest('[data-bulk-clear]')) {
            allMatching = false;
            document.querySelectorAll(ROWS + ', #selectAll, #selectAllMobile').forEach(function (b) { b.checked = false; });
            var any = q(ROWS);
            if (any) any.dispatchEvent(new Event('change', { bubbles: true }));
            sync(); return;
        }
        if (e.target.closest('#mobileSelectToggle')) setTimeout(sync, 0);
    });

    // The confirmation always says how many records it will touch.
    document.addEventListener('show.bs.modal', function (e) {
        var meta = q('#bulkMeta');
        if (!meta) return;
        var n = allMatching ? parseInt(meta.dataset.total, 10) : state().checked;
        if (e.target.id === 'bulkDeleteModal') {
            var body = e.target.querySelector('.modal-body');
            if (body && meta.dataset.confirm) body.textContent = fill(meta.dataset.confirm, { n: n });
        } else if (e.target.id === 'bulkEditModal') {
            var note = e.target.querySelector('#bulkEditCount');
            if (note && meta.dataset.edit) note.textContent = fill(meta.dataset.edit, { n: n });
        }
    });

    // A fresh list (filter, search, page) starts with nothing selected.
    ['htmx:afterSwap', 'htmx:historyRestore'].forEach(function (name) {
        document.body.addEventListener(name, function () { allMatching = false; sync(); });
    });
})();

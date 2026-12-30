/* Small movements inside a phone's page: rows close up after a delete, a new entry is tinted for a moment, and a filtered list and
 * its total fade in. The styles (and the button press, the ticks and the switch, which need no script) are in phone_shell.css.
 *
 * Nothing here waits: a tap, a request and a page opening go ahead as they would without it. Only opacity, transform and one row's
 * colour move, so nothing is laid out again and nothing counts as a layout shift; nothing fades in on a page's first load, so the
 * time to its main content is the same.
 */
(function () {
    'use strict';
    var on = window.matchMedia('(max-width: 767.98px) and (prefers-reduced-motion: no-preference)');
    var KEY = 'tmr-phone-rows';
    var FRESH = 60000;      // how long after leaving a list its return can still show what was added
    var EASE = 'cubic-bezier(.2, .8, .2, 1)';
    var before = null;      // the list as it was, while a new one is being put in its place

    // Safari on an iPhone shows :active only where something listens for touches
    document.addEventListener('touchstart', function () {}, { passive: true });

    function key(row) {
        var template = row.querySelector('template');
        var gone = template && template.content.querySelector('[data-bs-target="#deleteModal"][data-url]');
        return gone ? gone.dataset.url.split('?')[0] : '';
    }
    function keys(scope) {
        var out = [];
        scope.querySelectorAll('.tx-panel .tx-row').forEach(function (row) { var k = key(row); if (k) out.push(k); });
        return out;
    }
    function total(scope) { var el = scope.querySelector('.tx-figure__amount'); return el ? el.textContent.trim() : null; }
    var seen = function (box) { return box.bottom > 0 && box.top < window.innerHeight; };

    document.addEventListener('htmx:beforeSwap', function (e) {
        before = null;
        var shell = e.detail.target;
        if (!on.matches || !e.detail.shouldSwap || !shell || !shell.querySelector || !shell.querySelector('.tx-panel')) return;
        before = { total: total(shell), tops: null };
        var asked = e.detail.requestConfig && e.detail.requestConfig.elt;
        if (!asked || asked.id !== 'deleteForm') return;
        before.tops = {};
        shell.querySelectorAll('.tx-panel .tx-row').forEach(function (row) {
            var k = key(row), box = row.getBoundingClientRect();
            if (k && box.top < window.innerHeight * 1.5) before.tops[k] = box.top;
        });
    });

    document.addEventListener('htmx:afterSwap', function (e) {
        var was = before, shell = e.target;
        before = null;
        if (!was || !shell || !shell.querySelector) return;
        var amount = shell.querySelector('.tx-figure__amount');
        if (amount && was.total !== null && amount.textContent.trim() !== was.total) amount.classList.add('feel-fade');
        if (!was.tops) {
            shell.querySelectorAll('.tx-panel').forEach(function (panel) { panel.classList.add('feel-fade'); });
            return;
        }
        // every place is read first and then the movements start, so the page is laid out once
        var moves = [];
        shell.querySelectorAll('.tx-panel .tx-row').forEach(function (row) {
            var k = key(row);
            if (!k || !(k in was.tops)) return;
            var box = row.getBoundingClientRect(), by = was.tops[k] - box.top;
            if (by && (seen(box) || was.tops[k] < window.innerHeight)) moves.push([row, by]);
        });
        moves.forEach(function (move) {
            move[0].animate([{ transform: 'translateY(' + move[1] + 'px)' }, { transform: 'none' }], { duration: 240, delay: 80, easing: EASE, fill: 'backwards' });
        });
    });

    // Adding an entry loads its list again: remember what the list held, and tint the one or two that were not there
    window.addEventListener('pagehide', function () {
        if (!on.matches) return;
        try {
            var held = keys(document);
            if (held.length) sessionStorage.setItem(KEY, JSON.stringify({ at: Date.now(), page: location.pathname + location.search, keys: held }));
            else sessionStorage.removeItem(KEY);
        } catch (err) { /* private mode */ }
    });
    function tintNew() {
        if (!on.matches) return;
        var was = null;
        try { was = JSON.parse(sessionStorage.getItem(KEY)); sessionStorage.removeItem(KEY); } catch (err) { /* the same */ }
        if (!was || was.page !== location.pathname + location.search || Date.now() - was.at > FRESH) return;
        var fresh = Array.prototype.filter.call(document.querySelectorAll('.tx-panel .tx-row'), function (row) { var k = key(row); return k && was.keys.indexOf(k) < 0; });
        if (fresh.length && fresh.length <= 3) fresh.forEach(function (row) { row.classList.add('feel-new'); });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', tintNew); else tintNew();
})();

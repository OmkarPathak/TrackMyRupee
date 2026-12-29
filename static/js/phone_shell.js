/* The bar at the top of a phone screen, and closing a full-screen form. See expenses/phone_shell.py for which page gets what. */
(function () {
    'use strict';
    document.documentElement.classList.add('phone-ready');      // (the fields have been tidied by now: see phone_shell.css)
    var phone = window.matchMedia('(max-width: 767.98px)');
    var bar = document.querySelector('[data-phone-bar]');
    var watcher = null;
    var watched = null;

    function heading() {
        return Array.prototype.find.call(document.querySelectorAll('main h1'), function (h) { return h.getClientRects().length; });
    }

    function nameOf(h) {
        if (bar.dataset.title) return bar.dataset.title;
        var copy = h.cloneNode(true);
        copy.querySelectorAll('a, button, .badge, .visually-hidden, i').forEach(function (n) { n.remove(); });
        return copy.textContent.trim().replace(/\s+/g, ' ');
    }

    // The list's own Search and Filter, again in the bar. tx_phone.js answers any button with these attributes, so a copy works as the original does.
    function copyActions() {
        var holder = bar.querySelector('[data-phone-actions]');
        holder.replaceChildren.apply(holder, Array.prototype.map.call(document.querySelectorAll('main [data-tx-search], main [data-tx-filter]'), function (b) {
            var copy = b.cloneNode(true);
            copy.removeAttribute('id');
            return copy;
        }));
    }

    function setUp() {
        if (!bar || !phone.matches) return;
        var h = heading();
        copyActions();
        if (h) bar.querySelector('[data-phone-title]').textContent = nameOf(h);
        if (h === watched) return;
        if (watcher) watcher.disconnect();
        watched = h;
        bar.classList.remove('is-on');
        if (!h) return;
        // a page with a bar all along: the heading is gone once it is behind the bar. Otherwise, once it has left the screen
        var edge = bar.classList.contains('phone-bar--sub') ? bar.offsetHeight : 0;
        watcher = new IntersectionObserver(function (entries) {
            var last = entries[entries.length - 1];
            // gone upwards only: a heading below the fold has not been read yet
            bar.classList.toggle('is-on', !last.isIntersecting && last.boundingClientRect.top < bar.offsetHeight);
        }, { rootMargin: '-' + edge + 'px 0px 0px 0px' });
        watcher.observe(h);
    }

    setUp();
    phone.addEventListener('change', setUp);
    document.body.addEventListener('htmx:afterSettle', setUp);

    // ── Closing a form ──────────────────────────────────────────────
    var row = document.querySelector('.is-phone-form .phone-form-actions');
    var form = row && row.closest('form');
    if (!form) return;
    var before = null;

    // Amounts are tidied when a field is entered ("450.00", "4,500"), which is not a change
    function state() {
        var out = [];
        new FormData(form).forEach(function (value, key) {
            if (key === 'csrfmiddlewaretoken' || typeof value !== 'string') return;
            var plain = value.replace(/,/g, '').trim();
            out.push(key + '=' + (/^-?\d+(\.\d+)?$/.test(plain) ? Number(plain) : plain));
        });
        return out.join('\n');
    }

    function remember() { if (before === null) before = state(); }
    ['pointerdown', 'keydown', 'focusin'].forEach(function (type) { form.addEventListener(type, remember, true); });

    // a form the server sent back holds what was typed before
    var refused = !!form.querySelector('.errorlist, .alert-danger, .is-invalid');

    // on the window, before anything else hears the tap: the page loader starts on a tapped link too, and would cover the question
    window.addEventListener('click', function (e) {
        var close = e.target.closest && e.target.closest('.phone-form-actions a.btn-action-cancel');
        if (!close || !phone.matches || !(refused || (before !== null && state() !== before))) return;
        e.preventDefault();
        e.stopPropagation();
        if (window.hideLoader) window.hideLoader();      // (a mouse starts the progress bar as it presses down)
        document.querySelector('[data-phone-discard]').href = close.href;
        bootstrap.Modal.getOrCreateInstance(document.getElementById('phoneDiscardModal')).show();
    }, true);
})();

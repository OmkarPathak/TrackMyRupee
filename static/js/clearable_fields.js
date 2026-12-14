/* A small x on optional fields that clears them.
 *
 * Which fields are optional is decided on the server (expenses/form_rendering.py marks them data-clearable), never guessed
 * here. Dropdowns that become the app's searchable dropdown (app_base.js) have their own x; this is for every other kind:
 * text, number, date, time, long text and plain selects. The x looks like the dropdown's (same class) and sits inside the
 * field at its right edge, clear of the browser's own date or number buttons. It shows only while the field has a value. */
(function () {
  'use strict';
  var SWAPPED = 'select.searchable-select, select.form-select:not([multiple]), select.django-multi-select:not([multiple])';
  var SIZE = 24;                                   // px: .searchable-select-clear is 1.5rem
  var states = [];
  var queued = false;

  function hasEmptyOption(select) {
    return Array.prototype.some.call(select.options, function (o) { return o.value === ''; });
  }
  function skip(el) {
    if (el.closest('.input-group, .form-floating') || el.hasAttribute('data-money') || el.hasAttribute('data-no-clear')) return true;
    if (el.tagName === 'SELECT') return el.multiple || el.matches(SWAPPED) || !hasEmptyOption(el);
    return false;
  }
  // how far from the field's right edge the x sits: past what the browser draws there (a select's arrow, a date's calendar)
  function inset(el) {
    if (el.tagName === 'SELECT') return 36;
    var type = (el.getAttribute('type') || 'text').toLowerCase();
    if (type === 'date' || type === 'time' || type === 'datetime-local' || type === 'month' || type === 'week') return 34;
    if (type === 'number') return 26;
    return 8;
  }

  function place(state) {
    var el = state.el, btn = state.btn;
    var shown = el.getClientRects().length > 0 && !el.disabled && !el.readOnly && el.value !== '' && el.value != null;
    if (!shown) { btn.hidden = true; return; }
    btn.hidden = false;                            // (measured while shown)
    var host = btn.offsetParent || document.body;
    var er = el.getBoundingClientRect(), left, top;
    if (host === document.body && getComputedStyle(host).position === 'static') {
      left = er.right + window.pageXOffset; top = er.top + window.pageYOffset;
    } else {
      var hr = host.getBoundingClientRect();
      left = er.right - hr.left - host.clientLeft + host.scrollLeft;
      top = er.top - hr.top - host.clientTop + host.scrollTop;
    }
    btn.style.left = (left - state.inset - SIZE) + 'px';
    btn.style.top = (el.tagName === 'TEXTAREA' ? top + 6 : top + (er.height - SIZE) / 2) + 'px';
  }

  function enhance(el) {
    if (el.dataset.tmrClear || skip(el)) return;
    el.dataset.tmrClear = '1';
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'searchable-select-clear tmr-input-clear';
    btn.tabIndex = -1;                             // (the keyboard clears a field by editing it)
    btn.hidden = true;
    btn.setAttribute('aria-label', gettext('Clear'));
    btn.innerHTML = '&times;';
    el.insertAdjacentElement('afterend', btn);
    var state = { el: el, btn: btn, inset: inset(el) };
    el.classList.add(state.inset > 8 ? 'tmr-clearable-wide' : 'tmr-clearable');
    states.push(state);
    btn.addEventListener('mousedown', function (e) { e.preventDefault(); });      // keep the focus where it is
    btn.addEventListener('click', function () {
      el.value = '';
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      el.focus();
      place(state);
    });
    if (window.ResizeObserver) new ResizeObserver(function () { place(state); }).observe(el);   // shown, hidden or resized
    place(state);
  }

  function scan(root) {
    (root || document).querySelectorAll('[data-clearable]').forEach(enhance);
  }
  function refresh() {
    states = states.filter(function (s) { return s.el.isConnected; });
    states.forEach(place);
  }
  function later() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(function () { queued = false; scan(); refresh(); });
  }

  function start() {
    scan();
    // a value set by a script without an event (a prefill), a modal or tab being opened, a swap by htmx
    [0, 300, 1000].forEach(function (ms) { setTimeout(later, ms); });
    new MutationObserver(later).observe(document.body, { childList: true, subtree: true });
  }
  document.addEventListener('input', function (e) { var s = states.find(function (x) { return x.el === e.target; }); if (s) place(s); }, true);
  document.addEventListener('change', function (e) { var s = states.find(function (x) { return x.el === e.target; }); if (s) place(s); }, true);
  document.addEventListener('reset', function () { setTimeout(refresh, 0); }, true);
  document.addEventListener('shown.bs.modal', later);
  document.addEventListener('shown.bs.tab', later);
  document.addEventListener('htmx:afterSettle', later);
  window.addEventListener('resize', later);
  window.addEventListener('load', later);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();

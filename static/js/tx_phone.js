// A phone's list (Transactions, Expenses, Income, Transfers, Big purchases, Subscriptions, an account's history): the row's sheet, and the header's Search, Filter and period buttons.
// Everything is delegated from the document, because htmx replaces the list on every change.
(function () {
  'use strict';
  let searching = false;
  // Search opened from the bar at the top, part-way down the list: the box takes the bar's place and the page does not move.
  // What is found is shown from the top of the page, and there the box is in its usual place under the title.
  let pinned = false;
  let found = '';          // the words the list was last searched for when the box was opened in the bar
  let from = null;         // where they were, for Cancel
  let shown = false;       // whether what was found has been shown, which moved the page
  let goBackTo = null;     // the same, while the whole list is on its way back
  let lastHit = null;      // the row whose sheet was opened: the keyboard goes back to it

  const shell = () => document.querySelector('#full-report-view, #calendar-shell, #transactions-shell, #expense-list-shell, #income-list-shell, #transfer-list-shell, #account-detail-shell, #capital-event-list-shell, #recurring-list-shell, #goal-detail-shell, #category-list-shell, #account-list-shell, #budget-shell, #investments-shell, #analytics-shell');

  const root = document.documentElement;

  const words = () => { const input = shell().querySelector('.tmr-search-input'); return input ? input.value.trim() : ''; };
  const goTo = (y) => window.scrollTo({ top: y, behavior: 'instant' });

  function pin(on) {
    pinned = on;
    root.classList.toggle('tx-search-pinned', on);
  }

  function pinSearch() {
    if (from === null) from = window.scrollY;
    found = words();
    pin(true);
    showSearch(true);
  }

  function showSearch(focus) {
    const s = shell();
    if (!s) return;
    searching = true;
    if (!pinned) s.classList.add('tx-searching');      // (this one moves what is under it)
    const row = s.querySelector('.tmr-toolbar-row');
    if (row && !row.querySelector('.tx-search-cancel')) {
      row.insertAdjacentHTML('beforeend', `<button type="button" class="btn btn-link px-1 tx-search-cancel d-md-none">${gettext('Cancel')}</button>`);
    }
    const input = s.querySelector('.tmr-search-input');
    if (input && focus && document.activeElement !== input) {      // (in it already: the cursor or selection stays)
      // (the input refuses focus that the person did not ask for: say this tap was on it)
      input.dispatchEvent(new PointerEvent('pointerdown'));
      input.focus({ preventScroll: true });
      input.setSelectionRange(input.value.length, input.value.length);
    }
  }

  function hideSearch() {
    const s = shell();
    searching = false;
    if (!s) return;
    s.classList.remove('tx-searching');
    const y = shown ? from : null;
    shown = false;
    pin(false);
    from = null;
    const clear = s.querySelector('.tmr-search-clear-btn');
    const input = s.querySelector('.tmr-search-input');
    const asked = !!(input && input.value && clear);
    if (asked) clear.click();
    else if (input) input.blur();
    if (y === null) return;
    if (asked) goBackTo = y;
    else goTo(y);
  }

  function backToRow() {
    if (lastHit && lastHit.isConnected && (document.activeElement === document.body || !document.activeElement)) lastHit.focus({ preventScroll: true });
  }

  function openSheet(row) {
    lastHit = row.querySelector('[data-tx-open]');
    const sheet = document.getElementById('txSheet');
    const body = document.getElementById('txSheetBody');
    body.replaceChildren(row.querySelector('template').content.cloneNode(true));
    // the tapped row stays marked while its sheet is up, so the tap is seen at once
    row.classList.add('tx-row--open');
    sheet.addEventListener('hidden.bs.offcanvas', () => {
      row.classList.remove('tx-row--open');
      if (!document.querySelector('.modal.show')) backToRow();      // (a window opened from the sheet has the keyboard now)
    }, { once: true });
    bootstrap.Offcanvas.getOrCreateInstance(sheet).show();
  }

  document.addEventListener('hidden.bs.modal', backToRow);

  // Safari on an iPhone shows :active only where something listens for touches
  document.addEventListener('touchstart', function () {}, { passive: true });

  document.addEventListener('click', function (e) {
    const open = e.target.closest('[data-tx-open]');
    if (open) {
      const row = open.closest('.tx-row');
      // while choosing expenses to edit or delete, a tap on the row ticks it
      if (open.closest('.selection-mode')) { row.querySelector('.tx-row__check input').click(); return; }
      openSheet(row);
      return;
    }

    if (e.target.closest('#txSheet [data-bs-toggle="modal"]')) {
      bootstrap.Offcanvas.getOrCreateInstance(document.getElementById('txSheet')).hide();
      return;
    }
    const search = e.target.closest('[data-tx-search]');
    if (search) { if (search.closest('[data-phone-bar]')) pinSearch(); else showSearch(true); return; }
    if (e.target.closest('.tx-search-cancel')) { hideSearch(); return; }

    const proxy = e.target.closest('[data-tx-filter], [data-tx-period]');
    if (proxy && shell()) {
      const target = shell().querySelector(proxy.matches('[data-tx-filter]') ? '#tmr-add-filter-btn' : '#tmr-time-dropdown-btn');
      // after this tap is over: the filter script closes an open menu on a tap outside it, and this one is still being handled
      if (target) setTimeout(() => target.click(), 0);
    }
  });

  document.addEventListener('DOMContentLoaded', function () {
    if (shell() && shell().classList.contains('tx-searching')) showSearch(false);
  });
  document.body.addEventListener('htmx:afterSettle', function (e) {
    if (e.detail?.target?.id === 'cal-day-panel') return;      // (a day under the Calendar's grid, not the list)
    const s = shell();
    if (s && goBackTo !== null && !searching) { goTo(goBackTo); goBackTo = null; }
    if (s && pinned && words() && words() !== found) { pin(false); shown = true; goTo(0); }
    if (!s || !(searching || s.classList.contains('tx-searching'))) return;
    showSearch(false);
    // the list was replaced while they were typing: put the cursor back (after the filter script has set the new box up)
    if (searching) setTimeout(() => showSearch(true), 0);
  });
})();

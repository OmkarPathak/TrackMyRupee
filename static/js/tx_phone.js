// A phone's list (Transactions, Expenses, Income, Transfers, Big purchases, Subscriptions, an account's history): the row's sheet, and the header's Search, Filter and period buttons.
// Everything is delegated from the document, because htmx replaces the list on every change.
(function () {
  'use strict';
  let searching = false;
  let lastHit = null;      // the row whose sheet was opened: the keyboard goes back to it

  const shell = () => document.querySelector('#transactions-shell, #expense-list-shell, #income-list-shell, #transfer-list-shell, #account-detail-shell, #capital-event-list-shell, #recurring-list-shell, #goal-detail-shell, #category-list-shell, #account-list-shell, #budget-shell, #investments-shell, #analytics-shell');

  function showSearch(focus) {
    const s = shell();
    if (!s) return;
    searching = true;
    s.classList.add('tx-searching');
    const row = s.querySelector('.tmr-toolbar-row');
    if (row && !row.querySelector('.tx-search-cancel')) {
      row.insertAdjacentHTML('beforeend', `<button type="button" class="btn btn-link px-1 tx-search-cancel d-md-none">${gettext('Cancel')}</button>`);
    }
    const input = s.querySelector('.tmr-search-input');
    if (input && focus && document.activeElement !== input) {      // (in it already: the cursor or selection stays)
      // (the input refuses focus that the person did not ask for: say this tap was on it)
      input.dispatchEvent(new PointerEvent('pointerdown'));
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
    }
  }

  function hideSearch() {
    const s = shell();
    searching = false;
    if (!s) return;
    s.classList.remove('tx-searching');
    const clear = s.querySelector('.tmr-search-clear-btn');
    const input = s.querySelector('.tmr-search-input');
    if (input && input.value && clear) clear.click();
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
    if (e.target.closest('[data-tx-search]')) { showSearch(true); return; }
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
  document.body.addEventListener('htmx:afterSettle', function () {
    const s = shell();
    if (!s || !(searching || s.classList.contains('tx-searching'))) return;
    showSearch(false);
    // the list was replaced while they were typing: put the cursor back (after the filter script has set the new box up)
    if (searching) setTimeout(() => showSearch(true), 0);
  });
})();

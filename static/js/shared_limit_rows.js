/* Accounts on a phone: tapping the row of a shared limit hides or shows its cards, and this device remembers it.
   They are shown until the person hides them, and always without this script. */
(function () {
  'use strict';
  const KEY = 'tmr_folded_limits';

  function folded() {
    try {
      const kept = JSON.parse(localStorage.getItem(KEY));
      return Array.isArray(kept) ? kept : [];
    } catch (err) { return []; }
  }

  function show(row, hide) {
    row.querySelector('.tx-row__hit').setAttribute('aria-expanded', String(!hide));
    document.querySelectorAll('[data-limit-kid]').forEach(kid => {
      if (kid.dataset.limitKid === row.dataset.sharedLimit) kid.toggleAttribute('data-folded', hide);
    });
  }

  function showAll() {
    const kept = folded();
    document.querySelectorAll('[data-shared-limit]').forEach(row => show(row, kept.includes(row.dataset.sharedLimit)));
  }

  document.addEventListener('click', event => {
    const row = event.target.closest('[data-shared-limit]');
    if (!row) return;
    const id = row.dataset.sharedLimit;
    const hide = row.querySelector('.tx-row__hit').getAttribute('aria-expanded') === 'true';
    show(row, hide);
    try { localStorage.setItem(KEY, JSON.stringify(folded().filter(other => other !== id).concat(hide ? id : []).slice(-50))); } catch (err) { /* it lasts for this visit */ }
  });
  document.addEventListener('htmx:afterSwap', showAll);
  showAll();
})();

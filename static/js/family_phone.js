/* The Family pages on a phone (templates/expenses/family/phone/). The sheets themselves are tx_phone.js's. */
(function () {
  'use strict';
  const PLACE = 'tmr-family-place';
  const phone = window.matchMedia('(max-width: 767.98px)');

  // A switch or a sheet's Save reloads the page: it comes back where it was
  document.addEventListener('submit', function (e) {
    if (!phone.matches || !e.target.closest('.fp, #txSheet, #deleteModal')) return;
    try { sessionStorage.setItem(PLACE, JSON.stringify([location.pathname + location.search, window.scrollY])); } catch (_) { /* it opens at the top */ }
  });
  window.addEventListener('load', function () {
    try {
      const place = JSON.parse(sessionStorage.getItem(PLACE) || 'null');
      sessionStorage.removeItem(PLACE);
      if (place && place[0] === location.pathname + location.search) window.scrollTo({ top: place[1], behavior: 'instant' });
    } catch (_) { /* nothing was kept */ }
  });

  // Who holds what: everyone, or one person
  function only(who) {
    const page = document.getElementById('holdings-phone');
    page.querySelectorAll('[data-fp-who]').forEach(function (chip) {
      const on = chip.dataset.fpWho === who;
      chip.classList.toggle('active', on);
      chip.setAttribute('aria-pressed', on);
    });
    let found = false;
    page.querySelectorAll('[data-fp-group]').forEach(function (group) {
      let some = false;
      group.querySelectorAll('[data-who]').forEach(function (row) {
        row.hidden = who !== '0' && row.dataset.who !== who;
        some = some || !row.hidden;
      });
      group.querySelectorAll('[data-fp-total]').forEach(function (total) { total.hidden = total.dataset.fpTotal !== who; });
      group.hidden = !some;
      found = found || some;
    });
    page.querySelector('[data-fp-none]').hidden = found;
    page.querySelector('[data-fp-everyone]').hidden = who !== '0';
  }

  const same = (v) => v.trim().replace(/\s+/g, ' ').toLowerCase();

  document.addEventListener('input', function (e) {
    const form = e.target.closest('[data-fp-delete]');
    if (form) form.querySelector('[type="submit"]').disabled = same(e.target.value) !== same(e.target.dataset.expected);
  });

  document.addEventListener('click', function (e) {
    const chip = e.target.closest('[data-fp-who]');
    if (chip) { only(chip.dataset.fpWho); return; }

    const add = e.target.closest('[data-fp-add]');
    if (add) {
      const box = add.closest('form').querySelector('[name="covers"]');
      const names = box.value.split(',').map((n) => n.trim()).filter(Boolean);
      if (!names.includes(add.dataset.fpAdd)) names.push(add.dataset.fpAdd);
      box.value = names.join(', ');
      return;
    }

    const copy = e.target.closest('[data-fp-copy]');
    const link = document.querySelector('[data-fp-link]');
    if (copy) {
      const done = () => { copy.textContent = copy.dataset.done; };
      const old = () => { link.select(); document.execCommand('copy'); done(); };
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(link.value).then(done, old); else old();
      return;
    }
    if (e.target.closest('[data-fp-share]')) navigator.share({ url: link.value }).catch(() => {});      // (closing the phone's own sheet is not an error)
  });

  document.querySelectorAll('[data-fp-share]').forEach((b) => { b.hidden = !navigator.share; });
})();

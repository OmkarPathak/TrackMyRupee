// Analytics and Home on a phone: "Look closer" opens one of the page's cards as a screen of its own. Which one is in the address
// (#weekdays), so the phone's Back closes it and a link can open it. Delegated from the document: htmx replaces the page's shell.
(function () {
  'use strict';
  const phone = window.matchMedia('(max-width: 767.98px)');
  const shell = () => document.querySelector('[data-report]');
  let from = 0;             // how far down the page they were
  let pushed = false;       // whether this page put the screen in the history (else there is nothing of ours to go back to)

  const wanted = () => decodeURIComponent(location.hash.slice(1));

  function show() {
    const s = shell();
    if (!s) return;
    const key = phone.matches ? wanted() : '';
    const opener = key && Array.from(s.querySelectorAll('[data-screen-open]')).find((a) => a.dataset.screenOpen === key);
    const was = s.dataset.screen || '';
    s.querySelectorAll('.is-open[data-card]').forEach((c) => c.classList.remove('is-open'));
    document.documentElement.classList.toggle('pr-screen-on', !!opener);
    if (!opener) {
      delete s.dataset.screen;
      if (was) {
        window.scrollTo({ top: from, behavior: 'instant' });
        const back = Array.from(s.querySelectorAll('[data-screen-open]')).find((a) => a.dataset.screenOpen === was);
        if (back) back.focus({ preventScroll: true });
      }
      pushed = false;
      return;
    }
    if (!was) from = window.scrollY;
    s.dataset.screen = key;
    s.querySelectorAll('[data-card]').forEach((c) => c.classList.toggle('is-open', c.dataset.card === key));
    const opened = s.querySelectorAll('.is-open[data-card]');
    opened.forEach((c) => c.classList.toggle('is-only', opened.length === 1));
    const title = s.querySelector('[data-screen-name]');
    title.textContent = opener.dataset.screenTitle;
    window.scrollTo({ top: 0, behavior: 'instant' });
    title.focus({ preventScroll: true });
    document.dispatchEvent(new CustomEvent('tmr:screen-opened', { detail: key }));
  }

  document.addEventListener('click', function (e) {
    const all = e.target.closest('[data-all-insights]');
    if (all) {
      const on = all.closest('#tour-smart-insights-card').classList.toggle('is-all');
      all.setAttribute('aria-expanded', String(on));
      all.textContent = on ? gettext('Show fewer') : gettext('All insights');
      return;
    }
    const open = e.target.closest('[data-screen-open]');
    if (open && phone.matches) {
      e.preventDefault();
      history.pushState({ screen: open.dataset.screenOpen }, '', '#' + open.dataset.screenOpen);
      pushed = true;
      show();
      return;
    }
    if (e.target.closest('[data-screen-close]')) {
      if (pushed) history.back();
      else { history.replaceState(history.state, '', location.pathname + location.search); show(); }
    }
  });

  // Back from a screen to the page it was opened on is not a page to fetch again: answered here, before htmx does
  window.addEventListener('popstate', function (e) {
    const s = shell();
    if (!s || !(s.dataset.screen || wanted()) || location.pathname + location.search !== s.dataset.at) return;
    e.stopImmediatePropagation();
    show();
  }, true);

  function settle() {
    const s = shell();
    if (s) s.dataset.at = location.pathname + location.search;
    show();
  }
  document.addEventListener('DOMContentLoaded', settle);
  document.body.addEventListener('htmx:afterSettle', function (e) { if (e.target && e.target.id === 'analytics-shell') settle(); });
  document.body.addEventListener('htmx:pushedIntoHistory', function () { const s = shell(); if (s) s.dataset.at = location.pathname + location.search; });
  // The Net Worth figures did not come: say so rather than wait for ever
  ['htmx:responseError', 'htmx:sendError'].forEach((name) => document.body.addEventListener(name, function (e) {
    const worth = document.getElementById('home-phone-networth');
    if (worth && e.detail?.target?.id === 'nw-slot') worth.innerHTML = '<div class="tx-group pr-worth">&mdash;</div>';
  }));
  phone.addEventListener('change', show);
})();

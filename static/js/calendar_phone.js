/* The Calendar on a phone: swipe between months, and each day as a tick or as its amounts. Nothing here runs on a wider screen.
   templates/expenses/partials/_calendar_content.html calls start() each time a month arrives. */
(function () {
  'use strict';

  var phone = window.matchMedia('(max-width: 767.98px)');
  var root = document.documentElement;
  var turning = 0;          // which way the month is turning: -1 back, 1 on, 0 still
  var SWIPE = 56;           // how far a finger has to go to turn the month
  var EDGE = 24;            // a swipe from the edge of the screen is the phone's own "back"

  // ── Ticks or amounts ──────────────────────────────────────────────────────
  function view() { return root.dataset.calView === 'amounts' ? 'amounts' : 'ticks'; }
  function paintToggle(shell) {
    shell.querySelectorAll('[data-show-as]').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.showAs === view())); });
  }
  document.addEventListener('click', function (e) {
    var button = e.target.closest('[data-show-as]');
    if (!button) return;
    if (button.dataset.showAs === 'amounts') root.dataset.calView = 'amounts'; else delete root.dataset.calView;
    try { localStorage.setItem('tmr_cal_view', button.dataset.showAs); } catch (err) { /* it lasts for this visit */ }
    paintToggle(button.closest('.cal'));
  });

  // ── Swiping ───────────────────────────────────────────────────────────────
  function arrows(shell) { return shell.querySelectorAll('.cal-nav-btn'); }

  function swipes(shell) {
    var month = shell.querySelector('.cal-month'), weeks = shell.querySelector('.cal-weeks'), x = null, y, moved;
    function letGo() { x = null; weeks.style.transform = ''; }
    month.addEventListener('touchstart', function (e) {
      var t = e.touches[0];
      letGo();
      if (!phone.matches || turning || e.touches.length > 1 || t.clientX < EDGE || t.clientX > window.innerWidth - EDGE) return;
      x = t.clientX; y = t.clientY; moved = 0;
    }, { passive: true });
    month.addEventListener('touchmove', function (e) {
      if (x === null) return;
      var dx = e.touches[0].clientX - x, dy = e.touches[0].clientY - y;
      if (!moved && Math.abs(dy) > Math.abs(dx)) { x = null; return; }       // they are scrolling the page
      moved = dx;
      weeks.style.transform = 'translateX(' + dx * .4 + 'px)';
    }, { passive: true });
    month.addEventListener('touchend', function () {
      if (x === null) return;
      var way = moved < 0 ? 1 : 0, far = Math.abs(moved) >= SWIPE;
      letGo();
      if (far) arrows(shell)[way].click();
    });
    month.addEventListener('touchcancel', letGo);
  }

  document.addEventListener('click', function (e) {
    var arrow = e.target.closest('.cal-nav-btn');
    if (!arrow) return;
    if (window.htmx) window.htmx.process(arrow);          // a month that has only just arrived is not wired up yet, and the turn would be lost
    turning = arrow === arrows(arrow.closest('.cal'))[0] ? -1 : 1;
  }, true);
  document.addEventListener('htmx:afterRequest', function (e) { if (e.detail.failed) turning = 0; });      // the month stays, and can be swiped again

  function start(shell) {
    paintToggle(shell);
    swipes(shell);
    if (turning && phone.matches) shell.querySelector('.cal-weeks').classList.add(turning < 0 ? 'from-left' : 'from-right');
    turning = 0;
  }

  /* A tapped day is right under the grid. Only on a short screen, where it would be out of sight, does the page move, and then
     no further than shows its first line and keeps the tapped day in view. True when there is nothing more to do. */
  function shown(panel) {
    if (!phone.matches) return false;
    var fab = document.getElementById('global-fab'), floor = fab && fab.getClientRects().length ? fab.getBoundingClientRect().top : window.innerHeight;
    var cell = document.querySelector('.cal-cell.is-selected');
    var need = panel.getBoundingClientRect().top + 110 - floor;
    if (need > 0) window.scrollBy({ top: Math.max(0, Math.min(need, cell ? cell.getBoundingClientRect().top - 60 : need)), behavior: 'smooth' });
    return true;
  }

  window.TMRCalendarPhone = { start: start, shown: shown };
  function boot() { var shell = document.getElementById('calendar-shell'); if (shell) start(shell); }
  if (document.readyState === 'complete') boot(); else document.addEventListener('DOMContentLoaded', boot);
})();

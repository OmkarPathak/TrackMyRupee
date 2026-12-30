/* The day drawer: "How was today?", adding an expense without leaving the page, and "Today is filled".

   Loaded on every signed-in page, so it only holds what opens the drawer; the drawer itself (and the New Expense form in it)
   is fetched the first time. It opens from
     - a link with data-day-drawer (Add > Add expense, the sidebar's Add, "Add one" on Home and the Calendar, Add on
       Expenses and Transactions, empty screens). data-day names the day. If the drawer
       cannot be loaded the link is simply followed, so an expense can always be added;
     - (data-money-sheet="income" or "move" opens the Add income or Move Money sheet the same way);
     - data-again on either names an entry to add once more: its details, with today's date;
     - ?checkin=2026-12-24 in the address, which is where the 9 pm reminder leads (&add=1 goes straight to the form).
   Markup: templates/components/day_drawer.html   Numbers and wording: expenses/day_log.py */
(function () {
  'use strict';

  var T = window.TMRToast;
  if (!T || !document.body) return;
  var URLS = T.URLS;
  var LANG = (document.documentElement.lang || 'en').slice(0, 2);
  var LOCALE = ({ hi: 'hi-IN', mr: 'mr-IN' }[LANG] || 'en-IN') + '-u-nu-latn';
  var ICON = { logged: 'bi-check-lg', nothing: 'tmr-leaf' };

  function t(text) { return window.gettext ? window.gettext(text) : text; }
  function tn(one, many, n) { return (window.ngettext ? window.ngettext(one, many, n) : (n === 1 ? one : many)).replace('%s', n); }
  function json(r) { if (!r.ok || r.redirected) throw new Error(r.url + ' ' + r.status); return r.json(); }

  // ── The server's side of a day ────────────────────────────────────────────
  function status(day, full) {
    return fetch(URLS.status + '?day=' + (day || '') + (full ? '&full=1' : ''), { credentials: 'same-origin' }).then(json);
  }
  function post(body) {
    return fetch(URLS.mark, {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': T.CSRF }, body: JSON.stringify(body)
    }).then(json);
  }
  // For whether the check-in works; the server sends it on only with analytics consent
  function track(event, props) {
    fetch(URLS.event, {
      method: 'POST', credentials: 'same-origin', keepalive: true,
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': T.CSRF }, body: JSON.stringify({ event: event, props: props })
    }).catch(function () { /* never in the way */ });
  }
  function failed() { T.showToast({ plain: t("We couldn't save that. Please try again."), tone: 'danger' }, 5000); }

  // Say (or take back) that nothing was spent on a day; the answer is the new status
  function mark(day, on, full) { return post({ day: day, on: on, full: !!full }); }

  // Days said to have nothing spent used to be kept in the browser only: hand them over once, then forget them here
  var handing;
  function handOver() { return handing || (handing = sendMarks(URLS.user)); }
  function sendMarks(user) {
    var key = 'tmr_nothing_spent:' + user, days;
    try { days = JSON.parse(localStorage.getItem(key)); } catch (e) { return Promise.resolve(false); }
    if (!days || !days.length) return Promise.resolve(false);
    return post({ import: days }).then(function () { localStorage.removeItem(key); return true; }).catch(function () { return false; });
  }

  // The coins of a week, in the markup of the page that shows them: name, then coin with a tick, a leaf or the date
  function paintWeek(list, week, names) {
    list.textContent = '';
    week.forEach(function (d) {
      var item = document.createElement('li'), name = document.createElement('span'), coin = document.createElement(names ? 'span' : 'b'), label = document.createElement('span');
      item.className = (names ? names.day + ' ' : '') + 'is-' + d.state + (d.now ? ' is-now' : '');
      if (names) { name.className = names.name; coin.className = names.coin; }
      name.textContent = d.name;
      if (ICON[d.state]) {
        var icon = document.createElement('i');
        icon.className = 'bi ' + ICON[d.state]; icon.setAttribute('aria-hidden', 'true');
        coin.appendChild(icon);
      } else { coin.textContent = d.num; }
      label.className = 'visually-hidden';
      label.textContent = (ICON[d.state] ? d.num : '') + ' ' + d.label;
      coin.appendChild(label); item.appendChild(name); item.appendChild(coin); list.appendChild(item);
    });
  }

  // ── Loading the drawer ────────────────────────────────────────────────────
  var box, canvas, loading;
  function find(name) { return box.querySelector('[data-' + name + ']'); }

  function asset(tag, props) {
    return new Promise(function (resolve, reject) {
      var node = Object.assign(document.createElement(tag), props);
      node.onload = resolve; node.onerror = reject;
      document.head.appendChild(node);
    });
  }
  // A sheet's markup, then its styles and scripts, all fetched at once. The node carries the addresses (data-css, data-js).
  // The scripts look for the markup, so they run once it is on the page: until then they are only fetched (preload).
  function fetchSheet(url, id) {
    var node;
    return fetch(url, { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok || r.redirected) throw new Error('sheet ' + r.status);
      return r.text();
    }).then(function (html) {
      node = new DOMParser().parseFromString(html, 'text/html').getElementById(id);
      node.dataset.js.split(' ').forEach(function (src) { document.head.appendChild(Object.assign(document.createElement('link'), { rel: 'preload', as: 'script', href: src })); });
      return Promise.all(node.dataset.css.split(' ').map(function (href) { return asset('link', { rel: 'stylesheet', href: href }); }));
    }).then(function () {
      document.body.appendChild(node);
      if (window.initSearchableSelects) window.initSearchableSelects(node);
      return Promise.all(node.dataset.js.split(' ').map(function (src) { return asset('script', { src: src, async: false }); }));      // (run in this order)
    }).then(function () { closeListFirst(node); return node; }).catch(function (e) {
      if (node && node.parentNode) node.parentNode.removeChild(node);
      throw e;
    });
  }
  // Escape closes an open list in the form first, and the sheet only on the next press
  function closeListFirst(node) {
    var listOpen = false;
    node.addEventListener('keydown', function () { listOpen = !!node.querySelector('.searchable-select-dropdown.show'); }, true);
    node.querySelector('.dayd-body').addEventListener('keydown', function (e) {
      if (e.key !== 'Escape' || !listOpen) return;
      e.stopPropagation();                  // the list's own Escape listener is on the document, so it is closed here
      node.querySelectorAll('.searchable-select-wrapper.open').forEach(function (list) {
        list.classList.remove('open');
        list.querySelector('.searchable-select-dropdown').classList.remove('show');
        list.querySelector('.searchable-select-btn').focus();
      });
    });
  }
  function load() {
    return loading || (loading = fetchSheet(URLS.drawer, 'tmr-day-drawer').then(function (node) {
      box = node; canvas = new window.bootstrap.Offcanvas(box); wire();
    }).catch(function (e) { loading = null; throw e; }));
  }
  // Add income and Move Money: their own sheet (static/js/money_sheet.js)
  var money;
  function loadMoney() { return money || (money = fetchSheet(URLS.money, 'tmr-money-sheet').catch(function (e) { money = null; throw e; })); }

  // ── The drawer ────────────────────────────────────────────────────────────
  // S.added: what was saved since it opened, newest last. S.changed: the page behind needs drawing again.
  var S = { shown: false, asking: null, added: [], changed: false, undo: null, info: null };

  function view(name) {
    box.querySelectorAll('[data-view]').forEach(function (v) { v.hidden = v.dataset.view !== name; });
    box.setAttribute('aria-labelledby', { ask: 'dayd-ask-title', add: 'tmr-c-title', done: 'dayd-done-title' }[name]);
    box.querySelector('.dayd-body').scrollTop = 0;
  }
  function busy(on) { box.querySelectorAll('[data-view="ask"] button, [data-view="done"] button, [data-added-undo]').forEach(function (b) { b.disabled = on; }); }
  function show() { S.shown = true; canvas.show(); }
  // The page behind shows amounts and days: draw it again rather than leave old ones on it
  function refresh(toast) {
    if (toast) { try { sessionStorage.setItem(T.TOAST_KEY, JSON.stringify({ toast: toast, until: Date.now() + T.TOAST_MS })); } catch (e) { /* private mode */ } }
    window.location.replace(window.location.pathname + window.location.search);
  }

  function ask(info) {
    S.info = info; S.asking = info.day;
    find('day').textContent = info.day_text;
    find('question').textContent = info.question;
    paintWeek(box.querySelector('[data-view="ask"] [data-week]'), info.week);
    view('ask');
  }

  // `undo` takes back what filled the day: {day} for "spent nothing", {url} for an expense
  function done(info, undo) {
    var whole = info.done_whole, week = box.querySelector('[data-view="done"] [data-week]'), medal = find('medal');
    S.info = info; S.undo = undo;
    medal.className = 'dayd-coin is-' + info.done_state;
    medal.firstElementChild.className = 'bi ' + (ICON[info.done_state] || ICON.logged);
    find('done-title').textContent = info.done_title;
    find('done-note').textContent = info.done_note;
    find('tomorrow-row').hidden = !info.tomorrow; find('tomorrow').textContent = info.tomorrow;
    week.hidden = !whole; if (whole) paintWeek(week, info.week);
    find('daily').hidden = !info.note;
    if (info.note) {
      var link = find('daily-link');
      find('daily-text').textContent = info.note.text;
      link.hidden = !info.note.url; link.textContent = info.note.link + ' →'; link.href = info.note.url || '#';
    }
    find('blank-text').textContent = info.blank ? info.blank.text : '';
    remind(undo ? reminderQuestion(info) : '');        // asked on filling a day, not on looking at one
    find('blank').hidden = !info.blank || !find('remind').hidden;
    find('undo').hidden = !undo; find('done-foot').style.gridTemplateColumns = undo ? '' : '1fr';
    view('done');
    if (S.shown) find('done-title').focus();
  }

  /* The 9 pm reminder. The server says whether it may be asked about (expenses/prompts.py: drawer_question), this browser whether
     notifications are on, not asked for yet, or need the app on the Home Screen first (static/js/reminder_optin.js). */
  function reminderQuestion(info) {
    var here = window.TMRReminder ? window.TMRReminder.state() : '';
    if (info.reminder === 'ask') return here === 'ask' || here === 'ios-install' ? here : '';
    return info.reminder === 'amounts' && here === 'on' ? 'amounts' : '';
  }
  function remind(state) {
    var asking = state === 'ask' || state === 'amounts', finish = find('finish');
    find('remind').hidden = !state;
    box.querySelectorAll('[data-remind-when]').forEach(function (v) { v.hidden = v.dataset.remindWhen !== state; });
    find('remind-error').hidden = true;
    if (state === 'amounts') find('amounts-example').textContent = box.querySelector('[data-word="example"]').textContent.replace('{amount}', S.info.tomorrow);
    // one green button at a time: the question's while there is one
    finish.classList.toggle('btn-action-primary', !asking); finish.classList.toggle('btn-action-cancel', asking);
  }
  function answered(state) { remind(state); find(state ? 'remind' : 'finish').focus({ preventScroll: true }); }
  function turnOn() {
    var button = find('remind-on');
    find('remind-error').hidden = true; button.disabled = true;
    window.TMRReminder.enable().then(function () {
      window.tmrPrompt('reminder', 'accept');
      find('amounts').checked = !!S.info.reminder_amounts;
      if (!S.info.reminder_amounts) window.tmrPrompt('reminder_amounts', 'choice', 'off');     // the switch is in front of them: not asked again
      S.changed = true; answered('on');
    }).catch(function () {
      if (window.TMRReminder.state() === 'blocked') answered('blocked');
      else find('remind-error').hidden = window.Notification && window.Notification.permission === 'default';      // closed the browser's question: no error
    }).then(function () { button.disabled = false; });
  }
  function showAmounts(on) { S.info.reminder_amounts = on; window.tmrPrompt('reminder_amounts', 'choice', on ? 'on' : 'off'); }

  // `again`: the expense to add once more ("Add again"). The promise is kept once its details are in the form
  function add(day, entry, again) {
    S.added = []; paintAdded();
    view('add');
    var ready = window.TMRComposer.start({
      entry: entry, day: day, again: again,
      onDay: function (iso) {
        var text = /^\d{4}-\d\d-\d\d$/.test(iso || '') ? new Date(iso + 'T00:00:00').toLocaleDateString(LOCALE, { weekday: 'long', day: 'numeric', month: 'long' }) : '';
        find('add-day').textContent = text;
      },
      onSaved: saved, onLeave: leaveForm, onFailed: saveFailed, isShown: function () { return S.shown; }
    });
    // A phone's keyboard would cover "Your usual", so there it waits for a tap
    if (S.shown && window.matchMedia('(pointer: fine)').matches) window.TMRComposer.focus();
    return ready;
  }
  function paintAdded() {
    var n = S.added.length;
    find('added').hidden = !n;
    find('added-text').textContent = n ? tn('%s expense added. Add the next one.', '%s expenses added. Add the next one.', n) : '';
    box.querySelectorAll('[data-cancel]').forEach(function (b) { b.textContent = box.querySelector('[data-word="' + (n ? 'done' : 'cancel') + '"]').textContent; });
  }

  function saved(j, toast, another) {
    S.changed = true;
    S.added.push({ day: j.expense.date, url: j.undo_url, toast: toast });
    if (!S.shown) { refresh(toast); return; }          // closed while it was saving
    if (another) { paintAdded(); if (window.matchMedia('(pointer: fine)').matches) window.TMRComposer.focus(); return; }
    finishAdding();
  }
  // The form is no longer there to say so (closed, or opened afresh): say it on the page
  function saveFailed(reason) {
    if (reason) T.showToast({ plain: reason, tone: 'danger' }, 8000);
    else failed();
  }
  /* Only the entry that filled a day of the last week gets "Today is filled". Adding to a day that already had something is
     everyday work: the drawer closes, and the page says what was added, as it always has. */
  function finishAdding() {
    var last = S.added[S.added.length - 1], same = S.added.filter(function (a) { return a.day === last.day; }).length;
    status(last.day, true).then(function (info) {
      if (info.day === last.day && info.entries <= same && S.shown) {
        track('day_filled', { today: info.day === new Date().toLocaleDateString('en-CA') });
        done(info, { url: last.url });
      } else refresh(last.toast);
    }).catch(function () { refresh(last.toast); });
  }
  function leaveForm() {
    if (S.added.length) finishAdding();
    else if (S.asking) view('ask');
    else canvas.hide();
  }

  function answer(day) {
    busy(true);
    mark(day, true, true).then(function (info) { S.changed = true; done(info, { day: day }); }).catch(failed).then(function () { busy(false); });
  }
  function takeBack() {
    var undo = S.undo;
    busy(true);
    (undo.day ? mark(undo.day, false) : removeExpense(undo.url).then(function () { return status(S.info.day); })).then(function (info) {
      S.changed = true;
      if (info.is_open) ask(info); else status(info.day, true).then(function (full) { done(full, null); });
    }).catch(failed).then(function () { busy(false); });
  }
  // The form stays in the page, so it has to hear that the balance and "Your usual" have changed back
  function removeExpense(url) {
    return fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': T.CSRF } }).then(json)
      .then(function (j) { window.TMRComposer.reload(); return j; });
  }

  function wire() {
    find('nothing').addEventListener('click', function () { answer(S.info.day); });
    find('add').addEventListener('click', function () { add(S.info.day, 'day_check'); });
    find('blank-nothing').addEventListener('click', function () { answer(S.info.blank.iso); });
    find('blank-add').addEventListener('click', function () { S.asking = null; add(S.info.blank.iso, 'day_check'); });
    find('undo').addEventListener('click', takeBack);
    find('remind-on').addEventListener('click', turnOn);
    box.querySelectorAll('[data-remind-later]').forEach(function (b) {
      b.addEventListener('click', function () { window.tmrPrompt('reminder', 'dismiss'); S.changed = true; answered(''); });
    });
    find('amounts').addEventListener('change', function (e) { showAmounts(e.target.checked); });
    find('amounts-no').addEventListener('click', function () { showAmounts(false); answered(''); });
    find('amounts-yes').addEventListener('click', function () { showAmounts(true); answered('amounts-on'); });
    find('added-undo').addEventListener('click', function () {
      var last = S.added[S.added.length - 1];
      busy(true);
      removeExpense(last.url).then(function () { S.added.pop(); paintAdded(); }).catch(failed).then(function () { busy(false); });
    });
    box.addEventListener('shown.bs.offcanvas', function () {
      if (!box.querySelector('[data-view="add"]').hidden && window.matchMedia('(pointer: fine)').matches) window.TMRComposer.focus();
    });
    box.addEventListener('hidden.bs.offcanvas', function () { S.shown = false; if (S.changed) refresh(); });
  }

  /* opts.view: 'ask' or 'add'; opts.day: the day it is about (today when left out); opts.entry: for the form's analytics;
     opts.again: the expense to add once more */
  function open(opts) {
    return load().then(function () {
      S.asking = null; S.added = []; S.changed = false; S.undo = null;
      track('day_drawer_opened', { view: opts.view === 'add' ? 'add' : 'ask', entry: opts.entry });
      if (opts.view === 'add') { var ready = add(opts.day, opts.entry, opts.again); return opts.again ? ready.then(show) : show(); }
      return status(opts.day, true).then(function (info) {
        if (info.is_open) ask(info); else done(info, null);
        show();
      });
    });
  }

  window.TMRDay = { open: open, status: status, mark: mark, failed: failed, handOver: handOver, paintWeek: paintWeek };

  // ── What opens it ─────────────────────────────────────────────────────────
  document.addEventListener('click', function (e) {
    var link = e.target.closest ? e.target.closest('[data-day-drawer], [data-money-sheet]') : null;
    if (!link || e.defaultPrevented || e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    var kind = link.dataset.moneySheet;
    var form = document.getElementById('tmr-composer');
    if (!kind && form && !form.closest('#tmr-day-drawer')) return;        // already on the New Expense page (not just the drawer, still loading)
    e.preventDefault();
    if (link.getAttribute('aria-busy')) return;
    link.setAttribute('aria-busy', 'true');
    if (window.tmrHold) window.tmrHold(link);
    var leaving = false;
    var sheet = link.closest('.offcanvas.show'), menu = sheet && window.bootstrap.Offcanvas.getInstance(sheet);
    // Closing the + menu while the drawer is on its way means "never mind"
    var dismissed = false;
    function dismiss() { dismissed = true; }
    if (sheet) sheet.addEventListener('hide.bs.offcanvas', dismiss);
    (kind ? loadMoney() : load()).then(function () {
      if (sheet) sheet.removeEventListener('hide.bs.offcanvas', dismiss);
      if (dismissed) return null;
      // one sheet at a time: the + menu has to be gone before this one opens
      return Promise.resolve(menu && new Promise(function (resolve) { sheet.addEventListener('hidden.bs.offcanvas', resolve, { once: true }); menu.hide(); }))
        .then(function () { return kind ? window.TMRMoney.open(kind, link.dataset.again) : open({ again: link.dataset.again, view: link.dataset.dayDrawer, day: link.dataset.day, entry: link.dataset.entry }); });
    }).catch(function () {
      if (dismissed) return;
      leaving = true;
      if (window.showLoader) window.showLoader(link.href);
      window.location.assign(link.href);
    }).then(function () {
      link.removeAttribute('aria-busy');
      if (!leaving && window.tmrRelease) window.tmrRelease();
    });
  });

  // Opening the + menu on a phone fetches the drawer in the background, so the next tap does not wait for it
  document.addEventListener('show.bs.offcanvas', function (e) {
    if (e.target.querySelector('[data-day-drawer]')) load().catch(function () { /* tried again on the tap */ });
    if (e.target.querySelector('[data-money-sheet]')) loadMoney().catch(function () { /* as above */ });
  });

  function boot() {
    var moved = handOver();
    var url = new URL(window.location.href), day = url.searchParams.get('checkin');
    if (!day) return;
    var view = url.searchParams.get('add') ? 'add' : 'ask';
    ['checkin', 'add'].forEach(function (k) { url.searchParams.delete(k); });
    history.replaceState(history.state, '', url.pathname + url.search + url.hash);      // a refresh does not ask again
    moved.then(function () { return open({ view: view, day: day, entry: 'day_check' }); }).catch(function () { /* the page they are on is Home: its week card asks too */ });
  }
  if (document.readyState === 'complete') boot(); else document.addEventListener('DOMContentLoaded', boot);
})();

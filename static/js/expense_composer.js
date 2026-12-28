/* New Expense form: type one line, review six fields, add.
 * Markup: templates/components/expense_composer_card.html   Styles: static/css/expense_composer.css
 * Loaded on /expenses/add/, and by the day drawer (day_drawer.js) the first time it opens on any other page. There the
 * drawer decides what happens around the form: it calls TMRComposer.start(), and is told when an expense is saved or left.
 * (The toast and the N shortcut are expense_toast.js, loaded everywhere.)
 * Endpoints: parse-expense (dry run), expense-composer-{data,save,event}, expense-composer-undo.
 */
(function () {
  'use strict';

  var T = window.TMRToast;
  var root = document.getElementById('tmr-composer');
  var meta = document.getElementById('tmr-c-i18n-page');
  if (!T || !root || !meta) return;
  var drawer = root.hasAttribute('data-drawer') ? {} : null;   // the drawer's callbacks: onSaved, onLeave, onDay

  var $ = function (id) { return document.getElementById(id); };
  meta.querySelectorAll('[data-k]').forEach(function (el) { T.I[el.dataset.k] = el.textContent; });
  var t = T.t, CSRF = T.CSRF, showToast = T.showToast, hooks = T.hooks;
  var TOAST_MS = T.TOAST_MS, TOAST_KEY = T.TOAST_KEY;
  var URLS = {
    parse: meta.dataset.parseUrl,
    data: meta.dataset.dataUrl,
    save: meta.dataset.saveUrl,
    event: meta.dataset.eventUrl,
    category: meta.dataset.categoryUrl,
    account: meta.dataset.accountUrl,
    capital: meta.dataset.capitalUrl,
    addPath: T.URLS.addPath,
    pricing: meta.dataset.pricingUrl
  };
  var LANG = (document.documentElement.lang || 'en').slice(0, 2).toLowerCase();
  var LOCALE = { hi: 'hi-IN', mr: 'mr-IN' }[LANG] || 'en-IN';


  // Field -> analytics/server name; also the Enter-to-next order (currency is Tab-only).
  var FIELDS = ['amount', 'date', 'description', 'category', 'account', 'payment'];
  var EVENT_FIELD = {
    amount: 'amount', currency: 'currency', date: 'date', description: 'description',
    category: 'category', account: 'account', payment: 'payment_method'
  };

  // On a phone the full prompt does not fit the input and gets cut mid-sentence, so there the question is
  // shown as a label above the input and the placeholder keeps only the example.
  (function () {
    var input = document.getElementById('tmr-quick-input');
    if (!input || !window.matchMedia) return;
    var mq = window.matchMedia('(max-width: 575.98px)');
    function apply() {
      input.placeholder = (mq.matches || drawer ? input.dataset.placeholderShort : input.dataset.placeholderLong) || input.placeholder;
    }
    apply();
    if (mq.addEventListener) mq.addEventListener('change', apply); else if (mq.addListener) mq.addListener(apply);
  })();

  // ── Elements ──────────────────────────────────────────────────────────────
  var el = {
    quick: $('tmr-quick-input'), go: $('tmr-go'), mic: $('tmr-mic'), paste: $('tmr-paste'),
    dateNote: $('tmr-datenote'), dateNoteText: $('tmr-datenote-text'), dateNoteReset: $('tmr-datenote-reset'),
    voiceMsg: $('tmr-voice-msg'),
    stateA: $('tmr-state-a'), stateB: $('tmr-state-b'), usual: $('tmr-usual'), manual: $('tmr-manual'), quickBlock: $('tmr-quick-block'),
    bHelp: $('tmr-b-help'), bNotice: $('tmr-b-notice'), bError: $('tmr-b-error'),
    bErrorText: $('tmr-b-error-text'), bErrorActions: $('tmr-b-error-actions'),
    grid: $('tmr-grid'), sum: $('tmr-sum'), sumEdit: $('tmr-sum-edit'), sumAmount: $('tmr-sum-amount'),
    amount: $('tmr-amount'), currency: $('tmr-currency'), amountMsg: $('tmr-amount-msg'),
    dateGroup: $('tmr-date-group'), dateInput: $('tmr-date-input'), dateCustom: $('tmr-date-custom'),
    pickFace: $('tmr-pick-face'), dateMsg: $('tmr-date-msg'),
    description: $('tmr-description'),
    category: $('tmr-category'), categoryMsg: $('tmr-category-msg'),
    catInline: $('tmr-cat-inline'), catName: $('tmr-cat-name'), catSave: $('tmr-cat-save'),
    catCancel: $('tmr-cat-cancel'), catMsg: $('tmr-cat-msg'),
    account: $('tmr-account'), accountMsg: $('tmr-account-msg'),
    payGroup: $('tmr-pay-group'), payMsg: $('tmr-pay-msg'),
    foot: $('tmr-foot'), cancel: $('tmr-cancel'), addAnother: $('tmr-add-another'), add: $('tmr-add'),
    capHint: $('tmr-capital-hint'), capHintText: $('tmr-capital-hint-text'), capLink: $('tmr-capital-link'),
    live: $('tmr-live')
  };
  var fieldEl = {};
  root.querySelectorAll('[data-field]').forEach(function (n) { fieldEl[n.dataset.field] = n; });
  var addHtml = el.add.innerHTML;
  var pickLabel = el.pickFace.textContent;

  // ── State ─────────────────────────────────────────────────────────────────
  var S = {
    open: false, view: 'A', sum: false, row: null, data: null, loading: null,
    v: { amount: '', currency: '₹', date: '', description: '', category: '', accountId: '', payment: 'Cash' },
    origin: {}, tag: {}, check: {}, edited: {}, usedParse: false,
    key: '', openedAt: 0, entry: 'other', stickyDate: null, saving: false,
    opener: null, parseSeq: 0, pushed: false, lastAnother: false,
    deepLink: false, nextUrl: '', prevCategory: ''
  };

  function uuid() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
      var r = Math.random() * 16 | 0;
      return (c === 'x' ? r : (r & 0x3 | 0x8)).toString(16);
    });
  }
  function live(text) {
    el.live.textContent = '';
    setTimeout(function () { el.live.textContent = text; }, 40);
  }
  function show(node, on) { node.hidden = !on; }

  // ── Dates ─────────────────────────────────────────────────────────────────
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function isoOf(d) { return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()); }
  function todayISO() { return (S.data && S.data.today) || isoOf(new Date()); }
  function addDays(iso, n) {
    var p = iso.split('-');
    var d = new Date(+p[0], +p[1] - 1, +p[2] + n);
    return isoOf(d);
  }
  function fmtDate(iso) {
    var p = iso.split('-');
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    var opts = { day: 'numeric', month: 'short' };
    if (d.getFullYear() !== new Date().getFullYear()) opts.year = 'numeric';
    try { return d.toLocaleDateString(LOCALE, opts); } catch (e) { return iso; }
  }
  function dateKind(iso) {
    if (iso === todayISO()) return 'today';
    if (iso === addDays(todayISO(), -1)) return 'yesterday';
    return 'custom';
  }
  function validISO(s) { return /^\d{4}-\d{2}-\d{2}$/.test(s || '') && !isNaN(new Date(s + 'T00:00:00')); }

  // ── Amount formatting (Indian grouping for rupees) ────────────────────────
  function sanitizeAmount(str) {
    var out = '', dot = false, dec = 0;
    for (var i = 0; i < str.length; i++) {
      var ch = str[i];
      if (ch >= '0' && ch <= '9') {
        if (dot) { if (dec >= 2) continue; dec++; }
        out += ch;
      } else if (ch === '.' && !dot) { dot = true; out += '.'; }
    }
    var parts = out.split('.');
    parts[0] = parts[0].replace(/^0+(?=\d)/, '').slice(0, 12);
    if (out.charAt(0) === '.') parts[0] = '0';
    return parts.length > 1 ? parts[0] + '.' + parts[1] : parts[0];
  }
  function groupInt(digits, cur) {
    if (digits.length <= 3) return digits;
    if (cur === '₹') {
      return digits.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ',') + ',' + digits.slice(-3);
    }
    return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }
  function formatAmount(raw, cur) {
    if (!raw) return '';
    var p = raw.split('.');
    return groupInt(p[0], cur) + (p.length > 1 ? '.' + p[1] : '');
  }
  function amountNumber() { var n = parseFloat(S.v.amount); return isNaN(n) ? 0 : n; }
  function symbolFmt(n, cur) {
    return cur + formatAmount(String(Math.round(n * 100) / 100), cur);
  }

  // Big purchases can be logged as a Capital Event instead (kept out of monthly spending and budgets). The link
  // carries what has been entered so nothing has to be typed again.
  function capitalUrl() {
    var q = ['amount=' + encodeURIComponent(S.v.amount), 'currency=' + encodeURIComponent(S.v.currency)];
    if (S.v.date) q.push('date=' + encodeURIComponent(S.v.date));
    if (S.v.description) q.push('note=' + encodeURIComponent(S.v.description));
    if (S.v.accountId) q.push('account=' + encodeURIComponent(S.v.accountId));
    if (S.v.category) q.push('category=' + encodeURIComponent(S.v.category));
    return URLS.capital + '?' + q.join('&');
  }
  function updateCapitalHint() {
    var limit = S.data && S.data.capital_hint_thresholds ? (S.data.capital_hint_thresholds[S.v.currency] || 5000) : 5000;
    var on = amountNumber() >= limit;
    show(el.capHint, on);
    if (on) {
      el.capHintText.textContent = t('capitalHint');
      el.capLink.textContent = t('capitalLink');
      el.capLink.href = capitalUrl();
    }
  }

  // ── Fields: painting state onto the DOM ───────────────────────────────────
  var TAG_TEXT = { auto: 'tagAuto', lastused: 'tagLastUsed', today: 'tagToday', check: 'tagCheck' };

  function paintTag(f) {
    var wrap = fieldEl[f];
    if (!wrap) return;
    var tag = S.tag[f];
    var node = wrap.querySelector('[data-tag]');
    wrap.dataset.origin = S.origin[f] || 'default';
    wrap.classList.toggle('is-check', tag === 'check');
    if (!tag) { node.hidden = true; node.textContent = ''; return; }
    node.hidden = false;
    node.className = 'tmr-tag' + (tag === 'check' ? ' tmr-tag--check' : (tag === 'lastused' || tag === 'today' ? ' tmr-tag--neutral' : ''));
    node.textContent = '';
    if (tag === 'check') {
      var i = document.createElement('i');
      i.className = 'bi bi-exclamation-triangle-fill';
      i.setAttribute('aria-hidden', 'true');
      node.appendChild(i);
    }
    node.appendChild(document.createTextNode(t(TAG_TEXT[tag])));
  }

  // The app's .tmr-pill / .payment-method-item styles key off .active, so mirror the checked radio.
  function syncActive() {
    root.querySelectorAll('label.tmr-sel').forEach(function (l) {
      var r = l.querySelector('input[type=radio]');
      l.classList.toggle('active', !!(r && r.checked));
    });
  }

  function paintDate() {
    var iso = S.v.date, kind = dateKind(iso);
    el.dateGroup.querySelectorAll('input[type=radio]').forEach(function (r) { r.checked = r.value === kind; });
    el.pickFace.textContent = kind === 'custom' ? fmtDate(iso) : pickLabel;
    el.dateInput.value = iso;
    syncActive();
    var future = iso > todayISO();
    el.dateMsg.hidden = !future;
    el.dateMsg.textContent = future ? t('futureDate') : '';
    if (drawer && drawer.onDay) drawer.onDay(iso);
  }

  function paintSelects() {
    el.currency.value = S.v.currency;
    el.category.value = S.v.category && optionExists(el.category, S.v.category) ? S.v.category : '';
    el.account.value = S.v.accountId && optionExists(el.account, String(S.v.accountId)) ? String(S.v.accountId) : '';
    [el.currency, el.category, el.account].forEach(refreshSelect);
  }

  function paint() {
    paintSelects();
    el.amount.value = formatAmount(S.v.amount, S.v.currency);
    el.description.value = S.v.description;
    el.payGroup.querySelectorAll('input').forEach(function (r) { r.checked = r.value === S.v.payment; });
    syncActive();
    paintDate();
    FIELDS.forEach(paintTag);
    updateDateNote();
    updateCapitalHint();
    paintSum();
  }
  // The app's searchable-select component hides the real <select> and shows its own button; it must
  // be told when options or the value change from script, and focus goes to its button.
  // When a search in the category dropdown finds nothing, offer to create that category right there.
  var catWatched = false;
  function watchCategorySearch() {
    var wrap = el.category.closest('.searchable-select-wrapper');
    var list = wrap && wrap.querySelector('.searchable-select-list');
    if (!list || catWatched) return;
    catWatched = true;
    new MutationObserver(function () {
      var term = (wrap.querySelector('.searchable-select-search') || {}).value || '';
      term = term.trim();
      if (!term || !list.querySelector('.searchable-select-empty') || list.querySelector('.tmr-create-item')) return;
      var item = document.createElement('div');
      item.className = 'searchable-select-item tmr-create-item';
      item.textContent = t('createNamed', { name: term });
      item.addEventListener('click', function () {
        var dd = wrap.querySelector('.searchable-select-dropdown');
        if (dd) dd.classList.remove('show');
        wrap.classList.remove('open');
        el.catMsg.hidden = true; el.catName.value = term;
        show(el.catInline, true); el.catName.focus();
      });
      list.appendChild(item);
    }).observe(list, { childList: true });
  }

  function refreshSelect(sel) {
    if (sel === el.category) watchCategorySearch();
    if (typeof sel.searchableSelectRefresh === 'function') sel.searchableSelectRefresh();
    if (sel === el.category) {
      // "Select category" is only a placeholder on the button, never an option in the list.
      var btn = ctl(sel), empty = sel.selectedIndex < 0;
      if (empty) btn.textContent = t('selectCategory');
      btn.classList.toggle('tmr-placeholder', empty);
    }
  }
  function ctl(sel) {
    var w = sel.closest('.searchable-select-wrapper');
    return (w && w.querySelector('.searchable-select-btn')) || sel;
  }
  function optionExists(sel, value) {
    for (var i = 0; i < sel.options.length; i++) if (sel.options[i].value === value) return true;
    return false;
  }

  function populateSelects() {
    var d = S.data;
    if (!d) return;
    el.currency.textContent = '';
    d.currencies.forEach(function (c) {
      var o = new Option(c.symbol === c.code ? c.code : c.symbol + ' ' + c.code, c.symbol);
      o.title = c.label;
      el.currency.add(o);
    });
    fillCategories();
    el.account.textContent = '';
    d.accounts.forEach(function (a) {
      var opt = new Option(a.label, String(a.id));
      opt.dataset.short = a.name;        // the closed field shows the name; the open list keeps the balance
      el.account.add(opt);
    });
    paintSelects();       // lists filled again (after a save) keep showing what was chosen
  }
  function fillCategories() {
    el.category.textContent = '';
    (S.data ? S.data.categories : []).forEach(function (c) { el.category.add(new Option(c, c)); });
    el.category.add(new Option(t('createCategory'), '__create__'));
    refreshSelect(el.category);
  }

  // ── The summary ───────────────────────────────────────────────────────────
  // Once the text has been read (or a usual was tapped) the same six fields are shown as a summary: the amount, then a line for
  // each of the rest, which opens its choices right below it. Only what the app is not sure of starts open.
  var ROWS = ['description', 'category', 'account', 'payment', 'date'];
  var PILLS = 5;
  var fullOrder = Array.prototype.slice.call(el.grid.children);
  var sumOrder = [el.sum, fieldEl.amount, el.capHint, fieldEl.description, fieldEl.category, el.catInline, fieldEl.account, fieldEl.payment, fieldEl.date];
  var rowBtn = {};
  ROWS.forEach(function (f) { rowBtn[f] = el.stateB.querySelector('[data-row="' + f + '"]'); });
  var byPointer = false;                     // the arrow keys move through radios: only a tap or a click is a choice made
  el.stateB.addEventListener('pointerdown', function () { byPointer = true; }, true);
  el.stateB.addEventListener('keydown', function () { byPointer = false; }, true);

  function setSum(on) {
    if (on !== S.sum) (on ? sumOrder : fullOrder).forEach(function (n) { el.grid.appendChild(n); });
    S.sum = on;
    el.grid.classList.toggle('is-sum', on);
    show(el.sum, on);
    setRow(null);
  }
  function unsure(f) {
    if (f === 'description') return false;                 // (it can be left out)
    var value = { category: S.v.category, account: S.v.accountId, payment: S.v.payment, date: S.v.date }[f];
    return !value || S.tag[f] === 'check';
  }
  function firstUnsure() { return ROWS.filter(unsure)[0] || null; }
  function setRow(f) {                       // 'edit' is the amount
    S.row = f;
    ROWS.forEach(function (r) {
      fieldEl[r].classList.toggle('is-open', S.sum && r === f);
      fieldEl[r].classList.remove('is-more');
      rowBtn[r].setAttribute('aria-expanded', String(r === f));
    });
    if (f !== 'category') show(el.catInline, false);
    paintSum();
  }
  function openRow(f) {
    setRow(f);
    if (f && f !== 'edit') fieldEl[f].scrollIntoView({ block: 'nearest' });
  }
  function picked(f) {                       // chosen: close it, and go on to the next one that needs a choice
    if (!S.sum) return;
    show(el.bNotice, false);
    var next = amountNumber() > 0 ? firstUnsure() : 'edit';
    openRow(next);
    if (next === 'edit') el.amount.focus(); else rowBtn[next || f].focus({ preventScroll: true });
  }
  function accountsByUse() {
    var order = (S.data.last_methods || []).map(function (r) { return r.account_id; });
    function place(a) { var i = order.indexOf(a.id); return i < 0 ? order.length : i; }
    return S.data.accounts.slice().sort(function (a, b) { return place(a) - place(b); });
  }
  function drawPills(f, sel, choices, current, moreText) {
    var box = fieldEl[f].querySelector('[data-pills]');
    box.textContent = '';
    var at = choices.map(function (c) { return c.value; }).indexOf(current);
    var shown = choices.slice(0, PILLS);
    if (at >= PILLS) shown = [choices[at]].concat(choices.slice(0, PILLS - 1));      // what is chosen is always among them
    function pill(text, onClick, on) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'tmr-flow-cat' + (on ? ' active' : ''); b.textContent = text;
      if (on !== undefined) b.setAttribute('aria-pressed', String(on));
      b.addEventListener('click', onClick);
      box.appendChild(b);
    }
    shown.forEach(function (c) {
      pill(c.text, function () { sel.value = c.value; refreshSelect(sel); sel.dispatchEvent(new Event('change', { bubbles: true })); },
           c.value === current && !unsure(f));
    });
    if (moreText) pill(moreText + '…', function () {
      fieldEl[f].classList.add('is-more');
      setTimeout(function () {
        ctl(sel).click();
        var list = fieldEl[f].querySelector('.searchable-select-dropdown');
        if (list) list.scrollIntoView({ block: 'nearest' });       // in the sheet it could open below the screen
      }, 0);       // (after this click has gone past the list's own "click outside closes")
    });
  }
  function offerFirstAccount() {             // nothing to pay from yet
    var link = document.createElement('a');
    link.className = 'tmr-flow-cat text-decoration-none'; link.href = URLS.account; link.textContent = t('addAccount');
    fieldEl.account.querySelector('[data-pills]').appendChild(link);
  }
  function paintSum() {
    var waiting = S.sum && (!(amountNumber() > 0) || !!firstUnsure());
    [el.add, el.addAnother].forEach(function (b) {
      b.classList.toggle('is-waiting', waiting);
      if (waiting) b.setAttribute('aria-disabled', 'true'); else b.removeAttribute('aria-disabled');
    });
    if (!S.sum || !S.data) return;
    var editing = S.row === 'edit', words = S.v.description.trim();
    var amount = S.v.amount && S.v.amount.indexOf('.') >= 0 ? amountNumber().toFixed(2) : S.v.amount;      // 1,234.50, not 1,234.5
    el.sumAmount.textContent = S.v.currency + (formatAmount(amount, S.v.currency) || '0');
    el.sumEdit.textContent = t(editing ? 'done' : 'edit');
    el.sumEdit.setAttribute('aria-label', el.sumEdit.textContent + ': ' + t('fAmount'));
    el.sumEdit.setAttribute('aria-expanded', String(editing));
    el.grid.classList.toggle('is-editing', editing);

    var account = S.data.accounts.filter(function (a) { return a.id === S.v.accountId; })[0];
    var kind = dateKind(S.v.date);
    var pay = el.payGroup.querySelector('input:checked');
    var values = {
      description: words || t('noDescription'),
      category: S.v.category, account: account ? account.name : '', payment: pay ? pay.closest('label').textContent.trim() : '',
      date: (kind === 'custom' ? '' : t(kind) + ', ') + fmtDate(S.v.date)
    };
    ROWS.forEach(function (f) {
      var node = rowBtn[f].querySelector('[data-value]'), ask = unsure(f);
      node.classList.toggle('is-unsure', ask);
      node.classList.toggle('is-empty', f === 'description' && !words);
      node.textContent = '';
      if (ask) {
        var warn = document.createElement('i');
        warn.className = 'bi bi-exclamation-circle-fill'; warn.setAttribute('aria-hidden', 'true');
        node.appendChild(warn);
        node.appendChild(document.createTextNode(' ' + t('chooseOne')));
        return;
      }
      node.textContent = values[f];
      if (S.tag[f] === 'lastused') {
        var small = document.createElement('small');
        small.textContent = t('tagLastUsed');
        node.appendChild(small);
      }
    });

    var names = [];
    (S.tag.category === 'check' && S.v.category ? [S.v.category] : [])       // the app's best guess first
      .concat(S.data.frequent_categories || [], S.data.categories)
      .forEach(function (c) { if (names.indexOf(c) < 0) names.push(c); });
    drawPills('category', el.category, names.map(function (c) { return { value: c, text: c }; }), S.v.category, t('more'));
    drawPills('account', el.account, accountsByUse().map(function (a) { return { value: String(a.id), text: a.name }; }),
              String(S.v.accountId), S.data.accounts.length > PILLS ? t('allAccounts') : '');
    if (!S.data.accounts.length) offerFirstAccount();
  }
  ROWS.forEach(function (f) { rowBtn[f].addEventListener('click', function () { openRow(S.row === f ? null : f); if (S.row === 'description') el.description.focus(); }); });
  el.sumEdit.addEventListener('click', function () {
    if (S.row === 'edit') { picked('description'); if (S.row === null) el.sumEdit.focus(); return; }
    openRow('edit'); el.amount.focus();
  });

  // ── Defaults & reset ──────────────────────────────────────────────────────
  // With only one category to pick from, it is the category (nothing to decide)
  function onlyCategory() {
    return S.data && S.data.categories.length === 1 ? S.data.categories[0] : '';
  }
  function applyDefaults(onlyDefaults) {
    var d = S.data;
    function maybe(f, fn) { if (!onlyDefaults || !S.origin[f] || S.origin[f] === 'default') fn(); }
    maybe('currency', function () { S.v.currency = d ? d.default_currency : S.v.currency; S.origin.currency = 'default'; });
    maybe('date', function () {
      S.v.date = S.stickyDate || todayISO();
      S.origin.date = 'default';
      S.tag.date = S.stickyDate ? null : 'today';
    });
    maybe('account', function () {
      if (!d) return;
      S.v.accountId = d.default_account_id || '';
      S.origin.account = 'default';
      S.tag.account = d.default_account_source === 'last_used' ? 'lastused' : null;
    });
    maybe('category', function () {
      var only = onlyCategory();
      if (!only) return;
      S.v.category = only; S.origin.category = 'default'; S.tag.category = null;
    });
    maybe('payment', function () {
      if (!d) return;
      S.v.payment = d.default_payment_method || 'Cash';
      S.origin.payment = 'default';
      S.tag.payment = null;
    });
    matchPayment();
  }

  // ── Account and payment method go together ────────────────────────────────
  // A cash wallet pays in cash and a credit card by card (or UPI, for a card linked to it); a credit card payment does not
  // come out of a bank account. Whichever of the two the person was clearer about stays, and the other follows it.
  var BANKS = ['SAVINGS_ACCOUNT', 'SALARY_ACCOUNT', 'CURRENT_ACCOUNT', 'DIGITAL_WALLET'];
  var RANK = { user: 3, typed: 2, parser: 1, usual: 1 };
  function accountType(id) {
    var a = S.data && S.data.accounts.filter(function (x) { return x.id === id; })[0];
    return a ? a.type : '';
  }
  function usualFor(type, method) {          // what one would expect
    if (type === 'CASH_WALLET') return method === 'Cash';
    if (type === 'CREDIT_CARD') return method === 'Credit Card';
    return BANKS.indexOf(type) < 0 || ['UPI', 'Debit Card', 'NetBanking'].indexOf(method) >= 0;
  }
  function possibleFor(type, method) {       // what can be: cash is often noted against a bank account when there is no wallet
    if (type === 'CREDIT_CARD' && method === 'UPI') return true;
    if (BANKS.indexOf(type) >= 0 && method === 'Cash') return true;
    return usualFor(type, method);
  }
  function methodFor(id) {
    var type = accountType(id);
    var last = (S.data.last_methods || []).filter(function (r) { return r.account_id === id; })[0];
    if (last && possibleFor(type, last.payment_method)) return last.payment_method;
    if (type === 'CASH_WALLET') return 'Cash';
    if (type === 'CREDIT_CARD') return 'Credit Card';
    return S.v.currency === '₹' ? 'UPI' : 'Debit Card';
  }
  function accountFor(method) {              // the one used most recently, else the first in the money being spent
    var type = { Cash: ['CASH_WALLET'], 'Credit Card': ['CREDIT_CARD'] }[method] || BANKS;
    var fits = S.data.accounts.filter(function (a) { return type.indexOf(a.type) >= 0; });
    var order = (S.data.last_methods || []).map(function (r) { return r.account_id; });
    function place(a) {
      var i = order.indexOf(a.id);
      return (a.currency === S.v.currency ? 0 : 1000) + (i < 0 ? 500 : i);
    }
    fits.sort(function (a, b) { return place(a) - place(b); });
    if (!fits[0]) return null;
    // which of several it was is a guess: say so, or ask when none of them has been used
    var guess = fits.length < 2 ? null : (order.indexOf(fits[0].id) >= 0 ? 'lastused' : 'check');
    return { id: fits[0].id, name: fits[0].name, guess: guess };
  }
  function matchPayment(changed) {
    if (!S.data || !S.v.accountId || !S.v.payment) return;
    var type = accountType(S.v.accountId);
    var account = RANK[S.origin.account] || 0, payment = RANK[S.origin.payment] || 0;
    if (payment > account) {
      if (usualFor(type, S.v.payment) || (type === 'CREDIT_CARD' && S.v.payment === 'UPI')) return;
      var other = accountFor(S.v.payment);
      if (!other) return;
      S.v.accountId = other.id;
      S.tag.account = other.guess === 'check' && payment !== RANK.typed ? null : other.guess;
      if (changed === 'payment') live(t('fAccount') + ': ' + other.name);
      return;
    }
    if (account === payment && possibleFor(type, S.v.payment)) return;
    if (account > payment && usualFor(type, S.v.payment)) return;
    if (account === payment && account === 2) { S.tag.payment = 'check'; return; }      // both were typed: ask
    if (account === payment && account === 3 && changed !== 'account') return;           // both were chosen
    S.v.payment = methodFor(S.v.accountId); S.origin.payment = 'default'; S.tag.payment = null;
    if (changed === 'account') live(t('fPayment') + ': ' + S.v.payment);
  }

  // Fetch balances and "Your usual" again (after an Undo). What they have typed or chosen is left as it is.
  function reload() {
    return fetch(URLS.data, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) { if (!r.ok) throw new Error('data ' + r.status); return r.json(); })
      .then(function (j) { S.data = j.data; populateSelects(); applyDefaults(true); renderUsual(); paint(); })
      .catch(function () { /* the old figures stay until the page is loaded again */ });
  }

  function resetCard(keepDate) {
    S.v = { amount: '', currency: S.data ? S.data.default_currency : '₹', date: '', description: '', category: '', accountId: '', payment: 'Cash' };
    S.origin = {}; S.tag = {}; S.edited = {}; S.usedParse = false; S.said = null;
    S.key = uuid(); S.saving = false; S.parseSeq++;
    if (!keepDate) S.stickyDate = null;
    applyDefaults(false);
    el.quick.value = '';
    hideMessages();
    S.view = 'A'; setSum(false);
    show(el.quickBlock, true); show(el.stateA, true); show(el.stateB, false); show(el.foot, false);
    setBusy(false);
    renderUsual();
    paint();
  }

  function hideMessages() {
    show(el.bNotice, false); show(el.bError, false);
    show(el.voiceMsg, false); show(el.catInline, false);
    [el.amountMsg, el.categoryMsg, el.accountMsg, el.payMsg].forEach(function (n) { if (n) { n.hidden = true; n.textContent = ''; } });
    Object.keys(fieldEl).forEach(function (f) { fieldEl[f].classList.remove('is-invalid'); });
  }

  function updateDateNote() {
    var sticky = S.stickyDate && S.stickyDate !== todayISO();
    show(el.dateNote, !!sticky && S.view === 'A');
    if (sticky) {
      var k = dateKind(S.stickyDate);
      el.dateNoteText.textContent = t('dateNote', { date: k === 'yesterday' ? t('yesterday') : k === 'today' ? t('today') : fmtDate(S.stickyDate) });
    }
  }

  // ── Data ──────────────────────────────────────────────────────────────────
  function ensureData() {
    if (S.data) return Promise.resolve(S.data);
    if (S.loading) return S.loading;
    S.loading = fetch(URLS.data, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) { if (!r.ok) throw new Error('data ' + r.status); return r.json(); })
      .then(function (j) {
        S.data = j.data;
        S.loading = null;
        populateSelects();
        applyDefaults(true);
        renderUsual();
        paint();
        show(el.voiceMsg, false);
        return S.data;
      })
      .catch(function (err) { S.loading = null; throw err; });
    return S.loading;
  }
  function showLoadError() {
    showError(t('loadFailed'), [{ label: t('retry'), onClick: function () {
      show(el.bError, false);
      ensureData().catch(showLoadError);
    } }]);
  }

  // ── "Your usual" chips ────────────────────────────────────────────────────
  function renderUsual() {
    el.usual.textContent = '';
    var chips = [];
    ((S.data && S.data.usuals) || []).forEach(function (u) { chips.push({ label: u.label, usual: u }); });
    ['ex1', 'ex2', 'ex3', 'ex4'].forEach(function (k) {
      if (chips.length < 4 && !chips.some(function (c) { return c.label === t(k); })) chips.push({ label: t(k) });
    });
    chips.slice(0, 4).forEach(function (c) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'tmr-uchip';
      var u = c.usual;
      var icon = 'bi-lightning-charge';
      if (u) {
        var named = S.data && S.data.category_icons && S.data.category_icons[u.category];
        icon = /^bi-[a-z0-9-]+$/.test(named || '') ? named : 'bi-tag';
      }
      var ic = document.createElement('span');
      ic.className = 'tmr-uchip__icon';
      ic.innerHTML = '<i class="bi ' + icon + '" aria-hidden="true"></i>';
      b.appendChild(ic);
      var name = document.createElement('span');
      name.className = 'tmr-uchip__name';
      name.textContent = u ? (u.name || u.description) : c.label;
      b.appendChild(name);
      if (u && u.recurring) {
        var tag = document.createElement('span');
        tag.className = 'tmr-uchip__tag';
        tag.innerHTML = '<i class="bi bi-arrow-repeat" aria-hidden="true"></i>';
        tag.appendChild(document.createTextNode(t('tagRecurring')));
        b.appendChild(tag);
      }
      if (u) {
        var amt = document.createElement('span');
        amt.className = 'tmr-uchip__amount';
        var n = parseFloat(u.amount);
        var shown;
        try { shown = n.toLocaleString('en-IN', { maximumFractionDigits: 2 }); } catch (e) { shown = String(n); }
        amt.textContent = (u.currency || '') + shown;
        b.appendChild(amt);
        b.setAttribute('aria-label', (u.name || u.description) + ' ' + amt.textContent);
      }
      b.addEventListener('click', function () {
        if (c.usual) fillFromUsual(c); else { el.quick.value = c.label; parse(); }
      });
      el.usual.appendChild(b);
    });
  }
  function fillFromUsual(c) {
    var u = c.usual;
    ensureData().catch(function () {}).then(function () {
      el.quick.value = c.label;
      S.usedParse = true;
      S.v.amount = String(parseFloat(u.amount));
      S.v.currency = u.currency || S.v.currency;
      S.v.description = u.description;
      S.v.category = S.data && S.data.categories.indexOf(u.category) >= 0 ? u.category : onlyCategory();
      if (u.account_id && S.data && S.data.accounts.some(function (a) { return a.id === u.account_id; })) S.v.accountId = u.account_id;
      S.v.payment = u.payment_method || S.v.payment;
      S.v.date = S.stickyDate || todayISO();
      ['amount', 'currency', 'description', 'category', 'account', 'payment'].forEach(function (f) { S.origin[f] = 'usual'; S.tag[f] = null; });
      S.tag.date = S.stickyDate ? null : 'today';
      if (!S.v.category) S.tag.category = 'check';
      matchPayment();
      showB(true);
      paint();
      sendEvent('your_usual_chip_used', {});
      if (S.sum && firstUnsure()) picked(firstUnsure()); else el.add.focus();
    });
  }

  // ── View switching ────────────────────────────────────────────────────────
  function showB(sum) {
    S.view = 'B'; setSum(!!sum && !!S.data);
    show(el.stateA, false); show(el.stateB, true); show(el.foot, true);
    show(el.bHelp, S.usedParse && !S.sum);
    updateDateNote();
    if (!S.data) fillCategories();
  }
  function enterManual() {
    // The form's own Description replaces the quick box, so the same question is not asked twice.
    var typed = el.quick.value.trim();
    if (typed && !S.v.description) {
      // "swiggy dinner 450": the words become the description and the trailing number the amount
      var m = typed.match(/^(.*?)\s*[\u20B9$]?\s*(\d[\d,]*(?:\.\d+)?)\s*$/);
      if (m && m[1]) { S.v.description = m[1]; if (!S.v.amount) S.v.amount = m[2].replace(/,/g, ''); }
      else S.v.description = typed;
    }
    show(el.quickBlock, false);
    ensureData().then(function () {
      showB(); paint(); el.amount.focus();
    }).catch(function () {
      showB(); paint(); showLoadError(); el.amount.focus();
    });
  }

  // ── Parse ─────────────────────────────────────────────────────────────────
  function setGoBusy(on) { el.go.disabled = on; }
  function parse() {
    var text = el.quick.value.trim();
    if (!text) { el.quick.focus(); return; }
    var seq = ++S.parseSeq;
    setGoBusy(true);
    ensureData().catch(function () {}).then(function () {
      return fetch(URLS.parse, {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
        body: JSON.stringify({ text: text, default_account_id: S.data ? S.data.default_account_id : null })
      });
    }).then(function (r) {
      if (!r.ok) throw new Error('parse ' + r.status);
      return r.json();
    }).then(function (j) {
      if (seq !== S.parseSeq) return;
      if (!j.success || !j.data) throw new Error('parse empty');
      S.usedParse = true;
      showB(true);
      applyParse(j.data);
    }).catch(function () {
      if (seq !== S.parseSeq) return;
      showB(); paint();
      el.bNotice.textContent = t('parseFailed'); show(el.bNotice, true);
      if (!S.data) showLoadError();
      sendEvent('quick_add_parsed', { success: false, fields_filled: 0, check_count: 0 });
      el.amount.focus();
    }).then(function () { if (seq === S.parseSeq) setGoBusy(false); });
  }

  function editable(f) { return S.origin[f] !== 'user'; }

  // Read again after changing something by hand: whichever came last counts. Correcting the text leaves the person's own choices
  // alone, except for what the new text says differently from the one before ("food 100", then "food 400": it is 400).
  function forgetOlderEdits(r) {
    var said = {
      amount: r.amount, currency: r.currency_found && r.currency, date: r.date_found && r.date, description: r.description,
      category: r.category, account: r.account_id, payment: r.payment_method
    };
    var before = S.said, news = {};
    S.said = said;
    if (!before) return;
    Object.keys(said).forEach(function (f) { news[f] = !!said[f] && String(said[f]) !== String(before[f]); });
    if (news.account || news.payment) news.account = news.payment = true;        // (these two go together)
    Object.keys(news).forEach(function (f) { if (news[f] && S.origin[f] === 'user') S.origin[f] = 'default'; });
  }

  function applyParse(r) {
    var checks = r.check || [];
    var conf = r.confidence || {};
    show(el.bNotice, false);
    forgetOlderEdits(r);
    // Read afresh: what an earlier text said (or led to) about the account and the payment method no longer counts
    ['account', 'payment'].forEach(function (f) {
      if (!S.data || S.origin[f] === 'user' || S.origin[f] === 'usual') return;
      S.origin[f] = 'default';
      S.tag[f] = f === 'account' && S.data.default_account_source === 'last_used' ? 'lastused' : null;
      if (f === 'account') S.v.accountId = S.data.default_account_id || '';
      else S.v.payment = S.data.default_payment_method || 'Cash';
    });

    if (r.amount && editable('amount')) {
      S.v.amount = String(parseFloat(r.amount)); S.origin.amount = 'parser';
      S.tag.amount = checks.indexOf('amount') >= 0 ? 'check' : 'auto';
    } else if (!r.amount && editable('amount') && !S.v.amount) {
      S.tag.amount = 'check';
    }
    if (editable('currency')) {
      if (r.currency_found) { S.v.currency = r.currency; S.origin.currency = 'parser'; }
      else if (S.origin.currency === 'parser') { S.v.currency = S.data ? S.data.default_currency : '₹'; S.origin.currency = 'default'; }
    }
    if (editable('date')) {
      if (r.date_found) { S.v.date = r.date; S.origin.date = 'parser'; S.tag.date = 'auto'; }
      else if (S.origin.date === 'parser') { S.v.date = S.stickyDate || todayISO(); S.origin.date = 'default'; S.tag.date = S.stickyDate ? null : 'today'; }
    }
    if (editable('description')) {
      S.v.description = r.description || ''; S.origin.description = 'parser'; S.tag.description = 'auto';
    }
    if (editable('category')) {
      if (r.category) {
        S.v.category = r.category; S.origin.category = 'parser';
        S.tag.category = checks.indexOf('category') >= 0 || conf.category === 'low' ? 'check' : 'auto';
      } else if (onlyCategory()) { S.v.category = onlyCategory(); S.origin.category = 'default'; S.tag.category = null; }
      else { S.v.category = ''; S.origin.category = 'parser'; S.tag.category = 'check'; }
    }
    if (editable('account')) {
      if (r.account_id) {
        S.v.accountId = r.account_id; S.origin.account = conf.account === 'high' ? 'typed' : 'parser';
        S.tag.account = checks.indexOf('account') >= 0 ? 'check' : 'auto';
      }
    }
    if (editable('payment')) {
      if (r.payment_method) {
        S.v.payment = r.payment_method; S.origin.payment = conf.payment_method === 'high' ? 'typed' : 'parser';
        S.tag.payment = checks.indexOf('payment_method') >= 0 ? 'check' : 'auto';
      } else if (r.payment_ambiguous) {
        S.v.payment = ''; S.origin.payment = 'parser'; S.tag.payment = 'check';
      }
    }
    matchPayment();
    paint();

    var filled = FIELDS.filter(function (f) { return S.origin[f] === 'parser' || S.origin[f] === 'typed'; }).length;
    var checked = FIELDS.filter(function (f) { return S.tag[f] === 'check'; });
    var names = { amount: 'fAmount', date: 'fDate', description: 'fDescription', category: 'fCategory', account: 'fAccount', payment: 'fPayment' };
    var msg = t('filled', { n: filled });
    if (checked.length) msg += ' ' + t('checkThese', { fields: checked.map(function (f) { return t(names[f]); }).join(', ') });
    live(msg);
    sendEvent('quick_add_parsed', { success: !!r.amount, fields_filled: filled, check_count: checked.length });

    var amountOk = r.amount && S.tag.amount !== 'check';
    if (!r.amount) {
      el.bNotice.textContent = t('noAmount'); show(el.bNotice, true);
      if (S.sum) openRow('edit');
      el.amount.focus();
    } else if (amountOk) {
      if (S.sum && firstUnsure()) picked(firstUnsure()); else el.add.focus();
    } else {
      if (S.sum) {
        openRow('edit');
        el.bNotice.textContent = t('checkThese', { fields: t('fAmount') }); show(el.bNotice, true);
      }
      el.amount.focus();
    }
  }

  // ── User edits ────────────────────────────────────────────────────────────
  function userEdit(f) {
    S.origin[f] = 'user';
    S.tag[f] = null;
    var wrap = fieldEl[f];
    if (wrap) { wrap.classList.remove('is-invalid'); }
    paintTag(f);
    paintSum();
    var name = EVENT_FIELD[f];
    if (!S.edited[name]) { S.edited[name] = true; sendEvent('expense_field_edited', { field: name }); }
  }

  el.amount.addEventListener('input', function () {
    var caret = el.amount.selectionStart || 0;
    var sig = 0;
    for (var i = 0; i < caret; i++) if (/[0-9.]/.test(el.amount.value[i])) sig++;
    S.v.amount = sanitizeAmount(el.amount.value);
    var formatted = formatAmount(S.v.amount, S.v.currency);
    el.amount.value = formatted;
    var pos = 0, seen = 0;
    while (pos < formatted.length && seen < sig) { if (/[0-9.]/.test(formatted[pos])) seen++; pos++; }
    try { el.amount.setSelectionRange(pos, pos); } catch (e) { /* not supported */ }
    userEdit('amount');
    if (S.sum) show(el.bNotice, false);
    el.amountMsg.hidden = true;
    updateCapitalHint();
  });
  el.capLink.addEventListener('click', function () { el.capLink.href = capitalUrl(); });   // whatever changed since the hint was drawn
  el.currency.addEventListener('change', function () {
    S.v.currency = el.currency.value;
    el.amount.value = formatAmount(S.v.amount, S.v.currency);
    userEdit('currency');
    updateCapitalHint();
  });
  el.description.addEventListener('input', function () { S.v.description = el.description.value; userEdit('description'); if (!el.capHint.hidden) el.capLink.href = capitalUrl(); });
  el.account.addEventListener('change', function () { S.v.accountId = el.account.value ? +el.account.value : ''; userEdit('account'); if (!el.capHint.hidden) el.capLink.href = capitalUrl(); el.accountMsg.hidden = true; fieldEl.account.classList.remove('is-invalid'); matchPayment('account'); paint(); picked('account'); });
  el.payGroup.addEventListener('change', function (e) {
    if (e.target.name !== 'tmr-pay') return;
    S.v.payment = e.target.value; userEdit('payment'); el.payMsg.hidden = true;
    matchPayment('payment'); paint();
    if (byPointer) picked('payment');
  });
  el.dateGroup.addEventListener('change', function (e) {
    if (e.target.name !== 'tmr-date') return;
    if (e.target.value === 'custom') {
      // The radio only becomes the choice once a date is picked.
      paintDate(); openPicker(); return;
    }
    S.v.date = e.target.value === 'today' ? todayISO() : addDays(todayISO(), -1);
    paintDate(); userEdit('date');
    if (byPointer) picked('date');
  });
  function openPicker() {
    try { if (el.dateInput.showPicker) { el.dateInput.showPicker(); return; } } catch (e) { /* needs a gesture */ }
    el.dateInput.focus();
  }
  el.dateInput.addEventListener('click', openPicker);
  el.dateInput.addEventListener('change', function () {
    if (!validISO(el.dateInput.value)) return;
    S.v.date = el.dateInput.value;
    paintDate(); userEdit('date'); picked('date');
  });
  el.dateCustom.addEventListener('keydown', function (e) {
    if (e.key === ' ' && dateKind(S.v.date) !== 'custom') { e.preventDefault(); openPicker(); }
  });

  // Category select, including "+ Create category"
  el.category.addEventListener('change', function () {
    if (el.category.value === '__create__') {
      // The dropdown component writes its label after this handler, so reset the value just after it.
      setTimeout(function () { el.category.value = S.v.category || ''; refreshSelect(el.category); }, 0);
      el.catMsg.hidden = true; el.catName.value = '';
      show(el.catInline, true); el.catName.focus();
      return;
    }
    S.v.category = el.category.value; userEdit('category'); el.categoryMsg.hidden = true;
    picked('category');
  });
  function closeCatInline() { show(el.catInline, false); ctl(el.category).focus(); }
  el.catCancel.addEventListener('click', closeCatInline);
  el.catName.addEventListener('keydown', function (e) {
    if (e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); el.catSave.click(); }
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeCatInline(); }
  });
  el.catSave.addEventListener('click', function () {
    var name = el.catName.value.trim();
    if (!name) { el.catMsg.textContent = t('categoryEmpty'); el.catMsg.hidden = false; el.catName.focus(); return; }
    el.catSave.disabled = true;
    fetch(URLS.category, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
      body: JSON.stringify({ name: name })
    }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (res) {
        if (!res.j.success) throw new Error(res.j.error || t('categoryFailed'));
        if (S.data && S.data.categories.indexOf(res.j.name) < 0) {
          S.data.categories.push(res.j.name);
          S.data.categories.sort(function (a, b) { return a.toLowerCase() < b.toLowerCase() ? -1 : 1; });
        }
        fillCategories();
        S.v.category = res.j.name; userEdit('category'); paint();
        show(el.catInline, false);
        if (S.sum) picked('category'); else ctl(el.category).focus();
      })
      .catch(function (err) { el.catMsg.textContent = err.message || t('categoryFailed'); el.catMsg.hidden = false; })
      .then(function () { el.catSave.disabled = false; });
  });

  // ── Validation & save ─────────────────────────────────────────────────────
  function fieldMsg(f, node, text) {
    fieldEl[f].classList.add('is-invalid');
    node.textContent = text; node.hidden = false;
  }
  function reveal(f) {                       // the summary: open the line that needs an answer
    openRow(f === 'amount' ? 'edit' : f);
    return f === 'amount' ? el.amount : rowBtn[f];
  }
  function validate() {
    var first = null, firstField = '';
    function bad(f, node, text, control) { fieldMsg(f, node, text); if (!first) { first = control; firstField = f; } }
    Object.keys(fieldEl).forEach(function (f) { fieldEl[f].classList.remove('is-invalid'); });
    [el.amountMsg, el.categoryMsg, el.accountMsg, el.payMsg].forEach(function (n) { n.hidden = true; });
    if (!(amountNumber() > 0)) bad('amount', el.amountMsg, t('errAmount'), el.amount);
    if (!validISO(S.v.date)) bad('date', el.dateMsg, t('errDate'), el.dateGroup.querySelector('input'));
    if (!S.v.category || (S.sum && unsure('category'))) bad('category', el.categoryMsg, t('errCategory'), ctl(el.category));
    if (!S.v.accountId || (S.sum && unsure('account'))) bad('account', el.accountMsg, t('errAccount'), ctl(el.account));
    if (!S.v.payment || (S.sum && unsure('payment'))) bad('payment', el.payMsg, t('errPayment'), el.payGroup.querySelector('input'));
    if (first && S.sum) first = reveal(firstField);
    return first;
  }
  function setBusy(on) {
    S.saving = on;
    [el.add, el.addAnother, el.cancel].forEach(function (b) { b.disabled = on; });
    if (on) {
      el.add.textContent = '';
      var spin = document.createElement('span');
      spin.className = 'spinner-border spinner-border-sm me-2';
      spin.setAttribute('aria-hidden', 'true');
      el.add.appendChild(spin);
      el.add.appendChild(document.createTextNode(t('adding')));
    } else {
      el.add.innerHTML = addHtml;
    }
  }

  function attemptAdd(another) {
    if (S.saving) return;
    if (S.view === 'A') {
      if (el.quick.value.trim()) parse(); else enterManual();
      return;
    }
    var bad = validate();
    if (bad) { bad.focus(); return; }
    save(another);
  }

  function showError(text, actions) {
    el.bErrorText.textContent = text;
    el.bErrorActions.textContent = '';
    (actions || []).forEach(function (a) {
      var n = document.createElement(a.href ? 'a' : 'button');
      n.className = a.href ? 'tmr-linkbtn tmr-linkbtn--small' : 'btn-action-outline tmr-btn';
      n.textContent = a.label;
      if (a.href) n.href = a.href; else { n.type = 'button'; n.addEventListener('click', a.onClick); }
      el.bErrorActions.appendChild(n);
    });
    show(el.bError, true);
    live(text);
  }

  function save(another) {
    if (S.saving) return;
    S.lastAnother = another;
    show(el.bError, false);
    setBusy(true);
    var body = {
      key: S.key, amount: S.v.amount, currency: S.v.currency, date: S.v.date,
      description: S.v.description.trim(), category: S.v.category,
      account_id: S.v.accountId, payment_method: S.v.payment,
      meta: {
        mode: S.usedParse ? 'quick' : 'manual', edited: Object.keys(S.edited),
        add_another: !!another, duration_ms: Date.now() - S.openedAt
      }
    };
    // In the drawer the form can be closed, or opened afresh, before the answer comes: then the page has to say it failed
    function unseen(reason) {
      if (!drawer || (S.key === body.key && drawer.isShown())) return false;
      drawer.onFailed(reason);
      return true;
    }
    fetch(URLS.save, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
      body: JSON.stringify(body)
    }).then(function (r) { return r.json().then(function (j) { return { status: r.status, j: j }; }); })
      .then(function (res) {
        // Leaving the page after a plain Add: stay busy until the browser has gone, or the button
        // would look idle for the seconds the next page takes to load.
        var leaving = res.j && res.j.success && !another;
        if (!leaving) setBusy(false);
        if (res.j && res.j.success) return onSaved(res.j, another);
        var j = res.j || {};
        if (unseen(j.code === 'limit' ? j.error : null)) return;
        if (j.code === 'limit') {
          showError(j.error, [{ label: t('upgrade'), href: j.upgrade_url || URLS.pricing }]);
          el.add.focus();
        } else {
          var fe = j.field_errors || {};
          if (fe.amount) fieldMsg('amount', el.amountMsg, t('errAmount'));
          if (fe.category) fieldMsg('category', el.categoryMsg, t('errCategory'));
          if (fe.date) fieldMsg('date', el.dateMsg, t('errDate'));
          if (fe.account) fieldMsg('account', el.accountMsg, t('errAccount'));
          var wrong = ['amount'].concat(ROWS).filter(function (f) { return fe[f]; })[0];
          var at = S.sum && wrong ? reveal(wrong) : el.add;
          showError(fe.account ? t('errAccount') : (j.error || t('saveFailed')), []);
          at.focus();
        }
      })
      .catch(function () {
        if (unseen(null)) { if (S.key === body.key) setBusy(false); return; }
        setBusy(false);
        showError(t('saveFailed'), [{ label: t('retry'), onClick: function () { save(S.lastAnother); } }]);
        el.add.focus();
      });
  }

  function onSaved(j, another) {
    if (S.data && j.account_id && j.account_label) {
      S.data.accounts.forEach(function (a) { if (a.id === j.account_id) a.label = j.account_label; });
      populateSelects();
      S.data.default_account_id = j.account_id; S.data.default_account_source = 'last_used';
      S.data.default_payment_method = S.v.payment || S.data.default_payment_method;
      S.data.last_methods = [{ account_id: j.account_id, payment_method: S.v.payment }].concat(
        (S.data.last_methods || []).filter(function (r) { return r.account_id !== j.account_id; }));
      S.data.usuals = [];  // refreshed on the next page load
    }
    var parts = [j.expense.amount_display, j.expense.category];
    if (j.expense.account) parts.push(j.expense.account);
    var toast = { summary: parts.join(' · '), undoUrl: j.undo_url, editUrl: j.edit_url };
    if (another) {
      S.stickyDate = S.v.date !== todayISO() ? S.v.date : null;
      resetCard(true);
      if (drawer) { drawer.onSaved(j, toast, true); return; }
      showToast(toast, TOAST_MS);
      el.quick.focus();
    } else if (drawer) {
      drawer.onSaved(j, toast, false);
    } else {
      finish(toast);
    }
  }

  // Done: remember the toast for the next page and go back to where the user came from.
  function finish(toast) {
    try { sessionStorage.setItem(TOAST_KEY, JSON.stringify({ toast: toast, until: Date.now() + TOAST_MS })); } catch (e) { /* private mode */ }
    leave();
  }

  // ── Page lifecycle ────────────────────────────────────────────────────────
  // New Expense is an ordinary page: Cancel / Close / a finished add go back to where the user came from.
  function leave() { if (drawer) drawer.onLeave(); else window.location.assign(S.nextUrl); }
  // Coming back with the browser's Back button restores this page as it was left: undo the busy state.
  window.addEventListener('pageshow', function (e) { if (e.persisted && S.saving) setBusy(false); });


  root.querySelectorAll('[data-cancel]').forEach(function (b) { b.addEventListener('click', function () { if (!S.saving) leave(); }); });
  el.go.addEventListener('click', parse);
  el.manual.addEventListener('click', enterManual);
  el.add.addEventListener('click', function () { attemptAdd(false); });
  el.addAnother.addEventListener('click', function () { attemptAdd(true); });
  el.dateNoteReset.addEventListener('click', function () {
    S.stickyDate = null; applyDefaults(true); paint(); el.quick.focus();
  });

  // ── Keyboard ──────────────────────────────────────────────────────────────
  function focusTargets() {
    return [
      el.amount,
      el.dateGroup.querySelector('input:checked') || el.dateGroup.querySelector('input'),
      el.description, ctl(el.category), ctl(el.account),
      el.payGroup.querySelector('input:checked') || el.payGroup.querySelector('input')
    ];
  }
  function seqIndex(target) {
    if (target === el.amount) return 0;
    if (el.dateGroup.contains(target) && target.type === 'radio') return 1;
    if (target === el.description) return 2;
    if (target === ctl(el.category)) return 3;
    if (target === ctl(el.account)) return 4;
    if (el.payGroup.contains(target) && target.type === 'radio') return 5;
    return -1;
  }
  el.quick.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.isComposing && !e.ctrlKey && !e.metaKey) { e.preventDefault(); parse(); }
  });
  el.stateB.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' || e.isComposing || e.ctrlKey || e.metaKey || e.shiftKey) return;
    var i = seqIndex(e.target);
    if (i < 0) return;
    if (S.sum) {                             // done with this one; in a list of choices Enter means "this one"
      if (FIELDS[i] === 'category' || FIELDS[i] === 'account') return;
      e.preventDefault();
      picked(FIELDS[i] === 'amount' ? 'description' : FIELDS[i]);
      return;
    }
    e.preventDefault();
    if (i === FIELDS.length - 1) attemptAdd(false);
    else focusTargets()[i + 1].focus();
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && root.getClientRects().length) {   // (not while the drawer is closed)
      e.preventDefault(); attemptAdd(false);
    }
  });

  // ── Voice ─────────────────────────────────────────────────────────────────
  var rec = null;
  // Looked up at tap time (as the old form did): iOS web apps don't always expose it at page load.
  function speechCtor() { return window.SpeechRecognition || window.webkitSpeechRecognition; }

  function stopListening() {
    el.mic.classList.remove('is-listening'); el.mic.setAttribute('aria-pressed', 'false');
    if (rec) { try { rec.onresult = rec.onerror = rec.onend = null; rec.abort(); } catch (e) { /* noop */ } rec = null; }
  }
  el.mic.addEventListener('click', function () {
    var SR = speechCtor();
    if (!SR) {
      // No Web Speech API in this view: the keyboard's own dictation still works.
      el.voiceMsg.textContent = t('micUnsupported'); show(el.voiceMsg, true); el.quick.focus();
      return;
    }
    if (rec) { stopListening(); return; }
    show(el.voiceMsg, false);
    try {
      rec = new SR();
      rec.lang = { hi: 'hi-IN', mr: 'mr-IN' }[LANG] || 'en-IN';
      rec.continuous = false; rec.interimResults = false;
      rec.onresult = function (ev) {
        var text = ev.results && ev.results[0] && ev.results[0][0] ? ev.results[0][0].transcript : '';
        stopListening();
        if (!text) return;
        el.quick.value = text;
        sendEvent('voice_used', { lang: LANG });
        parse();
      };
      rec.onerror = function (ev) {
        stopListening();
        if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') {
          el.voiceMsg.textContent = t('micBlocked'); show(el.voiceMsg, true);
        }
      };
      rec.onend = stopListening;
      el.mic.classList.add('is-listening'); el.mic.setAttribute('aria-pressed', 'true');
      live(t('listening'));
      rec.start();                          // must stay inside the click handler (user gesture)
    } catch (e) { stopListening(); }
  });

  // ── Paste ─────────────────────────────────────────────────────────────────
  // Reads the clipboard only when the button is tapped (the browser asks first where it must). Shown only where the
  // browser can read it: Firefox cannot, and an app view may not.
  if (el.paste && window.isSecureContext && navigator.clipboard && navigator.clipboard.readText) {
    el.paste.hidden = false;
    el.paste.addEventListener('click', function () {
      show(el.voiceMsg, false);
      navigator.clipboard.readText().then(function (raw) {
        var text = cleanLine(raw);
        if (!text) { el.voiceMsg.textContent = t('pasteEmpty'); show(el.voiceMsg, true); el.quick.focus(); return; }
        el.quick.value = text;
        sendEvent('paste_used', {});
        parse();
      }).catch(function () {
        el.voiceMsg.textContent = t('pasteBlocked'); show(el.voiceMsg, true); el.quick.focus();
      });
    });
  }

  // One short line, as the box takes: a copied message can run to several lines.
  function cleanLine(raw) { return String(raw || '').replace(/\s+/g, ' ').trim().slice(0, 300); }

  // ── Analytics (allow-listed on the server; never amounts, text or names) ─
  function sendEvent(name, props) {
    try {
      fetch(URLS.event, {
        method: 'POST', credentials: 'same-origin', keepalive: true,
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
        body: JSON.stringify({ event: name, props: props || {} })
      }).catch(function () { /* analytics must never break entry */ });
    } catch (e) { /* noop */ }
  }

  // ── Start ─────────────────────────────────────────────────────────────────
  /* `day` (a blank day): start on it, as if it were the last date used. Used by the drawer each time it opens the form. */
  function start(entry, day) {
    S.entry = entry;
    S.openedAt = Date.now();
    resetCard(false);
    if (validISO(day) && day <= todayISO()) { S.stickyDate = day; applyDefaults(true); paint(); }
    ensureData().catch(function () { showLoadError(); });
    sendEvent('expense_form_opened', { entry: S.entry });
  }
  if (drawer) {
    window.TMRComposer = {
      start: function (opts) { Object.assign(drawer, opts); start(opts.entry, opts.day); },
      focus: function () { el.quick.focus(); },
      reload: reload
    };
    return;
  }
  S.nextUrl = root.dataset.next || '/expenses/';
  hooks.nextUrl = function () { return S.nextUrl; };
  hooks.afterUndo = function (j) {
    if (S.data && j.account_id && j.account_label) {
      S.data.accounts.forEach(function (a) { if (a.id === j.account_id) a.label = j.account_label; });
      populateSelects(); paint();
    }
  };
  var prefill = cleanLine(root.dataset.prefill);
  // ?date=2026-12-21: a blank day on the Calendar
  start({ pwa: 'pwa_shortcut', share: 'share_target' }[root.dataset.entry] || (prefill ? 'prefill_link' : 'deep_link'),
        new URLSearchParams(window.location.search).get('date'));
  el.quick.focus();
  // "Add again" on a transaction (?again=<expense>): the same details with today's date, to be checked and added
  var again = document.getElementById('tmr-c-again');
  if (again) {
    var past = JSON.parse(again.textContent);
    fillFromUsual({ label: past.description, usual: past });
    return;
  }
  if (prefill) {
    // Typed and read for them, never saved: they check the details and tap Add. The text is taken out of the
    // address so a refresh, or the back button, does not bring it back (and it stays out of the history).
    el.quick.value = prefill;
    try {
      var url = new URL(window.location.href);
      ['text', 'title', 'url'].forEach(function (k) { url.searchParams.delete(k); });
      window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash);
    } catch (e) { /* noop */ }
    parse();
  }
})();

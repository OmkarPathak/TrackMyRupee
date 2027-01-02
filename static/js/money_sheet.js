/* The Add income and Move Money sheets: type one line, check what was read, save. The same steps and looks as Add an expense.
 * Opened by day_drawer.js (links with data-money-sheet), which fetches the markup (templates/components/money_sheet.html) and this.
 * Endpoints: money-sheet-{data,parse,save,undo}. What the full forms can do and this cannot (linking a refund, splitting a move
 * between funds) is a link to them, with what was filled in.
 */
(function () {
  'use strict';

  var T = window.TMRToast, E = window.TMREntry;
  var box = document.getElementById('tmr-money-sheet');
  if (!T || !E || !box) return;

  var W = {}, LANG = (document.documentElement.lang || 'en').slice(0, 2).toLowerCase();
  var LOCALE = ({ hi: 'hi-IN', mr: 'mr-IN' }[LANG] || 'en-IN') + '-u-nu-latn';
  var PILLS = 5;
  box.querySelectorAll('[data-words] [data-k]').forEach(function (n) { W[n.dataset.k] = n.textContent; });
  function t(key, vars) {
    var s = W[key] != null ? W[key] : key;
    Object.keys(vars || {}).forEach(function (k) { s = s.split('{' + k + '}').join(vars[k]); });
    return s;
  }
  function show(node, on) { if (node) node.hidden = !on; }
  function send(url, body) {
    return fetch(url, {
      method: body ? 'POST' : 'GET', credentials: 'same-origin', redirect: 'manual', headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': T.CSRF },
      body: body ? JSON.stringify(body) : undefined
    });
  }
  function signed(value, currency) {
    var n = Math.round(value * 100) / 100, whole = Math.abs(n), text = whole === Math.floor(whole) ? String(whole) : whole.toFixed(2);
    return (n < 0 ? '-' : '') + currency + E.formatAmount(text, currency);
  }

  var open = null, closing = false;            // the form on show
  var changed = null;                          // the last toast: the page behind has to be drawn again when the sheet closes

  function Form(kind) {
    var root = box.querySelector('[data-kind="' + kind + '"]');
    var urls = { data: box.getAttribute('data-' + kind + '-url'), full: box.getAttribute('data-' + kind + '-form') };
    var income = kind === 'income';
    var ROWS = income ? ['description', 'source', 'account', 'date', 'repeats'] : ['from', 'to', 'date', 'description'];
    var MUST = income ? ['source', 'account', 'date'] : ['from', 'to', 'date'];
    function $(name) { return root.querySelector('[data-' + name + ']'); }
    var el = {
      line: $('line'), go: $('go'), notice: $('notice'), error: $('error'), amount: $('amount'), currency: $('currency'), add: $('add'), another: $('another'),
      grid: $('grid'), edit: $('sum-edit'), hint: $('hint'), live: $('live')
    };
    var fields = {}, rows = {};
    root.querySelectorAll('[data-field]').forEach(function (n) { fields[n.dataset.field] = n; rows[n.dataset.field] = n.querySelector('[data-row]'); });
    var addText = el.add.textContent;
    // v: the values. ask: the lines that need a choice. mine: chosen by hand. said: what the last text said. sure: the amount was accepted
    var S = { data: null, step: 'type', row: null, more: {}, v: {}, ask: {}, options: {}, mine: {}, said: null, key: '', saving: false, seq: 0, retry: null, added: [], error: null };

    function live(text) { el.live.textContent = ''; setTimeout(function () { el.live.textContent = text; }, 40); }
    function number() { return parseFloat(S.v.amount) || 0; }
    function account(id) { return S.data.accounts.filter(function (a) { return a.id === id; })[0]; }
    function today() { return S.data ? S.data.today : E.isoOf(new Date()); }
    function currency() { return income ? S.v.currency : ((account(S.v.from) || {}).currency || S.data.currency); }
    function shownAmount() { return currency() + (E.formatAmount(S.v.amount.indexOf('.') >= 0 ? number().toFixed(2) : S.v.amount, currency()) || '0'); }
    function unsure(f) { return MUST.indexOf(f) >= 0 && (!S.v[f] || !!S.ask[f]); }
    function firstUnsure() { return ROWS.filter(unsure)[0] || null; }

    // ── What it starts with ─────────────────────────────────────────────────
    function reset() {
      var d = S.data, start = d ? d.start : {};
      S.v = { amount: '', date: today(), description: '', currency: d ? d.currency : '₹', source: '', account: start.account || '', repeats: '', from: start.from || '', to: '' };
      S.ask = {}; S.options = {}; S.mine = {}; S.said = null; S.more = {}; S.row = null; S.key = E.uuid(); S.seq += 1;
      el.line.value = ''; el.go.disabled = false;
      note(''); fail(''); messages({}); step('type');
      if (d) paint();
      else day(today());
    }
    // `again`: also ask for the details of that entry ("Add again"), left in S.data.again
    function load(again) {
      return send(urls.data + (again ? '?again=' + encodeURIComponent(again) : '')).then(function (r) { if (!r.ok) throw new Error('money ' + r.status); return r.json(); }).then(function (j) {
        S.data = j.data;
        E.example(el.line, j.data.examples);
        if (el.currency && !el.currency.options.length) {
          j.data.currencies.forEach(function (c) { el.currency.add(new Option(c.text, c.value)); });
          if (window.initSearchableSelects) window.initSearchableSelects(root);
        }
        chips();
      });
    }
    function step(name) {
      S.step = name;
      root.querySelectorAll('[data-step]').forEach(function (n) { n.hidden = n.dataset.step !== name; });
    }
    function note(text) { el.notice.textContent = text; show(el.notice, !!text); }
    function fail(text, retry) {
      $('error-text').textContent = text; S.retry = retry || null;
      show(el.error, !!text); show($('retry').parentNode, !!retry);
      if (text) live(text);
    }
    function messages(errors) {
      Object.keys(fields).forEach(function (f) {
        var m = fields[f].querySelector('[data-msg]');
        m.textContent = errors[f] || ''; show(m, !!errors[f]);
        fields[f].classList.toggle('is-invalid', !!errors[f]);
      });
    }

    // ── Usual entries ───────────────────────────────────────────────────────
    function chips() {
      var list = $('usual'), d = S.data, few = !income && d.accounts.length < 2;
      list.textContent = '';
      function chip(icon, name, amount, onClick) {
        var b = document.createElement('button'), i = document.createElement('span'), n = document.createElement('span');
        b.type = 'button'; b.className = 'tmr-uchip'; i.className = 'tmr-uchip__icon'; n.className = 'tmr-uchip__name';
        i.innerHTML = '<i class="bi" aria-hidden="true"></i>'; i.firstChild.classList.add(icon); n.textContent = name;
        b.appendChild(i); b.appendChild(n);
        if (amount) { var a = document.createElement('span'); a.className = 'tmr-uchip__amount'; a.textContent = amount; b.appendChild(a); }
        b.addEventListener('click', onClick); list.appendChild(b);
      }
      d.usual.forEach(function (u) {
        if (income) {
          var source = d.sources.filter(function (s) { return s.value === u.source; })[0];
          chip(source ? source.icon : 'bi-wallet2', u.name, u.amount && u.currency + E.formatAmount(u.amount, u.currency), function () { usual(u, u.name); });
        } else chip('bi-arrow-left-right', t('pair', { from: u.from_name, to: u.to_name }), u.amount && (account(u.from) || {}).currency + E.formatAmount(u.amount, (account(u.from) || {}).currency), function () { usual(u, t('pair', { from: u.from_name, to: u.to_name })); });
      });
      if (income && !d.usual.length) ['ex1', 'ex2', 'ex3'].forEach(function (k) { chip('bi-lightning-charge', t(k), '', function () { el.line.value = t(k); read(); }); });
      E.usualHeading($('usual-box'), !income || !!d.usual.length);
      show($('usual-box'), !!list.children.length && !few);
      show($('few'), few); show($('help'), !few);
    }
    function usual(u, words) {
      S.seq += 1; el.line.value = ''; el.go.disabled = false; S.ask = {}; S.options = {}; S.mine = {}; S.said = null; note(''); fail(''); messages({});
      S.v.amount = u.amount ? String(parseFloat(u.amount)) : '';          // (none when it differs every time)
      if (income) {
        S.v.currency = u.currency; S.v.description = u.description; S.v.source = u.source;
        if (account(u.account_id)) S.v.account = u.account_id;
        S.mine.account = !!account(u.account_id);
      } else {
        // (an account that is no longer there has to be chosen)
        S.v.from = account(u.from) ? u.from : ''; S.v.to = account(u.to) ? u.to : ''; S.mine.from = !!S.v.from;
        if (u.description) S.v.description = u.description;
      }
      step('check'); live(words);
      if (number() > 0) { openRow(firstUnsure()); (S.row ? rows[S.row] : el.add).focus(); } else { openRow('amount'); el.amount.focus(); }
    }

    // ── Reading the line ────────────────────────────────────────────────────
    function read() {
      var text = el.line.value.trim();
      if (!text) { el.line.focus(); return; }
      var seq = S.seq += 1;
      reading(true); fail('');
      (S.data ? Promise.resolve() : load().then(reset).then(function () { el.line.value = text; seq = S.seq; reading(true); }))
        .then(function () { return send(urls.data + 'parse/', { text: text }); })
        .then(function (r) { if (!r.ok) throw new Error('parse ' + r.status); return r.json(); })
        .then(function (j) {
          if (seq !== S.seq) return;
          reading(false);
          apply(j.data);
          var amountOk = j.data.amount && j.data.check.indexOf('amount') < 0;
          note(!j.data.amount && !(number() > 0) ? t('noAmount') : !amountOk && !S.mine.amount ? t('checkThese', { fields: t('fAmount') }) : '');
          messages({}); step('check');
          if (!el.notice.hidden) { openRow('amount'); el.amount.focus(); } else { openRow(firstUnsure()); (S.row ? rows[S.row] : el.add).focus({ preventScroll: true }); }
          live([shownAmount()].concat(ROWS.filter(function (f) { return S.v[f]; }).map(function (f) { return rows[f].textContent.trim(); })).join(', '));
        })
        .catch(function () {
          if (seq !== S.seq) return;
          reading(false); S.unread = text;
          fail(t(S.data ? 'parseFailed' : 'loadFailed'), function () { read(); });
        });
    }
    /* What was chosen by hand stays when the line is read again, except for what the new text says differently (the newest counts). */
    function apply(r) {
      var d = S.data, before = S.said;
      var said = { amount: r.amount, currency: r.currency, date: r.date_found ? r.date : null, description: r.description };
      if (income) { said.source = r.source; said.account = r.account_id; said.repeats = r.repeats; } else { said.from = r.from_id; said.to = r.to_id; }
      S.said = said; S.options = r.options; S.more = {};
      Object.keys(said).forEach(function (f) { if (before && said[f] && String(said[f]) !== String(before[f])) S.mine[f] = false; });
      function put(f, value, otherwise) {
        if (S.mine[f]) return;
        S.v[f] = value || otherwise;
        S.ask[f] = r.check.indexOf(f) >= 0;
      }
      if (r.amount || !S.mine.amount) put('amount', r.amount ? String(parseFloat(r.amount)) : '', '');
      put('date', said.date, today()); S.ask.date = false;
      put('description', r.description, '');
      if (income) {
        put('currency', r.currency, d.currency); put('source', r.source, ''); put('repeats', r.repeats, '');
        put('account', r.account_id, r.check.indexOf('account') >= 0 ? '' : (d.start.account || ''));
        return;
      }
      put('to', r.to_id, '');
      put('from', r.from_id, r.check.indexOf('from') >= 0 ? '' : (d.start.from || ''));
      if (S.v.from && S.v.from === S.v.to) { if (r.to_id && !r.from_id) S.v.from = ''; else S.v.to = ''; }
      secondOfTwo();
      if (r.currency && S.v.from && r.currency !== currency() && !S.mine.amount) r.check.push('amount');       // "$50" out of a rupee account
    }

    // With two accounts, one side says the other
    function secondOfTwo() {
      if (S.data.accounts.length !== 2) return;
      [['from', 'to'], ['to', 'from']].forEach(function (s) {
        if (S.v[s[0]] || S.ask[s[0]] || !S.v[s[1]] || S.ask[s[1]]) return;
        S.v[s[0]] = S.data.accounts.filter(function (a) { return a.id !== S.v[s[1]]; })[0].id;
      });
    }

    // ── The summary ─────────────────────────────────────────────────────────
    function openRow(f) {
      S.row = f; paint();
      if (f && fields[f]) fields[f].scrollIntoView({ block: 'nearest' });
    }
    function picked(f, value) {
      if (!income && (f === 'from' || f === 'to')) {
        var other = f === 'from' ? 'to' : 'from';
        if (S.v[other] === value) { S.v[other] = S.ask[f] ? '' : S.v[f]; S.ask[other] = false; }       // the two change places
      }
      S.v[f] = value; S.mine[f] = true; S.ask[f] = false;
      if (!income) secondOfTwo();
      messages({}); note(''); fail('');
      goOn(f);
    }
    function goOn(from) {
      var next = number() > 0 ? firstUnsure() : 'amount';
      openRow(next);
      if (next === 'amount') el.amount.focus(); else (rows[next || from] || el.edit).focus({ preventScroll: true });
    }
    function day(iso) { $('day').textContent = new Date(iso + 'T00:00:00').toLocaleDateString(LOCALE, { weekday: 'long', day: 'numeric', month: 'long' }); }
    function dateText(iso) {
      var kind = iso === today() ? 'today' : iso === E.addDays(today(), -1) ? 'yesterday' : '';
      return (kind ? t(kind) + ', ' : '') + E.fmtDate(iso);
    }
    // Accounts: what the text could mean first, then the most used; the one on the other side last
    function byUse(f) {
      var order = (S.options[f] || []).concat(S.data.by_use), other = f === 'from' ? S.v.to : f === 'to' ? S.v.from : '';
      function place(a) { var i = order.indexOf(a.id); return a.id === other ? order.length + 1 : i < 0 ? order.length : i; }
      return S.data.accounts.slice().sort(function (a, b) { return place(a) - place(b); }).map(function (a) { return { value: a.id, text: a.name }; });
    }
    function choices(f) {
      if (f === 'source') return S.data.sources;
      if (f === 'repeats') {
        var first = ['MONTHLY', 'WEEKLY', 'QUARTERLY', 'YEARLY'];
        return [{ value: '', text: t('no') }].concat(S.data.repeats.slice().sort(function (a, b) { return (first.indexOf(a.value) + 9) % 9 - (first.indexOf(b.value) + 9) % 9; }));
      }
      return byUse(f);
    }
    function pills(f) {
      var target = fields[f].querySelector('[data-pills]');
      target.textContent = '';
      function pill(text, on, onClick) {
        var b = document.createElement('button');
        b.type = 'button'; b.className = 'tmr-flow-cat' + (on ? ' active' : ''); b.textContent = text;
        if (on !== undefined) b.setAttribute('aria-pressed', String(on));
        b.addEventListener('click', onClick); target.appendChild(b);
        return b;
      }
      if (f === 'date') {
        [['today', today()], ['yesterday', E.addDays(today(), -1)]].forEach(function (d) { pill(t(d[0]), S.v.date === d[1], function () { picked('date', d[1]); }); });
        var other = S.v.date !== today() && S.v.date !== E.addDays(today(), -1);
        var label = document.createElement('label'), face = document.createElement('span'), input = document.createElement('input');
        label.className = 'tmr-flow-cat tmr-sel' + (other ? ' active' : ''); face.textContent = other ? E.fmtDate(S.v.date) : t('pickDate');
        input.type = 'date'; input.value = S.v.date; input.setAttribute('aria-label', t('pickDate'));
        input.addEventListener('click', function () { try { input.showPicker(); } catch (e) { /* it takes typing */ } });
        input.addEventListener('change', function () { if (E.validISO(input.value)) picked('date', input.value); });
        label.appendChild(face); label.appendChild(input); target.appendChild(label);
        return;
      }
      var all = choices(f), shown = S.more[f] ? all : all.slice(0, PILLS), now = all.filter(function (c) { return c.value === S.v[f]; })[0];
      if (now && shown.indexOf(now) < 0) shown = [now].concat(shown.slice(0, PILLS - 1));        // what is chosen is always among them
      shown.forEach(function (c) { pill(c.text, c.value === S.v[f] && !unsure(f), function () { picked(f, c.value); }); });
      if (shown.length < all.length) {
        pill(t(f === 'source' || f === 'repeats' ? 'more' : 'allAccounts') + '…', undefined, function () {
          S.more[f] = true; pills(f);
          target.children[PILLS].focus(); fields[f].scrollIntoView({ block: 'nearest' });
        });
      }
      if (!all.length) {
        var link = document.createElement('a');
        link.className = 'tmr-flow-cat text-decoration-none'; link.href = root.querySelector('[data-few] a').href; link.textContent = t('addAccount');
        target.appendChild(link);
      }
    }
    function small(f) {
      var a = account(S.v[f]);
      if (f === 'account') return !S.mine.account && S.data.start.last_used && S.v.account === S.data.start.account && !(S.said && S.said.account) ? t('lastUsed') : '';
      if (!a || (f !== 'from' && f !== 'to') || a.funds) return '';
      var other = account(S.v[f === 'from' ? 'to' : 'from']), now = parseFloat(a.balance), sign = f === 'from' ? -1 : 1;
      if (!(number() > 0) || (f === 'to' && (!other || other.currency !== a.currency))) return t('balance', { now: signed(now, a.currency) });
      return t('balanceAfter', { now: signed(now, a.currency), after: signed(now + sign * number(), a.currency) });
    }
    function paint() {
      if (!S.data) return;
      var editing = S.row === 'amount', waiting = !(number() > 0) || !!firstUnsure();
      $('sum').textContent = shownAmount();
      el.edit.textContent = t(editing ? 'done' : 'edit');
      el.edit.setAttribute('aria-label', el.edit.textContent + ': ' + t('fAmount')); el.edit.setAttribute('aria-expanded', String(editing));
      el.grid.classList.toggle('is-editing', editing);
      if (document.activeElement !== el.amount) el.amount.value = E.formatAmount(S.v.amount, currency());
      if (el.currency) { el.currency.value = S.v.currency; if (el.currency.searchableSelectRefresh) el.currency.searchableSelectRefresh(); }
      day(S.v.date);
      ROWS.forEach(function (f) {
        var node = rows[f].querySelector('[data-value]'), ask = unsure(f), text = '', icon = '';
        fields[f].classList.toggle('is-open', S.row === f); rows[f].setAttribute('aria-expanded', String(S.row === f));
        if (f === 'description') { text = S.v.description.trim() || t(income ? 'noDescription' : 'addNote'); if (document.activeElement !== fields[f].querySelector('[data-text]')) fields[f].querySelector('[data-text]').value = S.v.description; }
        else if (f === 'date') text = dateText(S.v.date);
        else { var c = choices(f).filter(function (x) { return x.value === S.v[f]; })[0]; text = c ? c.text : ''; icon = (f === 'source' && c && c.icon) || ''; }
        node.classList.toggle('is-unsure', ask); node.classList.toggle('is-empty', f === 'description' && !S.v.description.trim());
        if (ask) E.answer(node, t('chooseOne'), 'bi-exclamation-circle-fill');
        else {
          E.answer(node, text, icon);
          var more = small(f);
          if (more) { var s = document.createElement('small'); s.textContent = more; node.appendChild(s); }
        }
        if (f !== 'description') pills(f);
      });
      show(root.querySelector('[data-about]'), !!S.v.repeats);
      show(el.hint, income ? S.v.source === 'Refund / Reimbursement' : !!(S.v.to && (account(S.v.to) || {}).funds));
      if (!S.saving) el.add.textContent = income ? addText : number() > 0 ? t('move', { amount: shownAmount() }) : t('moveBare');
      [el.add, el.another].forEach(function (b) {
        if (!b) return;
        b.classList.toggle('is-waiting', waiting);
        if (waiting) b.setAttribute('aria-disabled', 'true'); else b.removeAttribute('aria-disabled');
      });
    }

    // ── The full form ───────────────────────────────────────────────────────
    function next(mark) { return mark + 'next=' + encodeURIComponent(window.location.pathname + window.location.search); }
    function fullUrl() {
      var q = new URLSearchParams(), v = S.v;
      if (number() > 0) q.set('amount', v.amount);
      if (v.date !== today()) q.set('date', v.date);
      if (v.description.trim()) q.set('description', v.description.trim());
      if (income) { q.set('currency', v.currency); if (v.source) q.set('source_type', v.source); if (v.account) q.set('account', v.account); }
      else { if (v.from) q.set('from_account', v.from); if (v.to) q.set('to_account', v.to); }
      return urls.full + '?' + q + next('&');
    }

    // ── Saving ──────────────────────────────────────────────────────────────
    // While a line is being read the arrow stays dimmed and the thin bar at the top runs (base.html)
    function reading(on) {
      el.go.disabled = on;
      if (on && window.tmrHold) window.tmrHold(el.go);
      if (!on && window.tmrRelease) window.tmrRelease();
    }
    function busy(on, another) {
      S.saving = on;
      root.querySelectorAll('.tmr-c__foot button').forEach(function (b) { b.disabled = on; });
      if (!on) { paint(); return; }
      if (another) return;
      el.add.textContent = t(income ? 'adding' : 'moving');
      var spin = document.createElement('span');
      spin.className = 'spinner-border spinner-border-sm me-2'; spin.setAttribute('aria-hidden', 'true');
      el.add.insertBefore(spin, el.add.firstChild);
    }
    function save(another) {
      if (S.saving) return;
      if (S.step === 'type') { read(); return; }
      if (!(number() > 0)) { messages({ amount: t('errAmount') }); openRow('amount'); el.amount.focus(); return; }
      if (firstUnsure()) { openRow(firstUnsure()); rows[S.row].focus(); return; }
      var v = S.v, body = { key: S.key, amount: v.amount, date: v.date, description: v.description.trim() };
      if (income) Object.assign(body, { currency: v.currency, source: v.source, account: v.account, repeats: v.repeats }); else Object.assign(body, { from: v.from, to: v.to });
      fail(''); messages({}); busy(true, another);
      // The sheet can be closed, or opened afresh, before the answer comes: then the page has to say what happened
      function seen() { return open === form && S.key === body.key; }
      send(urls.data + 'save/', body).then(function (r) {
        // sent elsewhere: signed out, or the read-only demo. The page itself says so.
        if (r.type === 'opaqueredirect') { window.location.reload(); return new Promise(function () { }); }
        return r.json();
      }).then(function (j) {
        if (!j.success) {
          busy(false);
          if (!seen()) { T.showToast({ plain: j.error || t('failedClosed'), tone: 'danger' }, 8000); return; }
          var errors = j.field_errors || {}, at = ['amount'].concat(ROWS).filter(function (f) { return errors[f]; })[0];
          messages(errors);
          if (!at) { fail(j.error || t('failedClosed')); el.add.focus(); return; }
          if (j.help) {                          // (where it can be done instead)
            var m = fields[at].querySelector('[data-msg]'), a = document.createElement('a');
            a.href = j.help.url; a.textContent = j.help.text; a.className = 'fw-semibold';
            m.appendChild(document.createTextNode(' ')); m.appendChild(a);
          }
          live(errors[at]); openRow(at); (at === 'amount' ? el.amount : rows[at]).focus();
          return;
        }
        var toast = { plain: j.message, undoUrl: j.undo_url, editUrl: j.edit_url, art: income ? 'income' : 'move' };
        changed = toast;
        if (!seen()) { busy(false); if (!open) refresh(); return; }
        if (!another) { if (S.added.length) S.added = []; refresh(j.ask_url); return; }
        busy(false);
        S.added.push({ url: j.undo_url, toast: toast });
        var on = v.date;
        load().catch(function () { /* the old balances until it is opened again */ }).then(function () {
          if (open !== form || S.key !== body.key) return;
          reset(); S.v.date = on; S.mine.date = on !== today(); paint(); added(); $('title').focus({ preventScroll: true }); focus();
        });
      }).catch(function () {
        busy(false);
        if (!seen()) { T.showToast({ plain: t('failedClosed'), tone: 'danger' }, 8000); return; }
        fail(t('saveFailed'), function () { save(another); }); el.add.focus();
      });
    }
    function added() {
      var last = S.added[S.added.length - 1];
      show($('added'), !!last);
      if (last) { $('added-text').textContent = t('another', { message: last.toast.plain }); show($('added-undo'), !!last.url); }
      root.querySelectorAll('[data-cancel]').forEach(function (b) { b.textContent = t(last ? 'done' : 'cancel'); });
    }
    function takeBack() {
      var last = S.added[S.added.length - 1], button = $('added-undo');
      button.disabled = true;
      send(last.url, {}).then(function (r) { return r.json(); }).then(function (j) {
        if (!j.success) throw new Error(j.error);
        S.added.pop(); added(); T.showToast({ plain: j.message }, 3000);
        changed = S.added.length ? S.added[S.added.length - 1].toast : {};
        return load().then(paint);
      }).catch(function () { T.showToast({ plain: t('undoFailed'), tone: 'danger' }, 5000); }).then(function () { button.disabled = false; });
    }
    function focus() { if (window.matchMedia('(pointer: fine)').matches) el.line.focus(); }      // (a phone's keyboard would cover "Your usual")

    // ── Wiring ──────────────────────────────────────────────────────────────
    ROWS.forEach(function (f) {
      rows[f].addEventListener('click', function () {
        openRow(S.row === f ? null : f);
        if (S.row === 'description') fields[f].querySelector('[data-text]').focus();
      });
    });
    var words = fields.description.querySelector('[data-text]');
    words.addEventListener('input', function () { S.v.description = words.value; S.mine.description = true; paint(); });
    words.addEventListener('keydown', function (e) { if (e.key === 'Enter' && !e.isComposing && !e.ctrlKey && !e.metaKey) { e.preventDefault(); goOn('description'); } });
    el.edit.addEventListener('click', function () {
      if (S.row === 'amount') { S.mine.amount = S.mine.amount || number() > 0; note(''); goOn('amount'); if (!S.row) el.edit.focus(); return; }
      openRow('amount'); el.amount.focus();
    });
    el.amount.addEventListener('input', function () { S.v.amount = E.typedAmount(el.amount, currency()); S.mine.amount = true; messages({}); note(''); paint(); });
    el.amount.addEventListener('keydown', function (e) { if (e.key === 'Enter' && !e.isComposing && !e.ctrlKey && !e.metaKey) { e.preventDefault(); if (number() > 0) { note(''); goOn('amount'); if (!S.row) el.add.focus(); } } });
    if (el.currency) el.currency.addEventListener('change', function () { S.v.currency = el.currency.value; S.mine.currency = true; paint(); el.amount.focus(); });
    el.go.addEventListener('click', function () { read(); });
    el.line.addEventListener('keydown', function (e) { if (e.key === 'Enter' && !e.isComposing && !e.ctrlKey && !e.metaKey) { e.preventDefault(); read(); } });
    el.add.addEventListener('click', function () { save(false); });
    if (el.another) el.another.addEventListener('click', function () { save(true); });
    $('retry').addEventListener('click', function () { var again = S.retry; fail(''); if (again) again(); });
    $('added-undo').addEventListener('click', takeBack);
    // "Enter details manually" stays in the sheet, as when adding an expense: what was typed is read first, else the lines wait to be filled
    function byHand() {
      var typed = el.line.value.trim();
      if (typed && typed !== S.unread) { read(); return; }
      if (!S.data) { load().then(reset).then(byHand).catch(function () { fail(t('loadFailed'), byHand); }); return; }
      fail(''); note(''); messages({}); step('check');
      if (typed) S.v.description = typed;          // (it could not be read just now)
      openRow('amount'); el.amount.focus();
    }
    $('manual').addEventListener('click', byHand);
    el.hint.querySelector('[data-full]').addEventListener('click', function (e) { e.preventDefault(); window.location.assign(fullUrl()); });
    root.addEventListener('keydown', function (e) { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(false); } });
    E.speakAndPaste({ input: el.line, mic: $('mic'), paste: $('paste'), message: el.notice, lang: LANG, t: t, live: live, parse: read, used: function () { } });

    var form = {
      start: function (again) {
        S.saving = false; root.querySelectorAll('.tmr-c__foot button').forEach(function (b) { b.disabled = false; });
        S.data = null; S.added = []; reset(); added();
        root.hidden = false;
        return load(again).then(function () { var typed = el.line.value, seq = S.seq, said = el.notice.textContent; if (S.step === 'type') { reset(); el.line.value = typed; note(said); S.seq = Math.max(seq, S.seq); }
            if (S.data.again) usual(S.data.again, S.data.again.description); })
          .catch(function () { fail(t('loadFailed'), function () { form.start(again); }); });
      },
      hide: function () { root.hidden = true; },
      focus: focus, title: 'tmr-' + kind + '-title'
    };
    return form;
  }

  // The page behind shows balances and lists: draw it again, and let it say what was added
  // `to`: a page with a question about what was just saved, instead of this one
  function refresh(to) {
    if (closing) return;
    closing = true;
    if (changed && changed.plain) { try { sessionStorage.setItem(T.TOAST_KEY, JSON.stringify({ toast: changed, until: Date.now() + T.TOAST_MS })); } catch (e) { /* private mode */ } }
    if (to) { window.location.assign(to); if (to.split('#')[0] === window.location.pathname + window.location.search) window.location.reload(); return; }
    window.location.replace(window.location.pathname + window.location.search);
  }

  var forms = { income: Form('income'), move: Form('move') };
  var canvas = new window.bootstrap.Offcanvas(box);
  // Escape closes the open currency list first, and the sheet only on the next press
  box.addEventListener('shown.bs.offcanvas', function () { if (open) open.focus(); });
  box.addEventListener('hidden.bs.offcanvas', function () { open = null; if (changed) refresh(); });
  // (added to what is there: static/js/money_input.js keeps its number helpers under the same name)
  window.TMRMoney = Object.assign(window.TMRMoney || {}, {
    open: function (kind, again) {
      Object.keys(forms).forEach(function (k) { forms[k].hide(); });
      open = forms[kind]; box.setAttribute('aria-labelledby', open.title);
      var ready = open.start(again);
      return again ? ready.then(function () { canvas.show(); }) : canvas.show();
    }
  });
})();

/* Which days of a month have something in them: the coins on the Calendar and the week strip on the Simple dashboard.

   A day is "filled" when it has an entry, or when the person said they spent nothing on it. The entries come from the
   month grid the Calendar page already renders (data-* on each .cal-cell), so both pages read the same numbers.
   "Spent nothing" is a note to yourself, not money: it is kept in this browser only (localStorage, per user). */
(function () {
  'use strict';

  var LANG = (document.documentElement.lang || 'en').slice(0, 2);
  var LOCALE = ({ hi: 'hi-IN', mr: 'mr-IN' }[LANG] || 'en-IN') + '-u-nu-latn';
  var ASK_DAYS = 7;          // the dashboard only asks about a blank day of the last week

  function t(text) { return window.gettext ? window.gettext(text) : text; }
  function tn(one, many, n) { return window.ngettext ? window.ngettext(one, many, n) : (n === 1 ? one : many); }
  function fill(text, values) { return values.reduce(function (out, v) { return out.replace('%s', v); }, text); }

  // ── Dates ────────────────────────────────────────────────────────────────
  function dateOf(iso) { return new Date(iso + 'T00:00:00'); }
  function isoOf(d) { return d.getFullYear() + '-' + ('0' + (d.getMonth() + 1)).slice(-2) + '-' + ('0' + d.getDate()).slice(-2); }
  function addDays(iso, n) { var d = dateOf(iso); d.setDate(d.getDate() + n); return isoOf(d); }
  function say(iso, parts) { return dateOf(iso).toLocaleDateString(LOCALE, parts); }
  function dayName(iso) { return say(iso, { weekday: 'short', day: 'numeric', month: 'short' }); }
  function shortDate(iso) { return say(iso, { day: 'numeric', month: 'short' }); }

  // ── "I spent nothing that day" ───────────────────────────────────────────
  function key(user) { return 'tmr_nothing_spent:' + user; }
  function marks(user) {
    try { return JSON.parse(localStorage.getItem(key(user))) || []; } catch (e) { return []; }
  }
  function mark(user, iso, on) {
    var list = marks(user).filter(function (d) { return d !== iso; });
    if (on) list.push(iso);
    try { localStorage.setItem(key(user), JSON.stringify(list.sort())); } catch (e) { /* private mode: it lasts until the page is left */ }
  }

  // ── Reading a month ──────────────────────────────────────────────────────
  function readDays(root) {
    return Array.prototype.map.call(root.querySelectorAll('.cal-cell[data-date]'), function (cell) {
      var d = cell.dataset;
      return {
        iso: d.date, cell: cell, count: +d.count || 0, income: +d.income || 0, incomeCount: +d.incomeCount || 0,
        expense: +d.expense || 0, expenseCount: +d.expenseCount || 0, invested: +d.invested || 0, investedCount: +d.investedCount || 0,
        pending: +d.pending || 0, pendingCount: (d.pendingCount || '').length, payday: d.payday === '1'
      };
    });
  }

  /* Gives every day a state (logged, nothing, blank, today, future, before) and adds the month up. Empty days before the
     person joined, and before their first entry, are not theirs to fill, so they are left out. */
  function summarise(days, ctx) {
    var noted = marks(ctx.user), first = null;
    days.forEach(function (d) { if (!first && (d.count || noted.indexOf(d.iso) >= 0)) first = d.iso; });
    var start = first && first < ctx.joined ? first : ctx.joined;
    var out = { filled: 0, total: 0, goal: 0, nothing: 0, blank: [], todayEmpty: false };
    days.forEach(function (d) {
      if (d.iso > ctx.today) d.state = 'future';       // (even with an entry dated ahead: the day has not been lived yet)
      else if (d.count) d.state = 'logged';
      else if (noted.indexOf(d.iso) >= 0) d.state = 'nothing';
      else if (d.iso < start) d.state = 'before';
      else d.state = d.iso === ctx.today ? 'today' : 'blank';
      if (d.state !== 'before') out.goal++;
      if (d.iso > ctx.today || d.state === 'before') return;
      out.total++;
      if (d.state === 'logged' || d.state === 'nothing') out.filled++;
      if (d.state === 'nothing') out.nothing++;
      if (d.state === 'blank') out.blank.push(d.iso);
      if (d.state === 'today') out.todayEmpty = true;
    });
    return out;
  }

  function filledText(sum) { return fill(tn('%s of %s day filled', '%s of %s days filled', sum.total), [sum.filled, sum.total]); }

  // ── The week strip on the Simple dashboard ───────────────────────────────
  var STATE_ICON = { logged: 'bi-check-lg', nothing: 'tmr-leaf' };
  function stateText(state) {
    return { logged: t('Logged'), nothing: t('Spent nothing'), blank: t('Blank'), today: t('Nothing added yet') }[state] || '';
  }

  function fetchMonth(url) {
    return fetch(url, { credentials: 'same-origin', headers: { 'HX-Request': 'true' } }).then(function (r) {
      if (!r.ok || r.redirected) throw new Error('calendar ' + r.status);
      return r.text();
    }).then(function (html) { return readDays(new DOMParser().parseFromString(html, 'text/html')); });
  }

  function bootStrip(card) {
    var ctx = { user: card.dataset.user, today: card.dataset.today, joined: card.dataset.joined };
    var week = card.querySelector('[data-week]'), title = card.querySelector('[data-filled]');
    var ask = card.querySelector('[data-ask]'), askText = card.querySelector('[data-ask-day]');
    var yes = card.querySelector('[data-ask-nothing]'), add = card.querySelector('[data-ask-add]');
    var monday = addDays(ctx.today, -((dateOf(ctx.today).getDay() + 6) % 7));
    var firstNeeded = [monday, addDays(ctx.today, -ASK_DAYS)].sort()[0];
    function monthUrl(iso) { return card.dataset.calendar + (+iso.slice(0, 4)) + '/' + (+iso.slice(5, 7)) + '/'; }

    function paint(months) {
      var sum = summarise(months[0], ctx), states = {}, blank = sum.blank.slice();
      if (months[1]) blank = summarise(months[1], ctx).blank.concat(blank);
      months.forEach(function (days) { days.forEach(function (d) { states[d.iso] = d.state; }); });
      title.textContent = filledText(sum);

      week.textContent = '';
      for (var i = 0; i < 7; i++) {
        var iso = addDays(monday, i), state = states[iso] || 'future';
        var item = document.createElement('li'), name = document.createElement('span'), coin = document.createElement('span');
        item.className = 'sdx-day is-' + state + (iso === ctx.today ? ' is-now' : '');
        name.className = 'sdx-day-name'; name.textContent = say(iso, { weekday: 'short' });
        coin.className = 'sdx-day-coin';
        if (STATE_ICON[state]) {
          var icon = document.createElement('i');
          icon.className = 'bi ' + STATE_ICON[state]; icon.setAttribute('aria-hidden', 'true');
          coin.appendChild(icon);
        } else { coin.textContent = +iso.slice(8); }
        var label = document.createElement('span');
        label.className = 'visually-hidden';
        label.textContent = (STATE_ICON[state] ? +iso.slice(8) + ' ' : '') + stateText(state);
        coin.appendChild(label);
        item.appendChild(name); item.appendChild(coin); week.appendChild(item);
      }

      var day = blank.filter(function (d) { return d >= addDays(ctx.today, -ASK_DAYS); }).pop();
      ask.hidden = !day;
      if (!day) return;
      askText.textContent = fill(t('%s is blank.'), [dayName(day)]);
      add.href = add.dataset.url + '?date=' + day + '&next=' + encodeURIComponent(location.pathname);
      yes.onclick = function () {
        mark(ctx.user, day, true); paint(months);
        if (ask.hidden) card.querySelector('.sdx-link').focus();
      };
    }

    var urls = [monthUrl(ctx.today)];
    if (firstNeeded.slice(0, 7) !== ctx.today.slice(0, 7)) urls.push(monthUrl(firstNeeded));
    Promise.all(urls.map(fetchMonth)).then(function (months) {
      if (!months[0].length) throw new Error('no days');
      paint(months);
      card.removeAttribute('aria-busy');
    }).catch(function () { card.hidden = true; });     // the calendar is a link away: no half-drawn card
  }

  // ── The Calendar page ────────────────────────────────────────────────────
  /* An amount the way the page's own filter writes it: whole with the currency's commas (1,00,000 or 100,000), and in
     lakhs or millions from 1,00,000 up, where a tap shows the exact figure (static/js/exact_amounts.js). */
  function money(value, currency) {
    var whole = Math.round(value), node = document.createElement('span');
    var exact = currency + (window.TMRMoney ? window.TMRMoney.format(value % 1 ? value.toFixed(2) : String(value), currency) : value);
    if (Math.abs(whole) < 100000) node.textContent = currency + (window.TMRMoney ? window.TMRMoney.format(String(whole), currency) : whole);
    else {
      node.textContent = currency + window.compactAmount(value, currency);
      node.className = 'tmr-amt'; node.dataset.exact = exact; node.tabIndex = 0;
      node.setAttribute('role', 'button'); node.setAttribute('aria-label', node.textContent + ' (' + exact + ')');
    }
    return node;
  }

  function longestRun(days, state) {
    var best = [], run = [];
    days.forEach(function (d) { run = d.state === state ? run.concat(d.iso) : []; if (run.length > best.length) best = run; });
    return best;
  }

  function total(days, field) { return days.reduce(function (sum, d) { return sum + d[field]; }, 0); }

  function earnedRow(icon, tone, title, detail) {
    var row = document.createElement('li'), coin = document.createElement('span'), i = document.createElement('i');
    var text = document.createElement('span'), head = document.createElement('span'), sub = document.createElement('span');
    row.className = 'cal-earned-row';
    coin.className = 'cal-medal is-' + tone; i.className = 'bi ' + icon; i.setAttribute('aria-hidden', 'true'); coin.appendChild(i);
    text.className = 'cal-row-text'; head.className = 'cal-row-title d-block'; sub.className = 'cal-row-sub';
    head.textContent = title;
    detail.forEach(function (part) { sub.append(part); });
    text.appendChild(head); text.appendChild(sub); row.appendChild(coin); row.appendChild(text);
    return row;
  }

  function paintCoins(days) {
    days.forEach(function (d) {
      var coin = d.cell.querySelector('[data-coin]'), text = d.cell.querySelector('[data-coin-text]');
      if (coin) coin.className = 'cal-coin is-' + d.state + (STATE_ICON[d.state] ? ' bi ' + STATE_ICON[d.state] : '');
      if (text) text.textContent = stateText(d.state) ? ', ' + stateText(d.state) : '';
    });
  }

  function paintDaysCard(shell, days, sum, ctx) {
    var card = shell.querySelector('[data-days]');
    if (!card) return;
    card.hidden = !sum.total;                  // a month ahead has no days to fill yet
    if (!sum.total) return;
    var parts = [];
    if (sum.nothing) parts.push(fill(t('Nothing spent on %s of them.'), [sum.nothing]));
    parts.push(sum.filled === sum.goal ? fill(t('%s is complete.'), [shell.dataset.monthName])
                                       : fill(t('Fill all %s to complete %s.'), [sum.goal, shell.dataset.monthName]));
    card.querySelector('[data-days-title]').textContent = filledText(sum);
    card.querySelector('[data-days-sub]').textContent = parts.join(' ');
    var next = sum.blank[sum.blank.length - 1] || (sum.todayEmpty ? ctx.today : ''), button = card.querySelector('[data-days-fill]');
    button.hidden = !next;
    if (next) button.textContent = next === ctx.today ? t('Fill in today') : fill(t('Fill in %s'), [dayName(next)]);
    button.onclick = function () {
      var cell = document.querySelector('#calendar-shell .cal-cell[data-date="' + next + '"]');
      if (cell) cell.click();
    };
  }

  function paintEarned(shell, days, ctx) {
    var card = shell.querySelector('[data-earned]');
    if (!card) return;
    var list = card.querySelector('[data-earned-list]'), lived = days.filter(function (d) { return d.iso <= ctx.today; });
    var nothing = lived.filter(function (d) { return d.state === 'nothing'; }), run = longestRun(lived, 'nothing');
    var paydays = lived.filter(function (d) { return d.payday; });
    var most = lived.reduce(function (best, d) { return d.invested > (best ? best.invested : 0) ? d : best; }, null);
    list.textContent = '';
    if (nothing.length) list.append(earnedRow('tmr-leaf', 'amber', fill(tn('%s day with nothing spent', '%s days with nothing spent', nothing.length), [nothing.length]),
      [nothing.slice(0, 3).map(function (d) { return shortDate(d.iso); }).join(', ') + (nothing.length > 3 ? ' …' : '')]));
    if (run.length > 1) list.append(earnedRow('bi-calendar2-check', 'amber', fill(t('%s quiet days in a row'), [run.length]),
      [shortDate(run[0]) + ' – ' + shortDate(run[run.length - 1])]));
    if (paydays.length) list.append(earnedRow('bi-star-fill', 'green', fill(tn('%s payday', '%s paydays', paydays.length), [paydays.length]),
      [paydays.map(function (d) { return shortDate(d.iso); }).join(', ')]));
    if (most) list.append(earnedRow('bi-gem', 'blue', t('Biggest investment'), [money(most.invested, ctx.currency), ' · ' + shortDate(most.iso)]));
    card.hidden = !list.children.length;
  }

  function paintFigures(shell, days, ctx) {
    var card = shell.querySelector('[data-sofar]');
    if (!card) return;
    var lived = days.filter(function (d) { return d.iso <= ctx.today; }), any = false;
    function put(name, value, count, text) {
      var box = card.querySelector('[data-figure="' + name + '"]'), sub = document.createElement('small');
      sub.textContent = fill(text, [count]);
      box.textContent = ''; box.append(money(value, ctx.currency), sub);
      if (count) any = true;
    }
    function entries(n) { return tn('%s entry', '%s entries', n); }
    put('income', total(lived, 'income'), total(lived, 'incomeCount'), entries(total(lived, 'incomeCount')));
    put('expense', total(lived, 'expense'), total(lived, 'expenseCount'), entries(total(lived, 'expenseCount')));
    put('invested', total(lived, 'invested'), total(lived, 'investedCount'), entries(total(lived, 'investedCount')));
    var due = total(days, 'pendingCount');
    put('pending', total(days, 'pending'), due, due ? t('%s still to go out') : t('Nothing to come'));
    card.hidden = !any || !lived.length;
  }

  function calendar(shell) {
    var ctx = { user: shell.dataset.user, today: shell.dataset.today, joined: shell.dataset.joined, currency: shell.dataset.currency };
    if (shell.dataset.searching) return;                 // the grid holds only the matches: nothing to count
    var days = readDays(shell), sum = summarise(days, ctx);
    paintCoins(days); paintDaysCard(shell, days, sum, ctx); paintEarned(shell, days, ctx); paintFigures(shell, days, ctx);
  }

  // The day card: ask about a past day with nothing in it, and take the answer
  function dayCard(panel) {
    var ask = panel.querySelector('[data-day-ask]'), shell = document.getElementById('calendar-shell');
    if (!ask || !shell || ask.dataset.dayAsk > shell.dataset.today) return;
    var iso = ask.dataset.dayAsk, user = shell.dataset.user, empty = panel.querySelector('.cal-empty');
    function paint(focus) {
      var done = marks(user).indexOf(iso) >= 0;
      ask.hidden = false;
      if (empty) empty.hidden = done;
      ask.querySelectorAll('[data-ask-open]').forEach(function (el) { el.hidden = done; });
      ask.querySelector('[data-ask-done]').hidden = !done;
      if (focus) ask.querySelector(done ? '[data-ask-undo]' : '[data-ask-nothing]').focus();
    }
    ask.querySelector('[data-ask-nothing]').onclick = function () { mark(user, iso, true); calendar(shell); paint(true); };
    ask.querySelector('[data-ask-undo]').onclick = function () { mark(user, iso, false); calendar(shell); paint(true); };
    paint(false);
  }

  window.TMRDays = { marks: marks, mark: mark, readDays: readDays, summarise: summarise, calendar: calendar };

  function boot() {
    var strip = document.getElementById('simple-calendar'), shell = document.getElementById('calendar-shell');
    if (strip) bootStrip(strip);
    if (!shell) return;
    calendar(shell);
    document.body.addEventListener('htmx:afterSwap', function (e) {
      if (e.detail.target && e.detail.target.id === 'cal-day-panel') dayCard(e.detail.target);
    });
    var panel = document.getElementById('cal-day-panel');
    if (panel) dayCard(panel);                            // (its request can finish before this script starts)
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();

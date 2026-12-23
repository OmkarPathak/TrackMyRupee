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
        pending: +d.pending || 0, pendingCount: +d.pendingCount || 0, payday: d.payday === '1'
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

  window.TMRDays = { marks: marks, mark: mark, readDays: readDays, summarise: summarise };

  function boot() {
    var strip = document.getElementById('simple-calendar');
    if (strip) bootStrip(strip);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();

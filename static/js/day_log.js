/* Which days of a month have something in them: the coins on the Calendar and the week card on the Simple dashboard.

   A day is "filled" when it has an entry, or when the person said they spent nothing on it. The week card gets its days from
   the server (expenses/day_log.py). The Calendar counts the month grid it has already drawn (data-* on each .cal-cell, and
   data-nothing on the shell), by the same rule. Marking a day goes through static/js/day_drawer.js, which saves it. */
(function () {
  'use strict';

  var LANG = (document.documentElement.lang || 'en').slice(0, 2);
  var LOCALE = ({ hi: 'hi-IN', mr: 'mr-IN' }[LANG] || 'en-IN') + '-u-nu-latn';

  function t(text) { return window.gettext ? window.gettext(text) : text; }
  function tn(one, many, n) { return window.ngettext ? window.ngettext(one, many, n) : (n === 1 ? one : many); }
  function fill(text, values) { return values.reduce(function (out, v) { return out.replace('%s', v); }, text); }

  // ── Dates ────────────────────────────────────────────────────────────────
  function dateOf(iso) { return new Date(iso + 'T00:00:00'); }
  function say(iso, parts) { return dateOf(iso).toLocaleDateString(LOCALE, parts); }
  function dayName(iso) { return say(iso, { weekday: 'short', day: 'numeric', month: 'short' }); }
  function shortDate(iso) { return say(iso, { day: 'numeric', month: 'short' }); }

  // ── "I spent nothing that day" ───────────────────────────────────────────
  function marks(shell) { return (shell.dataset.nothing || '').split(',').filter(Boolean); }
  // Shown at once and saved behind it; put back, with a word about it, when it could not be saved
  function mark(shell, iso, on, repaint) {
    function put(value) {
      shell.dataset.nothing = marks(shell).filter(function (d) { return d !== iso; }).concat(value ? [iso] : []).sort().join(',');
      repaint();
    }
    put(on);
    return window.TMRDay.mark(iso, on).catch(function () { put(!on); window.TMRDay.failed(); });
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
    var noted = ctx.nothing, first = null;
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


  var STATE_ICON = { logged: 'bi-check-lg', nothing: 'tmr-leaf' };
  function stateText(state) {
    return { logged: t('Logged'), nothing: t('Spent nothing'), blank: t('Blank'), today: t('Nothing added yet') }[state] || '';
  }

  // ── The week card on the Simple dashboard ────────────────────────────────
  function bootWeek(card) {
    var ask = card.querySelector('[data-ask]'), yes = card.querySelector('[data-ask-nothing]'), add = card.querySelector('[data-ask-add]');
    function paint(info) {
      // Seven days of seven: said in place of the month's count, with the gold tick (it moves once, when the last day is filled)
      var whole = info.week.length === 7 && info.week.every(function (d) { return d.state === 'logged' || d.state === 'nothing'; });
      var medal = card.querySelector('.tmr-done'), moments = window.TMRMoments;
      card.querySelector('[data-filled]').textContent = whole ? t('A full week') : info.filled_text;
      medal.hidden = !whole;
      if (moments && moments.finished(card.dataset.user + ':week', whole)) { moments.tick(medal, 500); card.querySelector('[data-week]').classList.add('is-whole-now'); }
      window.TMRDay.paintWeek(card.querySelector('[data-week]'), info.week, { day: 'sdx-day', name: 'sdx-day-name', coin: 'sdx-day-coin' });
      ask.hidden = !info.ask;
      if (!info.ask) return;
      card.querySelector('[data-ask-day]').textContent = info.ask.text;
      add.dataset.day = info.ask.iso;
      add.href = add.dataset.url + '?date=' + info.ask.iso + '&next=' + encodeURIComponent(location.pathname);   // (if the drawer cannot open)
      yes.onclick = function () {
        yes.disabled = true;
        window.TMRDay.mark(info.ask.iso, true).then(function (after) {
          paint(after);
          if (ask.hidden) card.querySelector('.sdx-link').focus();
        }).catch(window.TMRDay.failed).then(function () { yes.disabled = false; });
      };
    }
    window.TMRDay.handOver().then(function () { return window.TMRDay.status(); }).then(function (info) {
      paint(info);
      card.removeAttribute('aria-busy');
    }).catch(function () { card.hidden = true; });     // the calendar is a link away: no half-drawn card
  }

  // ── The Calendar page ────────────────────────────────────────────────────
  /* An amount the way the page's own filter writes it: whole with the currency's commas (1,00,000 or 100,000), and in
     lakhs or millions from 1,00,000 up, where a tap shows the exact figure (static/js/exact_amounts.js). */
  function money(value, currency) {
    // (a half goes to the even number, as on the server: 92,250.50 is 92,250 on every page)
    var whole = Math.abs(value % 1) === 0.5 ? 2 * Math.round(value / 2) : Math.round(value), node = document.createElement('span');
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
    var missed = sum.blank.length + (sum.todayEmpty ? 1 : 0);      // what is left to do, up to today
    card.querySelector('[data-days-title]').textContent = sum.filled === sum.goal ? fill(t('%s is complete.'), [shell.dataset.monthName])
      : missed ? fill(tn('%s day to fill', '%s days to fill', missed), [missed]) : t('All caught up');
    card.classList.toggle('is-done', !missed);
    var next = sum.blank[sum.blank.length - 1] || (sum.todayEmpty ? ctx.today : ''), button = card.querySelector('[data-days-fill]');
    button.hidden = !next;
    if (next) button.querySelector('[data-days-fill-text]').textContent = next === ctx.today ? t('Fill in today') : fill(t('Fill in %s'), [dayName(next)]);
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
    card.classList.toggle('is-empty', !list.children.length);     // (shown empty on a wide screen, left out on a phone)
    card.hidden = false;
  }

  function paintFigures(shell, days, ctx) {
    var card = shell.querySelector('[data-sofar]');
    if (!card) return;
    var lived = days.filter(function (d) { return d.iso <= ctx.today; });
    function put(name, value, count, text) {
      var box = card.querySelector('[data-figure="' + name + '"]'), sub = document.createElement('small');
      sub.textContent = fill(text, [count]);
      box.textContent = ''; box.append(money(value, ctx.currency), sub);
    }
    function entries(n) { return tn('%s entry', '%s entries', n); }
    put('income', total(lived, 'income'), total(lived, 'incomeCount'), entries(total(lived, 'incomeCount')));
    put('expense', total(lived, 'expense'), total(lived, 'expenseCount'), entries(total(lived, 'expenseCount')));
    put('invested', total(lived, 'invested'), total(lived, 'investedCount'), entries(total(lived, 'investedCount')));
    var due = total(days, 'pendingCount');
    put('pending', total(days, 'pending'), due, due ? t('%s still to go out') : t('Nothing to come'));
    card.hidden = false;
  }

  // A phone's line under the month: "₹85,000 in · ₹62,300 out", then what was invested and what is still to go out, if any
  function paintSum(shell, days, ctx) {
    var line = shell.querySelector('[data-sum]'), lived = days.filter(function (d) { return d.iso <= ctx.today; });
    if (!line) return;
    line.textContent = '';
    function put(text, value, tone) {
      var part = document.createElement('span'), amount = document.createElement('b'), around = text.split('%s');
      amount.className = tone; amount.append(money(value, ctx.currency));
      part.append(around[0], amount, around[1] || '');
      line.append(part, ' ');
    }
    var came = total(lived, 'income'), went = total(lived, 'expense'), invested = total(lived, 'invested'), due = total(days, 'pending');
    if (came || went) { put(t('%s in'), came, 'cal-in'); put(t('%s out'), went, ''); }
    if (invested) put(t('%s invested'), invested, '');
    if (due) put(t('%s to come'), due, '');
  }

  function calendar(shell) {
    var ctx = { nothing: marks(shell), today: shell.dataset.today, joined: shell.dataset.joined, currency: shell.dataset.currency };
    if (shell.dataset.searching) return;                 // the grid holds only the matches: nothing to count
    var days = readDays(shell), sum = summarise(days, ctx);
    paintCoins(days); paintDaysCard(shell, days, sum, ctx); paintEarned(shell, days, ctx); paintFigures(shell, days, ctx); paintSum(shell, days, ctx);
  }

  // The day card: ask about a past day with nothing in it, and take the answer
  function dayCard(panel) {
    var ask = panel.querySelector('[data-day-ask]'), shell = document.getElementById('calendar-shell');
    if (!ask || !shell || ask.dataset.dayAsk > shell.dataset.today) return;
    var iso = ask.dataset.dayAsk, empty = panel.querySelector('.cal-empty');
    function paint(focus) {
      var done = marks(shell).indexOf(iso) >= 0;
      ask.hidden = false;
      if (empty) empty.hidden = done;
      ask.querySelectorAll('[data-ask-open]').forEach(function (el) { el.hidden = done; });
      ask.querySelector('[data-ask-done]').hidden = !done;
      if (focus) ask.querySelector(done ? '[data-ask-undo]' : '[data-ask-nothing]').focus();
    }
    function repaint() { calendar(shell); if (ask.isConnected) paint(true); }
    ask.querySelector('[data-ask-nothing]').onclick = function () { mark(shell, iso, true, repaint); };
    ask.querySelector('[data-ask-undo]').onclick = function () { mark(shell, iso, false, repaint); };
    paint(false);
  }

  window.TMRDays = { calendar: calendar };

  function boot() {
    var strip = document.getElementById('simple-calendar'), shell = document.getElementById('calendar-shell');
    if (strip) bootWeek(strip);
    if (!shell) return;
    calendar(shell);
    window.TMRDay.handOver().then(function (moved) { if (moved) window.location.reload(); });
    document.body.addEventListener('htmx:afterSwap', function (e) {
      if (e.detail.target && e.detail.target.id === 'cal-day-panel') dayCard(e.detail.target);
    });
    var panel = document.getElementById('cal-day-panel');
    if (panel) dayCard(panel);                            // (its request can finish before this script starts)
  }
  // (after every deferred script: it needs day_drawer.js)
  if (document.readyState === 'complete') boot(); else document.addEventListener('DOMContentLoaded', boot);
})();

// Analytics and Home on a phone: "Look closer" opens a page of its own, fetched when it is opened. Which one is in the address
// (#weekdays), so the phone's Back closes it and a link can open it. Delegated from the document: htmx replaces the page's shell.
(function () {
  'use strict';
  const phone = window.matchMedia('(max-width: 767.98px)');
  const shell = () => document.querySelector('[data-report]');
  let from = 0;             // how far down the page they were
  let pushed = false;       // whether this page put the screen in the history (else there is nothing of ours to go back to)

  let keep = '';            // the screen that was open when the dates were changed on it

  const wanted = () => decodeURIComponent(location.hash.slice(1));

  // The place of one page. It is made, and its contents asked for, the first time it is opened
  function screenOf(s, key) {
    const there = Array.from(s.querySelectorAll('[data-card]')).find((c) => c.dataset.card === key);
    const source = s.querySelector('template[data-screen-src]');
    if (there || !source) return there;
    const made = source.content.firstElementChild.cloneNode(true);
    made.dataset.card = key;
    s.appendChild(made);
    load(s, made, source.dataset.screenSrc.replace('/KEY/', '/' + key + '/'));
    return made;
  }

  async function load(s, card, url) {
    card.setAttribute('aria-busy', 'true');
    try {
      const answer = await fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin' });
      if (answer.redirected) { location.reload(); return; }          // signed out meanwhile: the page itself says so
      if (!answer.ok) throw new Error(String(answer.status));
      card.innerHTML = await answer.text();
      card.querySelectorAll('[data-pick-line]').forEach(speak);
      const year = card.querySelector('[data-year]');
      const day = year && year.querySelector('[data-day][aria-pressed="true"]');
      if (day) readDay(day);
    } catch (error) {
      card.replaceChildren(s.querySelector('template[data-screen-failed]').content.cloneNode(true));
      card.querySelector('[data-screen-retry]').onclick = () => load(s, card, url);
    }
    card.setAttribute('aria-busy', 'false');
  }

  // ── Choosing a bar, a point, a view, a month or a day ─────────
  const press = (all, on) => all.forEach((b) => b.setAttribute('aria-pressed', String(b === on)));

  function read(from, name, index) {
    const box = Array.from(from.closest('[data-card]').querySelectorAll('[data-read]')).find((r) => r.dataset.read === name);
    if (box) box.querySelectorAll('[data-read-item]').forEach((i) => { i.hidden = i.dataset.readItem !== String(index); });
    return box;
  }

  const pointsOf = (line) => line.dataset.points.split(';').map((p) => p.split(',').map(Number));

  function speak(line) {
    const box = read(line, line.dataset.pickLine, line.getAttribute('aria-valuenow'));
    const head = box && box.querySelector('[data-read-item]:not([hidden]) .ps-read__head');
    if (head) line.setAttribute('aria-valuetext', Array.from(head.children).map((c) => c.textContent).join(', '));
  }

  function pickPoint(line, index) {
    const points = pointsOf(line), i = Math.max(0, Math.min(points.length - 1, index));
    if (String(i) === line.getAttribute('aria-valuenow')) return;
    line.setAttribute('aria-valuenow', i);
    const dot = line.querySelector('.ps-dot--pick'), band = line.querySelector('.ps-band');
    dot.style.left = points[i][0] + '%';
    dot.style.top = points[i][1] + '%';
    const left = points[Math.max(i - 1, 0)][0];
    band.style.left = left + '%';
    band.style.width = (points[i][0] - left) + '%';
    speak(line);
  }

  function pickAt(line, clientX) {
    const box = line.getBoundingClientRect(), x = (clientX - box.left) / box.width * 100;
    let best = 0;
    pointsOf(line).forEach((p, i, all) => { if (Math.abs(p[0] - x) < Math.abs(all[best][0] - x)) best = i; });
    pickPoint(line, best);
  }

  document.addEventListener('pointerdown', function (e) {
    const line = e.target.closest?.('[data-pick-line]');
    if (!line || e.button) return;
    pickAt(line, e.clientX);
    const move = (m) => pickAt(line, m.clientX);
    const stop = () => {
      document.removeEventListener('pointermove', move);
      ['pointerup', 'pointercancel'].forEach((n) => document.removeEventListener(n, stop));
    };
    document.addEventListener('pointermove', move);
    ['pointerup', 'pointercancel'].forEach((n) => document.addEventListener(n, stop));
  });

  document.addEventListener('keydown', function (e) {
    const line = e.target.closest?.('[data-pick-line]');
    if (!line) return;
    const now = Number(line.getAttribute('aria-valuenow')), last = Number(line.getAttribute('aria-valuemax'));
    const to = { ArrowLeft: now - 1, ArrowDown: now - 1, ArrowRight: now + 1, ArrowUp: now + 1, Home: 0, End: last }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    pickPoint(line, to);
  });

  function readDay(button) {
    const year = button.closest('[data-year]'), day = button.dataset.day;
    const found = JSON.parse(year.querySelector('script[type="application/json"]').textContent)[day];
    if (!found) return;
    press(year.querySelectorAll('[data-day]'), button);
    const line = (kind, a, b) => {
      const p = document.createElement('p'), left = document.createElement('span'), right = document.createElement(kind === 'ps-read__head' ? 'strong' : 'span');
      p.className = kind;
      left.textContent = a;
      right.textContent = b;
      p.append(left, right);
      return p;
    };
    const parts = [line('ps-read__head', found.t, found.a), ...found.c.map(([name, amount]) => line('ps-read__line', name, amount))];
    if (!found.c.length) parts.push(line('ps-read__line', gettext('Nothing spent'), ''));
    if (found.n) {
      const link = document.createElement('a'), go = document.createElement('i');
      link.href = year.dataset.link.split(year.dataset.sentinel).join(day);
      link.textContent = found.n;
      go.className = 'bi bi-chevron-right';
      go.setAttribute('aria-hidden', 'true');
      link.append(go);
      parts.push(link);
    }
    year.querySelector('[data-year-read]').replaceChildren(...parts);
  }

  document.addEventListener('click', function (e) {
    const button = e.target.closest('.pr-screen button');
    if (!button) return;
    if (button.dataset.pick) {
      const group = button.closest('[data-pick-group]');
      const all = Array.from(group.querySelectorAll('[data-pick]'));
      press(all, button);
      all.forEach((b) => b.classList.toggle('is-on', b === button));
      read(group, group.dataset.pickGroup, button.dataset.pick);
    } else if (button.dataset.switchTo) {
      const box = button.closest('[data-switch]');
      press(box.querySelectorAll('[data-switch-to]'), button);
      box.querySelectorAll('[data-switch-panel]').forEach((p) => { p.hidden = p.dataset.switchPanel !== button.dataset.switchTo; });
    } else if (button.dataset.yearMeasure) {
      const year = button.closest('[data-year]');
      year.dataset.measure = button.dataset.yearMeasure;
      press(year.querySelectorAll('[data-year-measure]'), button);
    } else if (button.dataset.yearMonth) {
      const year = button.closest('[data-year]');
      press(year.querySelectorAll('[data-year-month]'), button);
      year.querySelectorAll('[data-year-panel]').forEach((p) => { p.hidden = p.dataset.yearPanel !== button.dataset.yearMonth; });
      // its costliest day, so what is under the month is never about another one
      const days = Array.from(year.querySelector(`[data-year-panel="${button.dataset.yearMonth}"]`).querySelectorAll('[data-day]'));
      if (days.length) readDay(days.reduce((a, b) => (Number(b.dataset.l) > Number(a.dataset.l) ? b : a)));
    } else if (button.dataset.day) readDay(button);
  });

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
    const card = screenOf(s, key);
    if (card) card.classList.add('is-open');
    const title = s.querySelector('[data-screen-name]');
    title.textContent = opener.dataset.screenTitle;
    window.scrollTo({ top: 0, behavior: 'instant' });
    title.focus({ preventScroll: true });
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
    if (keep && !wanted()) {                // new dates were chosen on a screen: it stays open, now with them
      const opener = s && Array.from(s.querySelectorAll('[data-screen-open]')).some((a) => a.dataset.screenOpen === keep);
      if (opener) history.replaceState(history.state, '', location.pathname + location.search + '#' + keep);
      pushed = false;                       // (what is behind it in the history has the old dates)
    }
    keep = '';
    show();
  }
  document.body.addEventListener('htmx:beforeSwap', function (e) {
    if (e.target?.id === 'analytics-shell') keep = shell()?.dataset.screen || '';
  });
  // The year's squares belong to a larger screen: a phone has its own page for them, and does not fetch these as well
  document.body.addEventListener('htmx:beforeRequest', function (e) {
    if (phone.matches && e.target?.id === 'anx-heat') e.preventDefault();
  });
  document.addEventListener('DOMContentLoaded', settle);
  document.body.addEventListener('htmx:afterSettle', function (e) { if (e.target && e.target.id === 'analytics-shell') settle(); });
  document.body.addEventListener('htmx:pushedIntoHistory', function () { const s = shell(); if (s) s.dataset.at = location.pathname + location.search; });
  // The Net Worth figures did not come: say so rather than wait for ever
  ['htmx:responseError', 'htmx:sendError'].forEach((name) => document.body.addEventListener(name, function (e) {
    const worth = document.getElementById('home-phone-networth');
    if (worth && e.detail?.target?.id === 'nw-slot') worth.innerHTML = '<div class="tx-group pr-worth">&mdash;</div>';
  }));
  phone.addEventListener('change', function () {
    show();
    const heat = document.getElementById('anx-heat');
    if (!phone.matches && heat?.getAttribute('hx-get')) window.htmx.ajax('GET', heat.getAttribute('hx-get'), { target: heat, swap: 'outerHTML' });
  });
})();

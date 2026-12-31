/* Three small movements that say what just changed:
 *   - a figure rolls from what it was to what it is            data-roll="key"   (every number in the element)
 *   - a bar grows from where it was, the new part lighter      data-grow="key"   (an element with a width in %)
 *   - a gold tick, once, when something is finished            data-done="key" data-is-done="0|1", with a .tmr-done tick inside
 * and the rows of a short list make room for a new one           data-rows="key", each row with data-row="id"
 *
 * Nothing is asked of the server. The page arrives with the right figures; this compares them with the ones this tab showed last
 * for the same thing (sessionStorage, for ten minutes), and plays only what is different. A first visit, an unchanged page, a
 * hidden tab and a device set to less motion show the page as it came.
 *
 * It is loaded in the <head>, not deferred, and looks before every frame while the page comes in: a changed figure gets its old
 * text before it is first painted, so the new one is never seen, taken away and shown again. With nothing kept from before (or
 * less motion asked for) it only takes note of the figures when the page is there. The right text goes back however a movement ends.
 */
(function () {
    'use strict';
    if (window.TMRMoments) return;

    var KEY = 'tmr-moments:', FRESH = 10 * 60 * 1000, ROLL = 700, SLIDE = 380;
    var EASE = 'cubic-bezier(.215, .61, .355, 1)';                       // (the same curve as ease() below, so a figure and its bar arrive together)
    var ease = function (x) { return 1 - Math.pow(1 - x, 3); };
    var calm = window.matchMedia('(prefers-reduced-motion: reduce)');
    var NUMBER = /-?\d[\d,]*(?:\.\d+)?/g, NAGARI = '०१२३४५६७८९';

    // ── What this tab showed last ──────────────────────────────────────────
    function read(name) {
        try {
            var was = JSON.parse(sessionStorage.getItem(KEY + name));
            return was && Date.now() - was.at < FRESH ? was.of : null;
        } catch (err) { return null; }
    }
    function write(name, of) {
        try { sessionStorage.setItem(KEY + name, JSON.stringify({ at: Date.now(), of: of })); } catch (err) { /* private mode: nothing moves */ }
    }

    // ── Figures ────────────────────────────────────────────────────────────
    function texts(el) {
        var walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), out = [];
        while (walk.nextNode()) if (walk.currentNode.data.trim()) out.push(walk.currentNode);
        return out;
    }
    function latin(text) { return text.replace(/[०-९]/g, function (d) { return NAGARI.indexOf(d); }); }
    function value(text) { return parseFloat(text.replace(/,/g, '')); }
    function decimals(text) { return (text.split('.')[1] || '').length; }

    /* How to write any step between two texts that differ only in their numbers ("₹20,345 left of your ₹35,000 budget"), or null.
       The commas follow the larger of the two: 1,00,000 and 100,000 are told apart by it, and below that they agree. */
    function between(was, is) {
        var a = latin(was), b = latin(is), from = a.match(NUMBER), to = b.match(NUMBER);
        if (a === b || !from || !to || from.length !== to.length || a.replace(NUMBER, '#') !== b.replace(NUMBER, '#')) return null;
        var nagari = b !== is, words = b.split(NUMBER);
        var write = to.map(function (text, i) {
            if (text === from[i]) return function () { return text; };
            var start = value(from[i]), end = value(text), both = from[i] + ' ' + text;
            var form = new Intl.NumberFormat(/\d,\d\d,\d{3}/.test(both) ? 'en-IN' : 'en-US', {
                useGrouping: both.indexOf(',') >= 0, minimumFractionDigits: decimals(text), maximumFractionDigits: Math.max(decimals(text), decimals(from[i])) });
            return function (k) { return form.format(start + (end - start) * k); };
        });
        return function (k) {
            var out = words.reduce(function (all, word, i) { return all + write[i - 1](k) + word; });
            return nagari ? out.replace(/\d/g, function (d) { return NAGARI[d]; }) : out;
        };
    }

    // ── Playing ────────────────────────────────────────────────────────────
    var waiting = [], endings = [];

    function seen(el) {
        var box = el.getBoundingClientRect();
        return el.getClientRects().length > 0 && box.bottom > 0 && box.top < window.innerHeight;
    }
    function finish() { waiting.length = 0; endings.splice(0).forEach(function (end) { end(); }); }

    function rolls(el, was) {
        var nodes = texts(el);
        if (!was || was.length !== nodes.length) return;
        nodes.forEach(function (node, i) {
            var right = node.data, step = between(was[i], right);
            if (!step) return;
            node.data = step(0);
            endings.push(function () { node.data = right; });
            waiting.push(function (k) { node.data = step(k); });
        });
    }

    function grows(el, was) {
        var is = parseFloat(el.style.width), track = el.parentElement;
        if (typeof was !== 'number' || !(Math.abs(is - was) >= .1)) return;
        el.style.transition = 'none';
        // (held at the old width from now, and let go when the figures start)
        var bar = el.animate([{ width: was + '%' }, { width: is + '%' }], { duration: ROLL, easing: EASE, fill: 'backwards' }), light = null;
        bar.pause();
        if (is > was && el.dataset.growPlain === undefined) {
            light = document.createElement('span');
            light.className = 'tmr-grown'; light.style.left = was + '%'; light.style.width = (is - was) + '%';
            if (getComputedStyle(track).position === 'static') track.style.position = 'relative';
            track.appendChild(light);
        }
        endings.push(function () { bar.cancel(); if (light) light.remove(); });
        waiting.push({ start: function () {
            bar.play();
            if (light) light.animate([{ width: 0, opacity: 1 }, { width: (is - was) + '%', opacity: 1, offset: ROLL / 1500, easing: 'ease-in' }, { width: (is - was) + '%', opacity: 0 }],
                { duration: 1500, easing: EASE, fill: 'both' });
        } });
    }

    function makesRoom(list, was) {
        var rows = Array.prototype.slice.call(list.querySelectorAll('[data-row]')), ids = rows.map(function (row) { return row.dataset.row; });
        var fresh = rows.filter(function (row) { return was.indexOf(row.dataset.row) < 0; });
        if (!was.length || !fresh.length || fresh.length > 2 || fresh.length === rows.length) return;
        var tops = rows.map(function (row) { return row.offsetTop; }), moves = [];
        rows.forEach(function (row, i) {
            var before = was.indexOf(ids[i]);
            var frames = before < 0 ? [{ opacity: 0 }, { opacity: 1 }] : before < tops.length && before !== i ? [{ transform: 'translateY(' + (tops[before] - tops[i]) + 'px)' }, { transform: 'none' }] : null;
            if (!frames) return;
            var move = row.animate(frames, { duration: SLIDE, easing: EASE, fill: 'backwards' });
            move.pause(); moves.push(move);
        });
        endings.push(function () { moves.forEach(function (move) { move.cancel(); }); });
        waiting.push({ start: function () {
            moves.forEach(function (move) { move.play(); });
            fresh.forEach(function (row) { row.classList.add('tmr-row-new'); });
        } });
    }

    function tick(mark, delay) {
        mark.style.animationDelay = delay + 'ms'; mark.style.setProperty('--tick-wait', delay + 'ms');
        mark.classList.add('is-new');
    }

    // ── Looking ────────────────────────────────────────────────────────────
    var TAKE = {
        roll: function (el) { return texts(el).map(function (node) { return node.data; }); },
        grow: function (el) { return parseFloat(el.style.width); },
        rows: function (el) { return Array.prototype.map.call(el.querySelectorAll('[data-row]'), function (row) { return row.dataset.row; }); },
        done: function (el) { return el.dataset.isDone; }
    };
    var PLAY = { roll: rolls, grow: grows, rows: makesRoom, done: function (el, before) {
        if (before !== '0') return;
        var mark = el.querySelector('.tmr-done');
        mark.hidden = false; mark.style.visibility = 'hidden';                // (its place is kept while the figure beside it rolls)
        endings.push(function () { mark.style.visibility = ''; });
        waiting.push({ start: function () { mark.style.visibility = ''; tick(mark, ROLL + 50); } });
    } };
    var still = calm.matches || !document.documentElement.animate;
    var kept = {}, notes = {}, looked = new WeakSet(), going = false;

    function each(scope, kind, act) {
        scope.querySelectorAll('[data-' + kind + ']').forEach(function (el) { act(el, kind + ':' + el.dataset[kind]); });
    }
    /* Everything that has come in since the last look. An element with nothing after it may still be coming in. */
    function look(whole) {
        document.querySelectorAll('[data-moments]').forEach(function (scope) {
            var name = scope.dataset.moments, was = name in kept ? kept[name] : (kept[name] = read(name)), now = notes[name] = notes[name] || {};
            if (!whole && !was) return;
            Object.keys(TAKE).forEach(function (kind) {
                each(scope, kind, function (el, key) {
                    if (looked.has(el) || !whole && !el.nextSibling && !el.parentElement.nextSibling) return;
                    looked.add(el);
                    now[key] = TAKE[kind](el);
                    if (!still && was && !document.hidden && key in was && JSON.stringify(was[key]) !== JSON.stringify(now[key]) && seen(el)) PLAY[kind](el, was[key]);
                });
            });
            if (whole) { scopes.add(scope); write(name, now); }
        });
        if (going) go();
    }
    function go() {
        var play = waiting.splice(0), began = null;
        if (!play.length) return;
        var steps = play.filter(function (p) { return typeof p === 'function'; });
        play.forEach(function (p) { if (p.start) p.start(); });
        requestAnimationFrame(function step(at) {
            if (began === null) began = at;
            var k = Math.min(1, (at - began) / ROLL);
            steps.forEach(function (s) { s(ease(k)); });
            if (k < 1 && endings.length) requestAnimationFrame(step);
        });
        setTimeout(finish, 1700);
    }

    // The movements wait until the page is on the screen: a phone's page slides in first, and they would be lost in it
    function shown() { setTimeout(function () { going = true; go(); }, 300); }
    if ('onpagereveal' in window) window.addEventListener('pagereveal', function (e) { if (e.viewTransition) e.viewTransition.finished.then(shown, shown); else shown(); }, { once: true });
    else requestAnimationFrame(shown);

    var ready = false;
    if (!still) requestAnimationFrame(function frame() { if (ready) return; look(false); requestAnimationFrame(frame); });
    document.addEventListener('DOMContentLoaded', function () {
        ready = true;
        try { look(true); } catch (err) { finish(); }
        setTimeout(finish, 5000);                    // whatever happens, the page ends on the figures it came with
    });

    window.addEventListener('pagehide', finish);
    document.addEventListener('visibilitychange', function () { if (document.hidden) finish(); });
    // The Budget page loads itself again after a limit is changed, and has shown the change by then: only take note of it.
    // (Cards that load into a page later, as on Home, are not figures of this kind and leave the notes alone.)
    var scopes = new WeakSet();
    document.addEventListener('htmx:afterSwap', function () {
        var fresh = Array.prototype.filter.call(document.querySelectorAll('[data-moments]'), function (scope) { return ready && !scopes.has(scope); });
        if (!fresh.length) return;
        finish();
        fresh.forEach(function (scope) { kept[scope.dataset.moments] = null; notes[scope.dataset.moments] = {}; });
        look(true);
    });

    window.TMRMoments = {
        /* For something a script fills in (the week on Home): true when it has just been finished. */
        finished: function (name, isDone) {
            var was = read(name);
            write(name, isDone ? 1 : 0);
            return was === 0 && isDone && !calm.matches && !document.hidden;
        },
        tick: tick
    };
})();

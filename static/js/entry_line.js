/* What the forms with a "type one line" box share: amounts with Indian grouping, dates, speaking and pasting.
 * Used by expense_composer.js and money_sheet.js; loaded before them. */
(function () {
  'use strict';

  var LANG = (document.documentElement.lang || 'en').slice(0, 2).toLowerCase();
  var LOCALE = { hi: 'hi-IN', mr: 'mr-IN' }[LANG] || 'en-IN';

  function show(node, on) { node.hidden = !on; }
  function uuid() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
      var r = Math.random() * 16 | 0;
      return (c === 'x' ? r : (r & 0x3 | 0x8)).toString(16);
    });
  }

  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function isoOf(d) { return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()); }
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
  function validISO(s) { return /^\d{4}-\d{2}-\d{2}$/.test(s || '') && !isNaN(new Date(s + 'T00:00:00')); }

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
  // What was typed in an amount box, as a plain number; the box shows it grouped, with the caret where it was
  function typedAmount(input, currency) {
    var caret = input.selectionStart || 0;
    var sig = 0;
    for (var i = 0; i < caret; i++) if (/[0-9.]/.test(input.value[i])) sig++;
    var plain = sanitizeAmount(input.value);
    var formatted = formatAmount(plain, currency);
    input.value = formatted;
    var pos = 0, seen = 0;
    while (pos < formatted.length && seen < sig) { if (/[0-9.]/.test(formatted[pos])) seen++; pos++; }
    try { input.setSelectionRange(pos, pos); } catch (e) { /* not supported */ }
    return plain;
  }

  // One short line, as the box takes: a copied message can run to several lines.
  function cleanLine(raw) { return String(raw || '').replace(/\s+/g, ' ').trim().slice(0, 300); }

  /* The heading over the chips: "Your usual" only when they come from the person's own entries */
  function usualHeading(box, own) {
    show(box.querySelector('[data-mine]'), own); show(box.querySelector('[data-examples]'), !own);
  }

  /* The microphone and the paste button beside the box. o: {input, mic, paste, message (a line for what went wrong), lang, t, live, parse, used}
     Listening ends with the first sentence, on a second tap, on typing or pasting, and when the sheet it is in closes. */
  function speakAndPaste(o) {
    var rec = null, hint = '', sheet = o.input.closest('.offcanvas');
    function say(key) { o.message.textContent = o.t(key); show(o.message, true); }
    // Looked up at tap time (as the old form did): iOS web apps don't always expose it at page load.
    function speechCtor() { return window.SpeechRecognition || window.webkitSpeechRecognition; }

    function stopListening() {
      if (rec) o.input.placeholder = hint;
      delete o.input.dataset.listening;
      o.mic.classList.remove('is-listening'); o.mic.setAttribute('aria-pressed', 'false');
      if (rec) { try { rec.onresult = rec.onerror = rec.onend = null; rec.abort(); } catch (e) { /* noop */ } rec = null; }
    }
    o.mic.addEventListener('click', function () {
      var SR = speechCtor();
      if (!SR) {
        // No Web Speech API in this view: the keyboard's own dictation still works.
        say('micUnsupported'); o.input.focus();
        return;
      }
      if (rec) { stopListening(); return; }
      show(o.message, false);
      try {
        rec = new SR();
        rec.lang = { hi: 'hi-IN', mr: 'mr-IN' }[o.lang] || 'en-IN';
        rec.continuous = false; rec.interimResults = false;
        rec.onresult = function (ev) {
          var text = ev.results && ev.results[0] && ev.results[0][0] ? ev.results[0][0].transcript : '';
          stopListening();
          text = cleanLine(text);
          if (!text) { say('micSilent'); return; }
          o.input.value = text;
          o.used('voice');
          o.parse();
        };
        rec.onerror = function (ev) {
          stopListening();
          if (ev.error !== 'aborted') say({ 'not-allowed': 'micBlocked', 'service-not-allowed': 'micBlocked', 'no-speech': 'micSilent' }[ev.error] || 'micFailed');
        };
        rec.onend = function () { stopListening(); say('micSilent'); };      // over without a word (a result or an error takes this away first)
        o.mic.classList.add('is-listening'); o.mic.setAttribute('aria-pressed', 'true');
        hint = o.input.placeholder; o.input.dataset.listening = '1';
        o.live(o.t('listening')); o.input.placeholder = o.t('listening');
        rec.start();                          // must stay inside the click handler (user gesture)
      } catch (e) { stopListening(); say('micFailed'); }
    });
    o.input.addEventListener('input', function () { if (rec) stopListening(); show(o.message, false); });
    if (sheet) sheet.addEventListener('hide.bs.offcanvas', function () { if (rec) stopListening(); });

    // ── Paste ─────────────────────────────────────────────────────────────────
    // Reads the clipboard only when the button is tapped (the browser asks first where it must). Shown only where the
    // browser can read it: Firefox cannot, and an app view may not.
    if (o.paste && window.isSecureContext && navigator.clipboard && navigator.clipboard.readText) {
      o.paste.hidden = false;
      o.paste.addEventListener('click', function () {
        if (rec) stopListening();
        show(o.message, false);
        navigator.clipboard.readText().then(function (raw) {
          var text = cleanLine(raw);
          if (sheet && !sheet.classList.contains('show')) return;            // closed while the browser was asking
          if (!text) { say('pasteEmpty'); o.input.focus(); return; }
          o.input.value = text;
          o.used('paste');
          o.parse();
        }).catch(function () {
          say('pasteBlocked'); o.input.focus();
        });
      });
    }
  }

  /** A summary line's answer: its text, with a small icon before it when `icon` ("bi-…") is given. */
  function answer(node, text, icon) {
    node.textContent = text;
    if (!/^bi-[a-z0-9-]+$/.test(icon || '')) return;
    var i = document.createElement('i');
    i.className = 'bi ' + icon; i.setAttribute('aria-hidden', 'true');
    node.insertBefore(i, node.firstChild);
  }

  /** The example in the empty box: the first of `texts` (longest first) that fits it, now and when its width changes. */
  function example(input, texts) {
    function pick() {
      if (input.dataset.listening || !input.clientWidth) return;
      var css = getComputedStyle(input), ctx = document.createElement('canvas').getContext('2d');
      ctx.font = css.fontWeight + ' ' + css.fontSize + ' ' + css.fontFamily;
      var room = input.clientWidth - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight), all = input.examples;
      input.placeholder = all.filter(function (x) { return ctx.measureText(x).width <= room; })[0] || all[all.length - 1];
    }
    if (!texts || !texts.length) return;
    var first = !input.examples;
    input.examples = texts;
    if (first && window.ResizeObserver) new ResizeObserver(pick).observe(input);
    pick();
  }

  window.TMREntry = {
    uuid: uuid, isoOf: isoOf, addDays: addDays, fmtDate: fmtDate, validISO: validISO, sanitizeAmount: sanitizeAmount,
    formatAmount: formatAmount, typedAmount: typedAmount, cleanLine: cleanLine, speakAndPaste: speakAndPaste, usualHeading: usualHeading, answer: answer, example: example
  };
})();

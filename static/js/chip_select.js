/* Chips over a hidden <select> (see expenses/chip_select.py): tapping a chip sets the select and fires its "change" event. */
(function () {
  function root(el) { return el.closest ? el.closest('[data-chip-select]') : null; }
  function chips(box) { return Array.prototype.slice.call(box.querySelectorAll('[data-chip-value]')); }
  function show(box, value) {
    var found = false;
    chips(box).forEach(function (chip) {
      var on = chip.getAttribute('data-chip-value') === value;
      found = found || on;
      chip.classList.toggle('active', on);
      chip.setAttribute('aria-checked', on ? 'true' : 'false');
      chip.tabIndex = on ? 0 : -1;
    });
    if (!found) { var first = chips(box)[0]; if (first) first.tabIndex = 0; }
    reveal(box);
  }
  // in a row of tiles that scrolls sideways, the lit tile is kept in view (without moving the page)
  function reveal(box) {
    var row = box.querySelector('.tmr-chip-row'), on = box.querySelector('.tmr-chip.active');
    if (!row || !on || !box.classList.contains('tmr-chip-select--tiles') || row.scrollWidth <= row.clientWidth) return;
    var left = on.offsetLeft - row.offsetLeft, right = left + on.offsetWidth;
    if (left < row.scrollLeft) row.scrollTo({ left: left - 8, behavior: 'smooth' });
    else if (right > row.scrollLeft + row.clientWidth) row.scrollTo({ left: right - row.clientWidth + 8, behavior: 'smooth' });
  }
  // chips over a field that cannot be changed (an entry of a closed account) cannot either
  function lock(box) {
    var input = box.querySelector('input, select');
    if (input && input.disabled) box.querySelectorAll('button').forEach(function (chip) { chip.disabled = true; });
  }
  function start() { document.querySelectorAll('[data-chip-select], [data-date-chips]').forEach(lock); document.querySelectorAll('[data-chip-select]').forEach(reveal); document.querySelectorAll('[data-date-chips]').forEach(markDates); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
  function choose(box, chip) {
    var select = box.querySelector('[data-chip-input]'), value = chip.getAttribute('data-chip-value');
    if (!select || select.value === value) { show(box, value); return; }
    select.value = value;
    show(box, value);
    select.dispatchEvent(new Event('change', { bubbles: true }));
  }
  function expand(box, open) {
    var more = box.querySelector('[data-chip-more]');
    box.querySelectorAll('[data-chip-extra]').forEach(function (chip) { chip.classList.toggle('d-none', !open); });
    if (more) { more.classList.toggle('d-none', open); more.setAttribute('aria-expanded', open ? 'true' : 'false'); }
  }
  document.addEventListener('click', function (e) {
    var more = e.target.closest && e.target.closest('[data-chip-more]');
    if (more) { var box = root(more); if (box) expand(box, true); return; }
    var chip = e.target.closest && e.target.closest('[data-chip-value]');
    if (chip) { var owner = root(chip); if (owner) choose(owner, chip); }
  });
  document.addEventListener('keydown', function (e) {
    var chip = e.target.closest && e.target.closest('[data-chip-value]');
    if (!chip || ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].indexOf(e.key) < 0) return;
    var box = root(chip), list = chips(box).filter(function (c) { return !c.classList.contains('d-none'); });
    var step = (e.key === 'ArrowLeft' || e.key === 'ArrowUp') ? -1 : 1;
    var next = list[(list.indexOf(chip) + step + list.length) % list.length];
    e.preventDefault();
    next.focus();
    choose(box, next);
  });
  // Date fields drawn as Today / Yesterday / Pick date chips (the date input sits over the last one)
  var LOCALE = { hi: 'hi-IN', mr: 'mr-IN' }[(document.documentElement.lang || 'en').slice(0, 2)] || 'en-IN';
  function dateBox(el) { return el.closest ? el.closest('[data-date-chips]') : null; }
  function niceDate(iso) {
    var p = iso.split('-'), d = new Date(+p[0], +p[1] - 1, +p[2]);
    var opts = { day: 'numeric', month: 'short' };
    if (d.getFullYear() !== new Date().getFullYear()) opts.year = 'numeric';
    try { return d.toLocaleDateString(LOCALE, opts); } catch (e) { return iso; }
  }
  function markDates(box) {
    var input = box.querySelector('input'), face = box.querySelector('[data-date-face]'), pick = box.querySelector('.tmr-date-pick');
    var fixed = false;
    box.querySelectorAll('[data-date-chip]').forEach(function (chip) {
      var on = !!input && input.value === chip.getAttribute('data-date-chip');
      fixed = fixed || on;
      chip.classList.toggle('active', on);
      chip.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    var custom = !!input && /^\d{4}-\d{2}-\d{2}$/.test(input.value) && !fixed;
    if (pick) pick.classList.toggle('active', custom);
    if (face) face.textContent = custom ? niceDate(input.value) : face.getAttribute('data-pick-label');
  }
  document.addEventListener('click', function (e) {
    var chip = e.target.closest && e.target.closest('[data-date-chip]');
    var box = chip && dateBox(chip), input = box && box.querySelector('input');
    if (input) {
      input.value = chip.getAttribute('data-date-chip');
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
      return;
    }
    var overlay = e.target.matches && e.target.matches('[data-date-chips] input') ? e.target : null;
    if (overlay) { try { if (overlay.showPicker) overlay.showPicker(); } catch (err) { /* needs a gesture */ } }
  });
  ['input', 'change'].forEach(function (type) {
    document.addEventListener(type, function (e) {
      var box = e.target.matches && e.target.matches('[data-date-chips] input') ? dateBox(e.target) : null;
      if (box) markDates(box);
    });
  });
  // a script elsewhere on the page may set the select: the chips follow it
  document.addEventListener('change', function (e) {
    if (e.target.matches && e.target.matches('[data-chip-input]')) { var box = root(e.target); if (box) show(box, e.target.value); }
  });
})();

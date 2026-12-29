// The import preview (templates/expenses/partials/_import_preview.html), a table on a computer and a list on a phone.
// The table's boxes and selects are the ones the form sends; the phone's rows and sheet mirror them.
(function () {
  'use strict';
  // The phone's row for the statement says which one was chosen
  const file = document.getElementById('formFile'), chosen = document.querySelector('[data-import-file]');
  if (file && chosen) {
    const ask = chosen.textContent;
    const say = () => {
      chosen.textContent = file.files.length ? file.files[0].name : ask;
      chosen.closest('.import-file').classList.toggle('is-chosen', file.files.length > 0);
    };
    file.addEventListener('change', say);
    say();
  }

  const $ = (selector, root) => (root || document).querySelector(selector);
  const $$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));
  const isPhone = () => window.matchMedia('(max-width: 767.98px)').matches;

  // Rows past the ones that are listed are imported as the server counted them: they are kept in every total
  let unlisted = { count: 0, total: 0 };

  // Each row's two elements by its id: looking them up in the page one by one takes seconds in a long statement
  let tableRows = new Map(), phoneRows = new Map();
  const byId = (selector) => new Map($$(selector).map((row) => [row.dataset.importRow, row]));
  const tableRow = (id) => tableRows.get(id);
  const phoneRow = (id) => phoneRows.get(id);
  const paise = (text) => Math.round(Number(text || 0) * 100);

  function listed() {
    const boxes = $$('.import-include:checked');
    return { count: boxes.length, total: boxes.reduce((sum, box) => sum + paise(box.dataset.spend), 0) };
  }

  function money(value) {
    const currency = $('#import-check').dataset.currency;
    const cents = value % 100 ? 2 : 0;
    return currency + (value / 100).toLocaleString(currency === '₹' ? 'en-IN' : 'en-US', { minimumFractionDigits: cents, maximumFractionDigits: cents });
  }

  function count() {
    const now = listed();
    const n = now.count + unlisted.count;
    $$('#import-count, [data-import-count]').forEach((el) => { el.textContent = n; });
    $$('#import-submit, [data-import-submit]').forEach((button) => { button.disabled = n === 0; });
    const total = $('[data-import-total]');
    if (total) total.textContent = money(now.total + unlisted.total);
  }

  function tick(id, on) {
    const box = $('.import-include', tableRow(id)), mirror = $('[data-import-tick]', phoneRow(id));
    if (box) box.checked = on;
    if (mirror) mirror.checked = on;
  }

  function setCategory(id, select) {
    const row = tableRow(id), phone = phoneRow(id), name = select.value;
    let field = $(`input[name="cat_${id}"]`, row);
    if (!field) {
      field = document.createElement('input');
      field.type = 'hidden';
      field.name = `cat_${id}`;
      $('.import-cat', row).after(field);
    }
    field.value = name;
    $$('.import-cat', row).concat($$('.import-cat', phone)).forEach((el) => { el.textContent = name; });
    const inSheet = $('template', phone).content;
    $('[data-import-cat]', inSheet).dataset.value = name;      // what the sheet starts from the next time it is opened
    const icon = select.selectedOptions[0].dataset.icon;
    [$('.tx-row__icon i', phone), $('.tx-row__icon i', inSheet), $('#txSheetBody .tx-row__icon i')].forEach((el) => {
      if (el && icon) el.className = `bi ${icon}`;
    });
  }

  function show(group) {
    $$('[data-import-show]').forEach((chip) => {
      const on = chip.dataset.importShow === group;
      chip.classList.toggle('active', on);
      chip.setAttribute('aria-pressed', String(on));
    });
    $$('[data-import-group]').forEach((block) => { block.hidden = Boolean(group) && block.dataset.importGroup !== group; });
  }

  function filterTable(value) {
    $$('.import-row').forEach((row) => {
      const s = row.dataset.status;
      const visible = value === 'new' ? s === 'new'
        : value === 'review' ? s === 'possible' || s === 'transfer'
        : value === 'skipped' ? s !== 'new' && s !== 'transfer'
        : value === 'error' ? s === 'error' : true;
      row.style.display = visible ? '' : 'none';
    });
  }

  document.addEventListener('change', (e) => {
    const el = e.target;
    if (el.matches('.import-include')) {
      tick(el.value, el.checked);
      count();
    } else if (el.matches('[data-import-tick]')) {
      tick(el.closest('[data-import-row]').dataset.importRow, el.checked);
      count();
    } else if (el.matches('[data-import-all]')) {
      // "Select all new rows": a possible duplicate is only ever ticked by itself
      $$('.import-row').forEach((row) => {
        if ($('.import-include', row) && !(el.checked && row.dataset.status === 'possible')) tick(row.dataset.importRow, el.checked);
      });
      $$('[data-import-all]').forEach((box) => { box.checked = el.checked; });
      count();
    } else if (el.matches('#import-filter')) {
      filterTable(el.value);
    } else if (el.matches('[data-import-cat]')) {
      setCategory(el.dataset.importCat, el);
    } else if (el.matches('[data-import-type]')) {
      $(`select[name="itype_${el.dataset.importType}"]`).value = el.value;
    }
  });

  document.addEventListener('click', (e) => {
    const set = e.target.closest('[data-import-set]');
    if (set) { tick(set.dataset.id, set.dataset.importSet === '1'); count(); return; }
    const chip = e.target.closest('[data-import-show]');
    if (chip) { show(chip.dataset.importShow); return; }
    const columns = e.target.closest('[data-import-columns]');
    if (columns) {
      const box = $('#import-columns');
      box.open = !box.open;
      columns.setAttribute('aria-expanded', String(box.open));
      return;
    }
    if (e.target.closest('[data-import-back]')) {
      $('#import-preview').replaceChildren();
      window.scrollTo(0, 0);
      $('#account').focus({ preventScroll: true });
      return;
    }
    if (e.target.closest('[data-import-income]')) $('#import_income').click();      // (its change reads the file again)
  });

  // The sheet's lists are filled as it opens: a copy in every row would be thousands of options in a long statement
  document.addEventListener('show.bs.offcanvas', (e) => {
    if (e.target.id !== 'txSheet') return;
    const category = $('[data-import-cat]', e.target);
    if (category) {
      const value = category.dataset.value;
      category.append($('#import-categories').content.cloneNode(true));
      if (!Array.from(category.options).some((o) => o.value === value)) category.prepend(new Option(value, value));   // new in this file
      category.value = value;
    }
    const type = $('[data-import-type]', e.target);
    if (type) {
      type.append($('#import-income-types').content.cloneNode(true));
      type.value = $(`select[name="itype_${type.dataset.importType}"]`).value;
    }
  });

  // The server takes at most 1,000 fields in a form, and a statement can have more rows than that: the ticks go as one
  // field and the sources and categories as another. (Both the import and htmx's preview read the form through this event.)
  document.addEventListener('formdata', (e) => {
    if (e.target.id !== 'import-form') return;
    const data = e.formData, picked = {};
    Array.from(data.keys()).forEach((name) => {
      if (/^(itype|cat)_/.test(name)) { picked[name] = data.get(name); data.delete(name); }
    });
    const ticked = data.getAll('include');
    if (ticked.length) data.set('include', ticked.join(','));
    if (Object.keys(picked).length) data.set('picked', JSON.stringify(picked));
  });

  document.addEventListener('htmx:afterSwap', (e) => {
    if (e.target.id !== 'import-preview' || !$('#import-check')) return;
    tableRows = byId('.import-row');
    phoneRows = byId('.import-phone .tx-row');
    const now = listed(), total = $('[data-import-total]');
    unlisted = { count: Number($('#import-count').textContent) - now.count, total: paise(total.dataset.importTotal) - now.total };
    if (isPhone()) {
      window.scrollTo(0, 0);
      $('#import-title').focus({ preventScroll: true });
    }
  });
})();

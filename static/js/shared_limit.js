/* The card's form: "Shares its limit with other cards". Shows the cards when it is on, and what they use of the limit together.
   The server decides (expenses/shared_limits.py); without this script the cards can still be ticked. */
(function () {
  'use strict';
  const box = document.getElementById('sharedLimit');
  if (!box) return;
  const form = box.closest('form');
  const on = document.getElementById('id_shares_limit');
  const limit = document.getElementById('id_credit_limit');
  const owed = document.getElementById('id_balance');
  const currency = document.getElementById('id_currency');
  const cards = box.querySelector('[data-limit-cards]');
  const sum = box.querySelector('[data-limit-sum]');
  const ticks = Array.from(box.querySelectorAll('input[name="limit_cards"]'));
  const number = value => parseFloat(String(value || '').replace(/,/g, '')) || 0;

  function money(value) {
    const cur = currency ? currency.value : '₹';
    const whole = Math.round(value * 100) / 100;
    return cur + (window.TMRMoney ? window.TMRMoney.format(String(whole), cur) : whole);
  }

  function show() {
    cards.hidden = !on.checked;
    ticks.forEach(tick => {         // (one limit is in one currency)
      const row = tick.closest('[data-limit-card]');
      const other = !!currency && row.dataset.currency !== currency.value;
      row.classList.toggle('d-none', other);
      row.classList.toggle('d-flex', !other);
      if (other) tick.checked = false;
    });
    const chosen = ticks.filter(tick => tick.checked);
    const shared = on.checked && chosen.length > 0;
    form.querySelectorAll('[data-limit-own]').forEach(el => { el.hidden = shared; });
    form.querySelectorAll('[data-limit-shared]').forEach(el => { el.hidden = !shared; });
    const whole = number(limit.value);
    sum.hidden = !shared || !whole;
    if (sum.hidden) return;
    const used = chosen.reduce((total, tick) => total + number(tick.dataset.owed), Math.max(0, number(owed.value)));
    const parts = { '[used]': used, '[limit]': whole, '[left]': Math.max(0, whole - used) };
    sum.textContent = sum.dataset.text.replace(/\[(used|limit|left)\]/g, part => money(parts[part]));
  }

  box.addEventListener('change', event => {
    const tick = event.target;
    if (tick.name === 'limit_cards' && tick.checked) {
      // the cards it shares a limit with already come along, and a limit not typed yet is theirs
      const along = (tick.dataset.with || '').split(' ');
      ticks.forEach(other => { if (along.includes(other.value)) other.checked = true; });
      if (!number(limit.value) && number(tick.dataset.limit)) {
        limit.value = tick.dataset.limit;
        limit.dispatchEvent(new Event('input', { bubbles: true }));
      }
    }
    show();
  });
  [limit, owed, currency].forEach(el => {
    if (el) ['input', 'change'].forEach(name => el.addEventListener(name, show));
  });
  window.addEventListener('pageshow', show);
  show();
})();

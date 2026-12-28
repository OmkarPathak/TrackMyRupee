/* "Your funds" on step 2 of a mutual fund account: one row per fund. A new account's balance is worked out from them;
   an existing one keeps its balance, and can be set to what was paid for the funds it holds. */
(function () {
    function init() {
        const box = document.getElementById('accountFunds');
        if (!box) return;
        const form = box.closest('form');
        const rows = document.getElementById('fundRows');
        const template = document.getElementById('fundRowTemplate');
        const json = document.getElementById('fundsJson');
        const waiting = document.getElementById('fundsUninvested');
        const label = document.getElementById('fundsUninvestedLabel');
        const balance = document.getElementById('fundsBalance');     // new accounts only
        const current = document.getElementById('id_balance');
        const useButton = document.getElementById('useFundsPaid');
        const over = document.getElementById('fundsOverBalance');
        const held = Number(box.dataset.held) || 0;
        const heldPaid = Number(box.dataset.paid) || 0;
        const type = document.getElementById('id_account_type');
        document.getElementById('fundsStep').value = '1';

        const currency = () => (document.getElementById('id_currency') || {}).value || '₹';
        const number = value => { const n = parseFloat(String(value || '').replace(/,/g, '')); return isFinite(n) && n > 0 ? n : 0; };
        const money = value => {
            const raw = String(Math.round(value));         // whole amounts, as the rest of the app shows them
            return currency() + (window.TMRMoney ? window.TMRMoney.format(raw, currency()) : raw);
        };
        const read = row => ({
            name: row.querySelector('.fund-name').value.trim(),
            scheme_code: row.dataset.code || '',
            units: row.querySelector('.fund-units').value.trim(),
            price: row.querySelector('.fund-price').value.trim(),
        });

        function update() {
            let total = 0, funds = 0;
            const data = [];
            rows.querySelectorAll('.fund-row').forEach(row => {
                const fund = read(row);
                const paid = Math.round(number(fund.units) * number(fund.price) * 100) / 100;
                total += paid;
                const parts = [];
                if (paid) parts.push(box.dataset.labelPaid.replace('{amount}', money(paid)));
                if (paid && row.dataset.nav) {
                    const worth = number(fund.units) * number(row.dataset.nav);
                    const gain = worth - paid;
                    parts.push(box.dataset.labelWorth.replace('{amount}', money(worth)) +
                               ' (' + (gain < 0 ? '−' : '+') + '\u2060' + money(Math.abs(gain)) + ')');
                }
                row.querySelector('.fund-worth').textContent = parts.join(' · ');
                if (fund.name || fund.units || fund.price) { funds += 1; data.push(fund); }
            });
            json.value = JSON.stringify(data);
            if (balance) {
                label.textContent = funds ? box.dataset.labelWaiting : box.dataset.labelOnly;
                balance.textContent = money(total + number(waiting.value));
                return;
            }
            const inAccount = parseFloat(String(current.value).replace(/,/g, '')) || 0;
            if (useButton) {
                const differs = Math.abs(inAccount - heldPaid) >= 0.5;
                document.getElementById('fundsInAccount').textContent = money(inAccount);
                useButton.classList.toggle('d-none', !differs);
                useButton.textContent = box.dataset.labelChange.replace('{amount}', money(heldPaid));
                const gap = document.getElementById('fundsGap');
                gap.classList.toggle('d-none', inAccount - heldPaid < 0.5);
                gap.textContent = box.dataset.labelMore.replace('{amount}', money(inAccount - heldPaid));
                if (differs) document.getElementById('fundsPaidSet').classList.add('d-none');
            }
            over.classList.toggle('d-none', !(held + funds) || heldPaid + total - inAccount < 0.5);
        }

        function setCode(row, code) {
            row.dataset.code = code || '';
            row.dataset.nav = '';
            update();
            if (!code) return;
            fetch(box.dataset.searchUrl.replace('search/', encodeURIComponent(code) + '/nav/'))
                .then(response => response.json())
                .then(answer => { if (row.dataset.code === code) { row.dataset.nav = answer.nav || ''; update(); } })
                .catch(() => {});       // the price only previews today's value
        }

        function search(row) {
            const input = row.querySelector('.fund-name');
            const results = row.querySelector('.fund-results');
            const q = input.value.trim();
            clearTimeout(row.timer);
            if (q.length < 2) { results.classList.remove('show'); return; }
            row.timer = setTimeout(() => {
                fetch(box.dataset.searchUrl + '?q=' + encodeURIComponent(q))
                    .then(response => response.json())
                    .then(answer => {
                        if (input.value.trim() !== q) return;
                        results.replaceChildren(...(answer.results || []).map(item => {
                            const choice = document.createElement('button');
                            choice.type = 'button';
                            choice.className = 'dropdown-item small text-wrap py-2 border-bottom';
                            choice.textContent = item.scheme_name;
                            choice.addEventListener('click', () => {
                                input.value = item.scheme_name;
                                results.classList.remove('show');
                                setCode(row, String(item.scheme_code));
                            });
                            return choice;
                        }));
                        results.classList.toggle('show', results.childElementCount > 0);
                    })
                    .catch(() => results.classList.remove('show'));
            }, 300);
        }

        function add(fund) {
            const row = template.content.firstElementChild.cloneNode(true);
            rows.appendChild(row);
            if (fund) {
                row.querySelector('.fund-name').value = fund.name || '';
                row.querySelector('.fund-units').value = fund.units || '';
                row.querySelector('.fund-price').value = fund.price || '';
                setCode(row, fund.scheme_code);
            }
            row.querySelector('.fund-name').addEventListener('input', () => { setCode(row, ''); search(row); });
            row.querySelector('.fund-remove').addEventListener('click', () => {
                row.remove();
                if (!rows.childElementCount && !held) add(); else update();
            });
        }

        let saved = [];
        try { saved = JSON.parse(box.dataset.rows); } catch (e) { /* start empty */ }
        (saved.length ? saved : held ? [] : [null]).forEach(add);
        if (useButton) useButton.addEventListener('click', () => {
            const before = parseFloat(String(current.value).replace(/,/g, '')) || 0;
            current.value = heldPaid.toFixed(2);
            current.dispatchEvent(new Event('input', { bubbles: true }));
            update();
            const done = document.getElementById('fundsPaidSet');
            done.textContent = box.dataset.labelChanged.replace('{old}', money(before)).replace('{amount}', money(heldPaid));
            done.classList.remove('d-none');
        });
        if (current && !balance) current.addEventListener('input', update);
        document.getElementById('addFundRow').addEventListener('click', () => add());
        box.addEventListener('input', update);
        document.addEventListener('click', event => {
            rows.querySelectorAll('.fund-results.show').forEach(list => {
                if (!list.parentElement.contains(event.target)) list.classList.remove('show');
            });
        });
        form.addEventListener('submit', event => {
            update();
            if (type && type.value !== 'MUTUAL_FUND') return;
            const short = Array.from(rows.querySelectorAll('.fund-row')).find(row => {
                const f = read(row);
                return (f.name || f.units || f.price) && !(f.name && number(f.units) && number(f.price));
            });
            if (!short) return;
            event.preventDefault();
            const field = !read(short).name ? '.fund-name' : !number(read(short).units) ? '.fund-units' : '.fund-price';
            const input = short.querySelector(field);
            input.setCustomValidity(box.dataset.labelIncomplete);
            input.reportValidity();
            input.addEventListener('input', () => input.setCustomValidity(''), { once: true });
        });
        update();
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();

/* Show / Hide for password fields (sign up and sign in).
   1. Phones blur the field when a button over it is tapped, which closes the keyboard and shifts the page and can swallow the tap;
      the button keeps the field focused (mousedown is cancelled) and puts the caret back.
   2. iOS Safari ignores `input.type = 'text'` on a password field that is focused or autofilled (Strong Password): the label changes
      but the dots stay. A fresh input of the new type always redraws, so the field is replaced by a copy (same name, id, classes,
      value, focus and caret). Nothing else keeps a reference to these inputs. */
(function () {
    function btnOf(e) { return e.target.closest && e.target.closest('[data-pw-toggle]'); }
    document.addEventListener('mousedown', function (e) { if (btnOf(e)) e.preventDefault(); });
    document.addEventListener('click', function (e) {
        var btn = btnOf(e);
        if (!btn) return;
        var old = btn.parentElement.querySelector('input');
        if (!old) return;
        var show = old.type === 'password';
        var hadFocus = document.activeElement === old;
        var start = old.selectionStart, end = old.selectionEnd, value = old.value;
        var next = old.cloneNode(true);
        next.type = show ? 'text' : 'password';
        next.value = value;
        // iOS: keep Safari's password suggestions out of the revealed field, and put the original attributes back when it is hidden again
        var keys = ['autocomplete', 'autocapitalize', 'autocorrect', 'spellcheck'];
        if (show) {
            var saved = {};
            keys.forEach(function (k) { saved[k] = old.getAttribute(k); });
            next.setAttribute('data-pw-saved', JSON.stringify(saved));
            next.setAttribute('autocomplete', 'off'); next.setAttribute('autocapitalize', 'off'); next.setAttribute('autocorrect', 'off'); next.setAttribute('spellcheck', 'false');
        } else {
            var back = JSON.parse(old.getAttribute('data-pw-saved') || '{}');
            keys.forEach(function (k) { if (back[k] === null || back[k] === undefined) next.removeAttribute(k); else next.setAttribute(k, back[k]); });
            next.removeAttribute('data-pw-saved');
        }
        old.parentNode.replaceChild(next, old);
        if (hadFocus) {
            next.focus();
            if (start !== null) { try { next.setSelectionRange(start, end); } catch (err) {} }
        }
        var icon = btn.querySelector('i'), label = btn.querySelector('.pw-toggle-label');
        if (icon) { icon.classList.toggle('bi-eye', !show); icon.classList.toggle('bi-eye-slash', show); }
        if (label) label.textContent = show ? btn.getAttribute('data-hide') : btn.getAttribute('data-show');
        btn.setAttribute('aria-pressed', show ? 'true' : 'false');
        btn.setAttribute('aria-label', show ? btn.getAttribute('data-hide-label') : btn.getAttribute('data-show-label'));
    });
})();

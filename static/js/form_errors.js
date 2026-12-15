/* One look for a form field that is missing or wrong, on every form.
 *
 * The browser's own bubble is in the browser's language, covers the text under the field and is not styled like the app.
 * Here the "invalid" event is caught (the form still does not submit), the message goes under the field in red,
 * and the first bad field gets focus. Server-side errors (ul.errorlist) get the same focus on load.
 * A form that wants the bubble can opt out with data-native-validation.
 */
(function () {
    'use strict';

    var t = function (s) { return typeof window.gettext === 'function' ? window.gettext(s) : s; };
    var first = null;

    function visible(el) { return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length); }

    function messageFor(el) {
        var v = el.validity;
        if (v.valueMissing) return el.tagName === 'SELECT' || el.type === 'radio' || el.type === 'checkbox' ? t('Choose an option.') : t('This field is required.');
        if (v.typeMismatch) return el.type === 'email' ? t('Enter a valid email address.') : t('Enter a valid value.');
        if (v.badInput) return t('Enter a valid number.');
        if (v.rangeUnderflow) return t('Enter a higher value.');
        if (v.rangeOverflow) return t('Enter a lower value.');
        if (v.tooShort) return t('Enter a longer value.');
        if (v.tooLong) return t('Enter a shorter value.');
        if (v.patternMismatch) return el.title || t('Enter a valid value.');
        return el.validationMessage || t('Enter a valid value.');
    }

    function show(el) {
        var err = el._tmrErr;
        if (!err) {
            err = document.createElement('div');
            err.className = 'invalid-feedback d-block';
            err.setAttribute('data-tmr-error', '');
            err.setAttribute('role', 'alert');
            el._tmrErr = err;
        }
        err.textContent = messageFor(el);
        var shown = visible(el);
        if (shown) {
            el.classList.add('is-invalid');
            var anchor = el.closest('.input-group') || el;
            anchor.insertAdjacentElement('afterend', err);
        } else {
            el.parentElement.appendChild(err);
        }
    }

    function clearFixed(form) {
        form.querySelectorAll('[data-tmr-error]').forEach(function (err) {
            var field = null;
            form.querySelectorAll('input,select,textarea').forEach(function (f) { if (f._tmrErr === err) field = f; });
            if (!field || field.checkValidity()) {
                err.remove();
                if (field) field.classList.remove('is-invalid');
            }
        });
    }

    function focusField(el) {
        if (visible(el)) {
            try { el.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
            el.scrollIntoView({ block: 'center', behavior: 'smooth' });
        } else if (el._tmrErr) {
            el._tmrErr.scrollIntoView({ block: 'center', behavior: 'smooth' });
        }
    }

    document.addEventListener('invalid', function (e) {
        var el = e.target;
        if (!el || !el.closest || el.closest('[data-native-validation]')) return;
        e.preventDefault();
        show(el);
        if (!first) {
            first = el;
            setTimeout(function () { var f = first; first = null; if (f) focusField(f); }, 0);
        }
    }, true);

    ['input', 'change', 'click'].forEach(function (type) {
        document.addEventListener(type, function (e) {
            var form = e.target && e.target.closest && e.target.closest('form');
            if (form && form.querySelector('[data-tmr-error]')) setTimeout(function () { clearFixed(form); }, 0);
        }, true);
    });

    document.addEventListener('DOMContentLoaded', function () {
        var list = document.querySelector('main ul.errorlist, form ul.errorlist');
        if (!list) return;
        var box = list.parentElement;
        var field = box && box.querySelector('input:not([type=hidden]),select,textarea');
        if (field && visible(field)) { field.classList.add('is-invalid'); focusField(field); }
        else list.scrollIntoView({ block: 'center' });
    });
}());

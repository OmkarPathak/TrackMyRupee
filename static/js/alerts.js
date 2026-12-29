/* Alerts: the bell's drawer on Home (its list is fetched when it opens), and "Remind me tomorrow" and the like, which are
   answered in place with an Undo. Used by Home and by the Notifications page. */
(function () {
    'use strict';
    if (window.__tmrAlerts) return;
    window.__tmrAlerts = true;

    // the number on the bell, and the unread dots on the bottom bar's More and inside it
    function showCount(count) {
        var bell = document.getElementById('simple-bell');
        var badge = bell && bell.querySelector('.badge');
        if (bell && count && !badge) {
            badge = document.createElement('span');
            badge.className = 'badge rounded-pill bg-danger sdx-bell-count';
            badge.setAttribute('aria-hidden', 'true');
            bell.appendChild(badge);
        }
        if (badge) {
            if (count) badge.textContent = count > 9 ? '9+' : count;
            else badge.remove();
        }
        var label = document.getElementById('notificationsSheetLabel');
        if (bell && label && !count) bell.setAttribute('aria-label', label.textContent);
        document.querySelectorAll('#notification-badge-more, #moreMenuSheet .mmt .bg-danger.rounded-circle').forEach(function (dot) { dot.hidden = !count; dot.classList.toggle('d-none', !count); });
    }

    function post(url, data) {
        return fetch(url, { method: 'POST', body: data, credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
            .then(function (response) { if (!response.ok) throw new Error(response.status); return response.json(); });
    }

    // (no connection, or the server said no) The alert stays where it is, and a message says why nothing happened
    function notSaved(form) {
        if (window.TMRToast) window.TMRToast.showToast({ plain: form.dataset.failed, tone: 'danger' }, 5000);
        else form.submit();
    }

    function answered(form, row) {
        var line = document.createElement('div');
        line.className = 'tmr-alert tmr-alert--done';
        line.setAttribute('role', 'status');
        var icon = document.createElement('i');
        icon.className = 'bi ' + form.dataset.icon;
        icon.setAttribute('aria-hidden', 'true');
        var text = document.createElement('span');
        text.textContent = form.dataset.said;
        var undo = document.createElement('button');
        undo.type = 'button';
        undo.className = 'tmr-alert__undo';
        undo.textContent = form.dataset.undo;
        undo.addEventListener('click', function () {
            var data = new FormData(form);
            data.set('do', 'undo');
            undo.disabled = true;
            post(form.action, data).then(function (reply) {
                line.replaceWith(row);
                form.querySelector('button').disabled = false;
                form.querySelector('button').focus();
                showCount(reply.count);
            }).catch(function () { undo.disabled = false; });
        });
        line.append(icon, text, undo);
        row.replaceWith(line);
        undo.focus({ preventScroll: true });
    }

    document.addEventListener('submit', function (event) {
        var form = event.target;
        if (form.matches('[data-alert-answer]')) {
            event.preventDefault();
            event.stopPropagation();
            var button = form.querySelector('button');
            var data = new FormData(form);
            button.disabled = true;
            post(form.action, data).then(function (reply) {
                answered(form, form.closest('[data-alert]'));
                showCount(reply.count);
            }).catch(function () { button.disabled = false; notSaved(form); });
        } else if (form.matches('[data-notification-read-all]')) {
            event.preventDefault();
            event.stopPropagation();
            var all = form.querySelector('button');
            all.disabled = true;
            post(form.action, new FormData(form)).then(function () {
                var sheet = document.getElementById('notificationsSheet');
                sheet.querySelectorAll('.tmr-alerts').forEach(function (part) { part.remove(); });
                sheet.querySelector('[data-notification-empty]').classList.remove('d-none');
                form.remove();
                showCount(0);
            }).catch(function () { all.disabled = false; notSaved(form); });
        }
    }, true);

    var sheet = document.getElementById('notificationsSheet');
    if (!sheet) return;
    sheet.addEventListener('show.bs.offcanvas', function () {
        fetch(sheet.dataset.src, { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(function (response) {
            // (signed out meanwhile: the answer is the sign-in page, which belongs on a page of its own)
            if (!response.ok || response.redirected) throw new Error(response.status);
            return response.text();
        }).then(function (html) {
            sheet.querySelector('[data-sheet-content]').innerHTML = html;
        }).catch(function () { window.location.href = sheet.dataset.list; });
    });
})();

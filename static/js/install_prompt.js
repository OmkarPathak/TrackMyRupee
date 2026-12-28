/* Suggests installing the app on a phone: the card on Home (components/install_card.html), the "Install app" row in More and
   the sheet with the steps (components/install_prompt.html). Opening the installed app is remembered on the account, so the
   card is not shown again in the browser. */
(function () {
    'use strict';
    var sheet = document.getElementById('installSheet');
    if (!sheet) return;
    var ua = navigator.userAgent || '';
    var ios = /iPad|iPhone|iPod/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    var phone = ios || /Android/.test(ua);
    var inApp = /Instagram|FBAN|FBAV|FB_IAB|LinkedInApp|Snapchat|Line\/|; wv\)/.test(ua);
    var standalone = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || navigator.standalone === true;
    var installed = sheet.dataset.installed === '1';
    var offer = null;              // Chrome's own install box, held until they ask for it

    function all(selector) { return Array.prototype.slice.call(document.querySelectorAll(selector)); }
    function remember(action) {
        return fetch(sheet.dataset.url, {
            method: 'POST', keepalive: true,
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': sheet.dataset.csrf },
            body: JSON.stringify({ key: 'install', action: action })
        }).catch(function () {});
    }
    function hide() { all('[data-install-card], [data-install-row]').forEach(function (el) { el.hidden = true; }); }
    function done() {
        hide();
        if (!installed) { installed = true; remember('accept'); }
    }

    if (!phone || window.Capacitor) return;
    if (standalone) { done(); return; }

    function paint() {
        all('[data-install-row]').forEach(function (el) { el.hidden = false; });
        // Android without Chrome's offer may not be able to install, or may have it installed already: no card there
        var card = !installed && (ios || inApp || offer);
        all('[data-install-card]').forEach(function (el) { el.hidden = !card; });
        all('[data-install-when]').forEach(function (el) { el.hidden = el.dataset.installWhen !== (offer ? 'prompt' : 'steps'); });
    }

    function open() {
        if (offer) {
            var box = offer;
            offer = null;                                   // the box can be shown once
            box.prompt();
            box.userChoice.then(function (choice) { if (choice.outcome === 'accepted') done(); else paint(); });
            return;
        }
        var kind = inApp ? 'inapp' : ios ? 'ios' : 'menu';
        all('[data-install-steps]').forEach(function (el) { el.hidden = el.dataset.installSteps !== kind; });
        var show = function () { window.bootstrap.Offcanvas.getOrCreateInstance(sheet).show(); };
        var more = document.getElementById('moreMenuSheet');
        if (more && more.classList.contains('show')) {      // one sheet at a time
            more.addEventListener('hidden.bs.offcanvas', show, { once: true });
            window.bootstrap.Offcanvas.getOrCreateInstance(more).hide();
        } else {
            show();
        }
    }

    window.addEventListener('beforeinstallprompt', function (e) {
        e.preventDefault();
        offer = e;
        paint();
    });
    window.addEventListener('appinstalled', done);
    document.addEventListener('click', function (e) {
        if (e.target.closest('[data-install-open]')) open();
        else if (e.target.closest('[data-install-dismiss]')) {
            all('[data-install-card]').forEach(function (el) { el.remove(); });
            remember('dismiss');
        }
    });
    paint();
})();

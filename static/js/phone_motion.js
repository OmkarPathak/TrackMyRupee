/* Pages move on a phone the way an app's screens do: deeper pages slide in from the right, forms rise from the bottom.
 *
 * The browser does the animating (cross-document view transitions, switched on in phone_shell.css); this only says which way.
 * It runs in the <head>, before the page is first drawn, because that is when the browser asks. Without support, pages simply change.
 */
(function () {
    'use strict';
    var KEY = 'tmr-phone-from';
    var root = document.documentElement;
    var here = function () { return { kind: root.dataset.phoneKind || '', depth: Number(root.dataset.phoneDepth || 0) }; };

    // The browser gives a movement up whenever it likes (a signed-out page has none, the phone is locked, another tap): not an error
    var quiet = function (move) {
        if (!move) return;
        [move.ready, move.finished, move.updateCallbackDone].forEach(function (step) { if (step) step.catch(function () {}); });
    };

    // The public pages, sign-in and the welcome steps do not move. Going there (signed out, consent withdrawn, account deleted, a
    // session that ran out) starts nothing: a movement they would have to give up is an error on that page.
    var STILL = /^\/((features|loan-emi-calculator|onboarding)\/)?$|^\/accounts\/(login|signup|logout|delete|password|confirm-email|email|inactive|reauthenticate|social|3rdparty|google)\//;
    var toStill = function (e) {
        var next = e.activation && e.activation.entry && e.activation.entry.url;
        return !!next && STILL.test(new URL(next, location.href).pathname);
    };

    window.addEventListener('pageswap', function (e) {
        quiet(e.viewTransition);
        if (e.viewTransition && toStill(e)) e.viewTransition.skipTransition();
        var from = here();
        // The loading placeholder is up (a slow connection): the next page fades in over it. Sliding would bring the old page back first
        from.waited = !!document.getElementById('skeleton-loader-overlay');
        try { sessionStorage.setItem(KEY, JSON.stringify(from)); } catch (err) { /* private mode */ }
    });

    window.addEventListener('pagereveal', function (e) {
        if (!e.viewTransition) return;
        quiet(e.viewTransition);
        var from = null, to = here(), way;
        try { from = JSON.parse(sessionStorage.getItem(KEY)); } catch (err) { /* the same */ }
        if (!from || !from.kind || !to.kind) { e.viewTransition.skipTransition(); return; }
        if (from.waited) way = 'swap';
        else if (to.kind === 'form' && from.kind !== 'form') way = 'up';
        else if (from.kind === 'form' && to.kind !== 'form') way = 'down';
        else if (to.depth > from.depth) way = 'forward';
        else if (to.depth < from.depth) way = 'back';
        else way = 'swap';
        root.dataset.phoneMotion = way;
        var done = function () { delete root.dataset.phoneMotion; };
        e.viewTransition.finished.then(done, done);
    });
})();

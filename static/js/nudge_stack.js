/* One card at a time (templates/components/nudge_stack.html). A card counts while it is in the page and not hidden: the
   reminder and install scripts decide that for theirs, after this has run, so the stack watches for it. */
(function () {
    'use strict';
    var stack = document.querySelector('[data-nudge-stack]');
    if (!stack) return;
    var closed = false, offeredInstall = false;

    function waiting() {
        var items = Array.prototype.slice.call(stack.querySelectorAll('.nudge-item')).filter(function (item) {
            var card = item.firstElementChild;
            return card && !card.hidden;
        });
        // an iPhone's reminder card only says "install first", which the install card says with the steps
        // (also once that card is closed: the same advice must not come straight back)
        offeredInstall = offeredInstall || items.some(function (item) { return item.dataset.nudge === 'install'; });
        return items.filter(function (item) {
            return !(offeredInstall && item.dataset.nudge === 'reminder' && item.firstElementChild.dataset.reminderState === 'ios-install');
        });
    }

    function paint() {
        var items = waiting();
        stack.querySelectorAll('.nudge-item').forEach(function (item) { item.classList.toggle('is-front', item === items[0]); });
        stack.querySelectorAll('.nudge-peek').forEach(function (peek, i) { peek.hidden = items.length < i + 2; });
        var count = stack.querySelector('.nudge-count');
        count.hidden = items.length < 2;
        var text = items.length < 2 ? '' : stack.dataset.countText.replace('%s', items.length);
        if (count.textContent !== text) count.textContent = text;
        stack.classList.toggle('is-empty', !items.length);
        if (closed && items[0]) {                   // keep the keyboard's place: on to the next card
            closed = false;
            var next = items[0].querySelector('.nudge-close');
            if (next && document.activeElement === document.body) next.focus({ preventScroll: true });
        }
    }

    stack.addEventListener('click', function (e) {
        var button = e.target.closest('.nudge-close');
        if (!button) return;
        closed = e.detail === 0;                   // closed from the keyboard (a tap or click needs no focus moved)
        if (button.hasAttribute('data-setup-dismiss')) {
            fetch(stack.dataset.setupUrl, {
                method: 'POST', keepalive: true,
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': stack.dataset.csrf },
                body: JSON.stringify({ step: 'dismiss_checklist' })
            }).catch(function () {});
            button.closest('.nudge-item').remove();
            return;
        }
        var key = button.dataset.nudgeClose;       // the reminder and install cards are closed by their own scripts
        if (!key) return;
        if (window.tmrPrompt) window.tmrPrompt(key, 'dismiss');
        button.closest('.nudge-item').remove();
    });
    var watch = new MutationObserver(paint), what = { subtree: true, childList: true, attributes: true, attributeFilter: ['hidden'] };
    stack.querySelectorAll('.nudge-item').forEach(function (item) { watch.observe(item, what); });
    watch.observe(stack, { childList: true });
    paint();
})();

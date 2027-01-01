/* The year heatmap on the Analytics Spending tab. It arrives over htmx after the page, so everything here listens on
   the document: switching between Spending and Entries, a tooltip on hover, and the day's total under the grid on a tap. */
(function () {
    'use strict';
    var tip = null, tipAt = 0;

    function card(el) { return el.closest ? el.closest('.anx-heat') : null; }
    function hideTip() { if (tip) { tip.remove(); tip = null; } }

    document.addEventListener('click', function (e) {
        var chip = e.target.closest && e.target.closest('.anx-heat .hm-seg-btn');
        if (chip) {
            var root = card(chip);
            root.setAttribute('data-measure', chip.getAttribute('data-measure'));
            Array.prototype.forEach.call(root.querySelectorAll('.hm-seg-btn'), function (c) {
                var on = c === chip;
                c.classList.toggle('active', on);
                c.setAttribute('aria-pressed', on ? 'true' : 'false');
            });
            return;
        }
        var cell = e.target.closest && e.target.closest('.anx-heat .hm-c[data-d]');
        if (!cell) return;
        var heat = card(cell), read = heat.querySelector('.hm-read');
        Array.prototype.forEach.call(heat.querySelectorAll('.hm-on'), function (c) { c.classList.remove('hm-on'); });
        cell.classList.add('hm-on');
        read.textContent = cell.getAttribute('data-t');
        var link = document.createElement('a');
        link.href = heat.getAttribute('data-link').split(heat.getAttribute('data-sentinel')).join(cell.getAttribute('data-d'));
        link.textContent = heat.getAttribute('data-view') + ' →';
        read.appendChild(link);
    });

    document.addEventListener('mouseover', function (e) {
        var cell = e.target.closest && e.target.closest('.anx-heat .hm-c[data-d]');
        if (!cell || !window.matchMedia('(hover: hover)').matches) return;
        hideTip();
        tip = document.createElement('div');
        tip.className = 'hm-tip';
        tip.textContent = cell.getAttribute('data-t');
        tipAt = Date.now();
        document.body.appendChild(tip);
        var box = cell.getBoundingClientRect(), w = tip.offsetWidth;
        tip.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, box.left + box.width / 2 - w / 2)) + 'px';
        tip.style.top = (box.top - tip.offsetHeight - 8) + 'px';
    });
    document.addEventListener('mouseout', function (e) {
        if (e.target.closest && e.target.closest('.anx-heat .hm-c')) hideTip();
    });
    // (a scroll that brings the square into view fires just after the pointer arrives: only a later one hides the tip)
    document.addEventListener('scroll', function () { if (tip && Date.now() - tipAt > 250) hideTip(); }, true);

    // a phone opens on the current month; the grid scrolls sideways to the rest of the year
    function openOnToday(root) {
        var heat = root.querySelector ? root.querySelector('.anx-heat') : null;
        if (!heat && root.classList && root.classList.contains('anx-heat')) heat = root;
        // Only once per heatmap: anything else finishing loading must not pull the strip away from where the person is
        if (!heat || heat.hasAttribute('data-opened')) return;
        var scroller = heat.querySelector('.hm-scroll');
        if (!scroller || !scroller.clientWidth) return;      // not on screen yet (a phone opens it from "Look closer")
        heat.setAttribute('data-opened', '');
        var grid = heat.querySelector('.hm-grid');
        var column = parseInt(heat.getAttribute('data-today-column'), 10) || 0;
        var first = grid && grid.children[8 * column];
        if (first && scroller.scrollWidth > scroller.clientWidth) {
            scroller.scrollLeft = Math.max(0, first.offsetLeft + 70 - scroller.clientWidth);
        }
    }
    document.body.addEventListener('htmx:afterSettle', function (e) { openOnToday(document); });
    document.addEventListener('tmr:screen-opened', function () { openOnToday(document); });
})();

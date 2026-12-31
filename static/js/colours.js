/* The colour picker in Settings > Profile. A tap colours the app at once, spreading from the drawing that was tapped, and is saved
   to the account; the last choice wins however quickly they follow each other. If it cannot be saved, the saved one comes back. */
(function () {
    'use strict';
    var card = document.getElementById('colours-setting');
    if (!card) return;
    var saved = card.querySelector('input:checked').value, wanted = saved, busy = false;

    function show(key) {
        var radio = card.querySelector('input[value="' + key + '"]');
        radio.checked = true;
        window.tmrReveal(radio.nextElementSibling.querySelector('circle'), function () { window.tmrColours(key, radio.dataset.day); });
    }
    function save() {
        if (busy || wanted === saved || !card.dataset.save) return;      // (the shared demo account can look, but nothing is kept)
        busy = true;
        var sent = wanted;
        fetch(card.dataset.save, { method: 'POST', credentials: 'same-origin', keepalive: true, body: new URLSearchParams({ colour_theme: sent }),
            headers: { 'X-CSRFToken': card.querySelector('[name=csrfmiddlewaretoken]').value, 'X-Requested-With': 'XMLHttpRequest' } })
            .then(function (answer) { if (!answer.ok || answer.redirected) throw new Error(answer.status); saved = sent; })
            .catch(function () {
                if (wanted !== sent) return;                    // (they have already chosen another one: that is tried next)
                wanted = saved;
                show(saved);
                window.TMRToast.showToast({ plain: card.dataset.failed, tone: 'danger' }, 5000);
            })
            .then(function () { busy = false; save(); });
    }
    card.addEventListener('change', function (e) {
        if (e.target.name !== 'colour_theme') return;
        wanted = e.target.value;
        show(wanted);
        save();
    });
})();

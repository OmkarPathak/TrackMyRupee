/* Required fields show a red * after their label, on every add/edit form and modal form, so the marker is not left to each template.
   A field counts as required when its input has the required attribute; labels that already carry a * are left alone. */
(function () {
  function mark(root) {
    (root || document).querySelectorAll('.tmr-form label[for], .modal label[for]').forEach(function (label) {
      if (label.querySelector('.text-danger, .tmr-req') || label.textContent.indexOf('*') !== -1) return;
      var field = document.getElementById(label.getAttribute('for'));
      if (!field || !field.required || field.type === 'hidden') return;
      var star = document.createElement('span');
      star.className = 'tmr-req';   // not text-danger: pages read that class as "this step has an error" (the account form's step jump)
      star.setAttribute('aria-hidden', 'true');
      star.textContent = '*';
      label.appendChild(document.createTextNode(' '));
      label.appendChild(star);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { mark(); });
  else mark();
  document.addEventListener('shown.bs.modal', function (e) { mark(e.target); });
})();

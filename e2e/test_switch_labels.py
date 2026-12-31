"""The switches of the subscription form sit beside the text that names them, never over it."""
from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from expenses.models import RecurringTransaction

# every switch of the form that has text behind it, with all of its steps and options shown
COVERED = """() => {
    document.querySelectorAll('.wizard-step-content, #monthlyOptionsGroup').forEach(el => { el.classList.remove('d-none'); el.style.display = 'block'; });
    const switches = [...document.querySelectorAll('.form-switch.d-flex input')];
    return {seen: switches.length, covered: switches.filter(input => {
        const at = input.getBoundingClientRect(), text = document.createRange();
        return [...input.closest('.form-switch').querySelectorAll('label, .form-text')].some(el => {
            text.selectNodeContents(el);
            return [...text.getClientRects()].some(r => r.right > at.left && r.left < at.right && r.bottom > at.top && r.top < at.bottom);
        });
    }).map(input => input.id)};
}"""


class SwitchLabelTests(E2ETestCase):
    def test_no_switch_covers_its_text(self):
        user = make_user('switches')
        plan = RecurringTransaction.objects.create(user=user, transaction_type='EXPENSE', amount=299, description='Airtel', category='Bills',
                                                   account=make_account(user, 'HDFC Bank', balance=9000), frequency='MONTHLY',
                                                   start_date=timezone.localdate())
        for phone in (True, False):
            page = self.new_page(user, phone=phone)
            for path in (reverse('recurring-create'), reverse('recurring-edit', args=[plan.uuid])):
                for width in ((360, 390) if phone else (900, 1280)):
                    page.set_viewport_size({'width': width, 'height': 900})
                    self.open(page, path)
                    self.assertEqual(page.evaluate(COVERED), {'seen': 4, 'covered': []}, (path, width))

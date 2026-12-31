"""The sheet that sets one category's limit, saved before it has finished sliding in."""
from decimal import Decimal

from django.urls import reverse

from expenses.models import Category

from .base import E2ETestCase, make_user


class BudgetSheetTests(E2ETestCase):
    def test_saving_while_the_sheet_still_opens_closes_it(self):
        user = make_user()
        Category.objects.create(user=user, name='Travel', limit=Decimal(3000))
        for phone in (True, False):
            page = self.new_page(user, phone=phone)
            page.emulate_media(reduced_motion='no-preference')
            self.open(page, reverse('budget'))
            page.evaluate("""() => {
                document.querySelector('[data-bdx-cat][data-name="Travel"] [data-bdx-edit]').click();
                document.getElementById('bdx-amount').value = '4500';
                document.getElementById('bdx-save').click();
            }""")
            page.wait_for_timeout(200)
            page.wait_for_selector('#bdx-sheet', state='hidden')
            self.wait_until(lambda: not page.evaluate("() => document.body.classList.contains('modal-open')"))
            page.close()

"""Money moved into an NPS with a principal typed on it: the app asks if it is that money, right after it is moved."""
import os
from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from e2e import test_money_sheet as sheets

ASK = '#principal-question'


class PrincipalQuestionTests(E2ETestCase):
    menu, read, save = (getattr(sheets.MoneySheetTests, name) for name in ('menu', 'read', 'save'))

    def setUp(self):
        super().setUp()
        self.user = make_user('saver')
        self.bank = make_account(self.user, 'HDFC', 'SAVINGS_ACCOUNT', 500000)
        self.nps = make_account(self.user, 'My NPS', 'NPS', 0, deposit_principal=D('100000'))

    def pay(self, amount, days_ago=0):
        from expenses.models import Transfer
        return Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.nps, amount=D(amount),
                                       date=timezone.localdate() - timedelta(days=days_ago))

    def shot(self, page, name):
        if os.environ.get('SHOTS'):
            page.screenshot(path=f"{os.environ['SHOTS']}/{name}.png")

    def test_it_is_asked_as_soon_as_the_money_is_moved(self):
        for phone, answer, worth in ((True, 'part', '1,00,000'), (False, 'new', '1,60,000')):
            with self.subTest(answer):
                from expenses.models import Transfer
                for old in Transfer.objects.all():
                    old.delete()
                page = self.new_page(self.user, phone=phone)
                self.open(page, reverse('home'))
                self.menu(page, 'move', phone)
                self.read(page, '60000 hdfc to my nps')
                self.save(page)
                page.wait_for_url(f'**{reverse("account-detail", args=[self.nps.uuid])}**')
                page.wait_for_selector(ASK)
                self.assertIn('₹60,000 part of the ₹1,00,000', page.inner_text(ASK))
                self.assertIn(worth, page.inner_text(f'{ASK} [data-worth="{answer}"]'))
                page.wait_for_timeout(500)
                self.shot(page, f'ask_{"p" if phone else "d"}')
                box = page.locator(f'{ASK} [data-principal="{answer}"]').bounding_box()
                self.assertLess(box['height'], 35)                        # (no taller than the app's other buttons)
                self.assertLess(page.locator('.tmr-toast__btn').first.bounding_box()['height'], 32)
                look = '''s => { const c = getComputedStyle(document.querySelector(s)); return [c.borderTopWidth, c.fontWeight, c.fontSize]; }'''
                self.assertEqual(page.evaluate(look, '.tmr-toast__btn'), page.evaluate(look, f'{ASK} [data-principal="{answer}"]'))
                page.click(f'{ASK} [data-principal="{answer}"]')
                page.wait_for_selector('[href="?principal=change#principal-question"]')
                self.assertEqual(page.locator(ASK).count(), 0)
                self.assertIn(worth, page.inner_text('[data-roll="balance"]'))

    def test_several_are_ticked_on_a_list_and_can_be_changed(self):
        self.pay('60000', 2)
        self.pay('50000', 1)
        from expenses.models import Account
        Account.objects.filter(pk=self.nps.pk).update(created_at=timezone.now() - timedelta(days=9))
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('account-list'))
        self.shot(page, 'list_p')
        page.click('[data-principal-row] a')
        page.wait_for_selector(ASK)
        page.wait_for_timeout(500)
        self.shot(page, 'several_p')
        page.click(f'{ASK} label:has-text("60,000")')
        page.click(f'{ASK} [data-principal="save"]')
        page.click('[href="?principal=change#principal-question"]')
        page.wait_for_selector(ASK)
        self.assertEqual(page.locator(f'{ASK} input[type=checkbox]:checked').count(), 1)
        self.assertIn('1,50,000', page.inner_text('[data-roll="balance"]'))
        page.click(f'{ASK} label:has-text("50,000")')
        page.click(f'{ASK} [data-principal="save"]')
        page.wait_for_selector('[href="?principal=change#principal-question"]')
        page.wait_for_function("""document.querySelector('[data-roll="balance"]').textContent.includes('1,10,000')""")
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth - innerWidth'), 0)

"""Year in Review ("Wrapped") in a real browser: moving through the cards, the keyboard, the share sheet's focus,
and the one-time hint on a phone."""
from datetime import date

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user

YEAR = timezone.localdate().year - 1


def build_year(user):
    from decimal import Decimal

    from expenses.models import Expense
    bank = make_account(user, 'Bank', 'SAVINGS_ACCOUNT', 200000)
    for month in range(1, 9):
        for day in (3, 11, 19):
            Expense.objects.create(user=user, account=bank, category='Food' if day != 11 else 'Bills', amount=Decimal(150 * month),
                                   base_amount=Decimal(150 * month), currency='₹', date=date(YEAR, month, day),
                                   description='Corner cafe')


class WrappedTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user('wrapped-user')
        build_year(self.user)

    def open_wrapped(self, phone):
        page = self.new_page(self.user, phone=phone)
        self.open(page, reverse('year_in_review', args=[YEAR]))
        page.wait_for_selector('.wr-card.on')
        return page

    def current(self, page):
        return page.evaluate("Array.from(document.querySelectorAll('.wr-card')).findIndex(c => c.classList.contains('on'))")

    def test_space_moves_on_but_presses_a_focused_button_instead(self):
        page = self.open_wrapped(phone=False)
        page.keyboard.press('Space')
        self.assertEqual(self.current(page), 1)
        page.focus('#wrShare')
        page.keyboard.press('Space')
        self.assertEqual(self.current(page), 1, 'Space on the Share button must not advance the card')
        page.wait_for_selector('#wrSheet.open')

    def test_the_share_sheet_takes_focus_keeps_it_and_gives_it_back(self):
        page = self.open_wrapped(phone=False)
        page.focus('#wrShare')
        page.keyboard.press('Enter')
        page.wait_for_selector('#wrSheet.open')
        self.assertTrue(page.evaluate("document.getElementById('wrSheet').contains(document.activeElement)"))
        for _ in range(14):                                   # more presses than the sheet has controls: focus stays in it
            page.keyboard.press('Tab')
            self.assertTrue(page.evaluate("document.getElementById('wrSheet').contains(document.activeElement)"))
        page.keyboard.press('Shift+Tab')
        self.assertTrue(page.evaluate("document.getElementById('wrSheet').contains(document.activeElement)"))
        page.keyboard.press('Escape')
        page.wait_for_selector('#wrSheet:not(.open)', state='attached')
        self.assertEqual(page.evaluate('document.activeElement.id'), 'wrShare')

    def test_a_phone_sees_the_tap_hint_once(self):
        page = self.open_wrapped(phone=True)
        self.assertTrue(page.is_visible('#wrHint'))
        page.click('#wrDeck', position={'x': 300, 'y': 200})
        self.assertEqual(self.current(page), 1)
        self.assertEqual(page.locator('#wrHint').count(), 0)
        self.open(page, reverse('year_in_review', args=[YEAR]))
        page.wait_for_selector('.wr-card.on')
        self.assertEqual(page.locator('#wrHint').count(), 0, 'it is shown only the first time')

    def test_a_desktop_does_not_see_the_hint(self):
        page = self.open_wrapped(phone=False)
        self.assertFalse(page.is_visible('#wrHint'))

    def test_a_year_nobody_tracked_goes_to_the_nearest_one(self):
        page = self.new_page(self.user)
        self.open(page, reverse('year_in_review', args=[1999]))
        self.assertTrue(page.url.endswith(reverse('year_in_review', args=[YEAR])))

    def test_sharing_makes_an_image_from_files_served_by_the_app(self):
        page = self.open_wrapped(phone=False)
        outside = []
        page.on('request', lambda r: outside.append(r.url) if 'html2canvas' in r.url and not r.url.startswith(self.live_server_url) else None)
        page.click('#wrShare')
        page.wait_for_selector('#wrSheet.open')
        with page.expect_download(timeout=60000) as download:
            page.click('#wrDownload')
        self.assertTrue(download.value.suggested_filename.endswith('.png'))
        self.assertEqual(outside, [])
        self.assertEqual(page.locator('script[src*="chart-4.4.7"]').count(), 0)

    def test_the_top_bar_keeps_the_close_button_on_the_left_of_the_title(self):
        page = self.open_wrapped(phone=True)
        box = page.evaluate("""(() => { const a = document.getElementById('wrClose').getBoundingClientRect();
            const t = document.querySelector('.wr-bar strong').getBoundingClientRect();
            return {left: a.left, top: a.top, titleTop: t.top, bg: getComputedStyle(document.getElementById('wrClose').firstElementChild).backgroundColor}; })()""")
        self.assertLess(box['left'], 40)                              # at the left edge, not centred
        self.assertAlmostEqual(box['top'] + 20, box['titleTop'] + 10, delta=12)     # on the same row as the title
        self.assertEqual(box['bg'], 'rgba(0, 0, 0, 0)')               # no box behind the cross

    def go_to(self, page, card):
        index = page.evaluate("name => Array.from(document.querySelectorAll('.wr-card')).findIndex(c => c.dataset.card === name)", card)
        self.assertGreaterEqual(index, 0, f'no {card} card')
        page.evaluate("i => document.querySelectorAll('#wrProgress button')[i].click()", index)
        return index

    def test_tapping_a_day_shows_it_and_does_not_turn_the_card(self):
        page = self.open_wrapped(phone=True)
        index = self.go_to(page, 'days')
        page.locator('.wr-card.on .wr-sq[data-t][data-a]').first.click()
        self.assertEqual(self.current(page), index)
        self.assertIn('₹', page.inner_text('#wrDayRead'))
        page.locator('.wr-card.on .wr-heat b').first.click()           # a label: nothing happens either
        self.assertEqual(self.current(page), index)
        page.locator('#wrDeck').click(position={'x': 300, 'y': 450})   # elsewhere on the card it still turns
        self.assertEqual(self.current(page), index + 1)

    def test_the_day_strip_fits_inside_its_card(self):
        page = self.open_wrapped(phone=True)
        self.go_to(page, 'days')
        box = page.evaluate("""(() => { const card = document.querySelector('.wr-card.on').getBoundingClientRect();
            const heat = document.querySelector('.wr-card.on .wr-heat').getBoundingClientRect();
            const foot = document.querySelector('.wr-card.on .wr-foot').getBoundingClientRect();
            return {cardBottom: card.bottom, heatBottom: heat.bottom, footTop: foot.top, cardRight: card.right, heatRight: heat.right}; })()""")
        self.assertLess(box['heatBottom'], box['footTop'])
        self.assertLess(box['heatRight'], box['cardRight'])

    def test_sharing_every_card_leaves_the_day_strip_out(self):
        page = self.open_wrapped(phone=False)
        names = []
        page.on('download', lambda d: names.append(d.suggested_filename))
        page.click('#wrShare')
        page.check('#wrAll')
        page.click('#wrDownload')
        page.wait_for_function("document.getElementById('wrStatus').textContent.length > 0 && !/…/.test(document.getElementById('wrStatus').textContent)", timeout=90000)
        page.wait_for_timeout(1500)
        self.assertTrue(any(n.endswith('-months.png') for n in names), names)
        self.assertFalse(any('-days' in n for n in names), names)

    def test_sharing_the_day_strip_alone_says_why_nothing_was_made(self):
        page = self.open_wrapped(phone=False)
        self.go_to(page, 'days')
        page.click('#wrShare')
        names = []
        page.on('download', lambda d: names.append(d.suggested_filename))
        page.click('#wrDownload')
        page.wait_for_function("document.getElementById('wrStatus').textContent.length > 0")
        self.assertIn('only for you', page.inner_text('#wrStatus'))
        self.assertEqual(names, [])


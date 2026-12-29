"""Days filled: the coins on the Calendar, the week on the Simple dashboard, "spent nothing", and adding on a blank day."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user


class DaysFilledTests(E2ETestCase):
    def setUp(self):
        super().setUp()
        from expenses.models import Expense, UserProfile
        self.today = timezone.localdate()
        self.user = make_user('day-filler')
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        # someone who joined the day before yesterday has one blank day: yesterday
        type(self.user).objects.filter(pk=self.user.pk).update(date_joined=timezone.now() - timedelta(days=2))
        bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 5000)
        self.blank = self.today - timedelta(days=1)
        for day in (self.today, self.today - timedelta(days=2)):
            Expense.objects.create(user=self.user, category='Food', amount=Decimal('275'), base_amount=Decimal('275'), currency='₹',
                                   date=day, account=bank, description='Filter coffee')

    def test_saying_nothing_was_spent_fills_the_day_on_both_pages(self):
        page = self.new_page(self.user)
        self.open(page, reverse('home'))
        page.wait_for_selector('#simple-calendar [data-ask]:not([hidden])')
        before = page.inner_text('#simple-calendar [data-filled]')
        page.click('#simple-calendar [data-ask-nothing]')
        page.wait_for_selector('#simple-calendar [data-ask]', state='hidden')
        if self.blank.month == self.today.month:
            self.assertNotEqual(page.inner_text('#simple-calendar [data-filled]'), before)

        self.open(page, reverse('calendar-month', args=[self.blank.year, self.blank.month]))
        cell = f'[data-date="{self.blank.isoformat()}"]'
        page.wait_for_selector(f'{cell} .cal-coin.is-nothing')
        page.click(cell)
        page.click('#cal-day-panel [data-ask-undo]')
        page.wait_for_selector(f'{cell} .cal-coin.is-blank')
        self.assertTrue(page.is_visible('#cal-day-panel [data-ask-nothing]'))

    def test_a_mark_kept_in_the_browser_by_the_old_version_moves_to_the_account(self):
        from expenses.models import NothingSpentDay
        page = self.new_page(self.user)
        self.open(page, reverse('home'))
        page.evaluate("([key, day]) => localStorage.setItem(key, JSON.stringify([day]))", [f'tmr_nothing_spent:{self.user.pk}', self.blank.isoformat()])
        self.open(page, reverse('home'))
        page.wait_for_selector('#simple-calendar:not([aria-busy])')
        self.assertTrue(NothingSpentDay.objects.filter(user=self.user, date=self.blank).exists())
        self.assertIsNone(page.evaluate("key => localStorage.getItem(key)", f'tmr_nothing_spent:{self.user.pk}'))

    def test_a_mark_that_cannot_be_saved_is_not_shown_as_saved(self):
        page = self.new_page(self.user)
        self.open(page, reverse('calendar-month', args=[self.blank.year, self.blank.month]))
        page.route('**/api/day-check/nothing/', lambda route: route.abort())
        cell = f'[data-date="{self.blank.isoformat()}"]'
        page.click(cell)
        page.click('#cal-day-panel [data-ask-nothing]')
        page.wait_for_selector('.tmr-toast--danger')
        page.wait_for_selector(f'{cell} .cal-coin.is-blank')

    def test_a_day_tapped_early_is_not_replaced_by_today(self):
        if self.blank.month != self.today.month:
            self.skipTest('on the 1st the month shown does not load a day by itself')
        page = self.new_page(self.user)
        held = []
        today = reverse('calendar-day', args=[self.today.year, self.today.month, self.today.day])
        page.route(f'**{today}*', lambda route: held.append(route))  # today's details, asked for on load, are slow to arrive
        self.open(page, reverse('calendar-month', args=[self.blank.year, self.blank.month]))
        page.click(f'[data-date="{self.blank.isoformat()}"]')
        page.wait_for_selector('#cal-day-panel [data-ask-nothing]')
        self.assertTrue(held)
        for route in held:
            route.continue_()
        page.wait_for_load_state('networkidle')
        page.wait_for_timeout(500)                       # long enough for a late answer to have been put in
        self.assertTrue(page.is_visible('#cal-day-panel [data-ask-nothing]'))


class DayDrawerTests(E2ETestCase):
    """The drawer: "How was today?", and adding an expense from Home, the + menu and the reminder."""

    def setUp(self):
        super().setUp()
        from expenses.models import Category, Expense, UserProfile
        self.today = timezone.localdate()
        self.user = make_user('day-drawer')
        UserProfile.objects.filter(user=self.user).update(dashboard_view='SIMPLE')
        type(self.user).objects.filter(pk=self.user.pk).update(date_joined=timezone.now() - timedelta(days=2))
        self.bank = make_account(self.user, 'HDFC Savings', 'SAVINGS_ACCOUNT', 5000)
        for name in ('Food', 'Transport'):
            Category.objects.get_or_create(user=self.user, name=name)
        self.blank = self.today - timedelta(days=1)
        Expense.objects.create(user=self.user, category='Food', amount=Decimal('275'), base_amount=Decimal('275'), currency='₹',
                               date=self.today - timedelta(days=2), account=self.bank, description='Filter coffee')

    def expenses(self, day):
        from expenses.models import Expense
        return Expense.objects.filter(user=self.user, date=day)

    def fill(self, page, amount, description):
        """The whole form, by hand."""
        page.click('#tmr-day-drawer #tmr-manual')
        page.wait_for_selector('#tmr-day-drawer #tmr-state-b:not([hidden])')
        page.fill('#tmr-day-drawer #tmr-amount', amount)
        page.fill('#tmr-day-drawer #tmr-description', description)
        self.set_select(page, '#tmr-category', 'Food')

    def view(self, page, name):
        page.wait_for_selector(f'#tmr-day-drawer.show [data-view="{name}"]:not([hidden])')

    def test_plus_add_expense_on_a_phone_opens_the_drawer_over_the_page(self):
        page = self.new_page(self.user, phone=True)
        path = reverse('expense-list')
        self.open(page, path)
        page.click('#global-fab')
        page.click('#addActionsSheet.show [data-day-drawer]')
        self.view(page, 'add')
        self.assertFalse(page.is_visible('#addActionsSheet'))
        self.assertIn(path, page.url)
        for field in ('amount', 'date', 'description', 'category', 'account', 'payment'):
            self.assertEqual(page.locator(f'#tmr-day-drawer [data-field="{field}"]').count(), 1)
        self.fill(page, '240', 'Dinner')
        page.click('#tmr-day-drawer #tmr-add')
        self.view(page, 'done')                                         # the day's first entry
        self.assertEqual(self.expenses(self.today).get().description, 'Dinner')
        with page.expect_navigation():
            page.click('#tmr-day-drawer [data-done-foot] [data-bs-dismiss]')
        self.assertIn(path, page.url)
        page.locator(':text("Dinner"):visible').first.wait_for()

    def test_a_tap_while_the_drawer_is_still_loading_opens_it(self):
        """The form's markup is on the page before its script has arrived: that is not the New Expense page."""
        page = self.new_page(self.user, phone=True)
        waiting, held = [], [True]
        # (on the context: once the service worker has the page, it is the one that asks for scripts, and the page's own routes miss that)
        page.context.route('**/expense_composer.js*', lambda route: waiting.append(route) if held else route.continue_())
        path = reverse('expense-list')
        self.open(page, path)
        page.click('#global-fab')
        page.wait_for_selector('#tmr-day-drawer #tmr-composer', state='attached')
        page.click('#addActionsSheet.show [data-day-drawer]')
        self.wait_until(lambda: waiting, 'the script was never asked for')
        held.clear()
        for route in waiting:
            route.continue_()
        self.view(page, 'add')
        self.assertIn(path, page.url)

    def test_adding_to_a_day_that_has_something_closes_with_the_usual_message(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('home'))
        for description in ('First', 'Second'):
            page.click('#global-fab')
            page.click('#addActionsSheet.show [data-day-drawer]')
            self.view(page, 'add')
            self.fill(page, '100', description)
            page.click('#tmr-day-drawer #tmr-add')
            if description == 'First':
                self.view(page, 'done')
                with page.expect_navigation():
                    page.click('#tmr-day-drawer .btn-close-drawer')
        page.wait_for_selector('.tmr-toast:has-text("Added")')
        self.assertFalse(page.is_visible('#tmr-day-drawer'))
        self.assertEqual(self.expenses(self.today).count(), 2)

    def test_home_add_one_is_for_the_blank_day_and_cancel_leaves_it_alone(self):
        page = self.new_page(self.user)
        self.open(page, f"{reverse('home')}?checkin={self.blank.isoformat()}")
        self.view(page, 'ask')
        self.assertNotIn('checkin', page.url)
        page.click('#tmr-day-drawer [data-add]')
        self.view(page, 'add')
        page.click('#tmr-day-drawer #tmr-manual')
        self.assertTrue(page.is_checked('#tmr-day-drawer input[name="tmr-date"][value="yesterday"]'))
        page.click('#tmr-day-drawer #tmr-cancel')
        self.view(page, 'ask')
        self.assertFalse(self.expenses(self.blank).exists())

    def test_save_and_add_another_then_done(self):
        page = self.new_page(self.user)
        self.open(page, f"{reverse('home')}?checkin={self.today.isoformat()}&add=1")
        self.view(page, 'add')
        self.fill(page, '20', 'Chai')
        page.click('#tmr-day-drawer #tmr-add-another')
        page.wait_for_selector('#tmr-day-drawer [data-added]:not([hidden])')
        self.fill(page, '80', 'Auto')                                   # the quick line and the manual link are both back
        page.click('#tmr-day-drawer #tmr-add-another')
        page.wait_for_selector('#tmr-day-drawer [data-added-text]:has-text("2 expenses added")')
        page.click('#tmr-day-drawer [data-added-undo]')
        page.wait_for_selector('#tmr-day-drawer [data-added-text]:has-text("1 expense added")')
        page.click('#tmr-day-drawer #tmr-state-a [data-cancel]')                  # reads Done
        self.view(page, 'done')
        self.assertEqual([e.description for e in self.expenses(self.today)], ['Chai'])

    def test_spent_nothing_then_undo_from_the_reminder(self):
        from expenses.models import NothingSpentDay
        self.set_profile(prompt_state={'reminder': {'accepted': True}})     # (or it would be asked about before the blank day)
        page = self.new_page(self.user, phone=True)
        self.open(page, f"{reverse('day-check')}?day={self.today.isoformat()}")
        self.view(page, 'ask')
        page.click('#tmr-day-drawer [data-nothing]')
        self.view(page, 'done')
        self.assertTrue(NothingSpentDay.objects.filter(user=self.user, date=self.today).exists())
        page.click('#tmr-day-drawer [data-blank-nothing]')                        # yesterday was blank too
        page.wait_for_selector('#tmr-day-drawer [data-blank]', state='hidden')
        self.assertEqual(NothingSpentDay.objects.filter(user=self.user).count(), 2)
        page.click('#tmr-day-drawer [data-undo]')
        self.view(page, 'ask')
        self.assertEqual(NothingSpentDay.objects.filter(user=self.user).count(), 1)

    def asking_page(self, granted):
        """A phone where notifications can be asked for (a headless browser refuses them), and where allowing them is recorded."""
        page = self.new_page(self.user, phone=True)
        page.add_init_script("Object.defineProperty(Notification, 'permission', { get: () => 'default' });")
        self.open(page, f"{reverse('day-check')}?day={self.today.isoformat()}")
        self.view(page, 'ask')
        page.evaluate('''granted => {
            window.IS_WEBPUSH_SUBSCRIBED = granted;
            window.TMRReminder.enable = () => { window.IS_WEBPUSH_SUBSCRIBED = true; return Promise.resolve(); };
        }''', granted)
        page.click('#tmr-day-drawer [data-nothing]')
        self.view(page, 'done')
        return page

    def set_profile(self, **fields):
        from expenses.models import UserProfile
        UserProfile.objects.filter(user=self.user).update(**fields)
        self.user = type(self.user).objects.get(pk=self.user.pk)         # (a stale cached profile would be saved back on sign-in)

    def profile(self):
        from expenses.models import UserProfile
        return UserProfile.objects.get(user=self.user)

    def answer_prompt(self, page, selector):
        """Tap, and wait until the account has the answer."""
        with page.expect_response(lambda r: r.url.endswith(reverse('prompt-state'))):
            page.click(selector)
        page.wait_for_load_state('networkidle')

    def test_turning_the_reminder_on_from_the_drawer(self):
        self.set_profile(reminder_amounts=False)
        page = self.asking_page(granted=False)
        self.assertTrue(page.is_visible('#tmr-day-drawer [data-remind-on]'))
        self.assertFalse(page.is_visible('#tmr-day-drawer [data-blank]'))          # one question at a time
        self.answer_prompt(page, '#tmr-day-drawer [data-remind-on]')
        page.wait_for_selector('#tmr-day-drawer [data-remind-when="on"]:not([hidden])')
        self.assertFalse(page.is_checked('#tmr-day-drawer [data-amounts]'))
        self.answer_prompt(page, '#tmr-day-drawer [data-amounts]')
        self.wait_until(lambda: self.profile().reminder_amounts, 'the amounts switch was not saved')      # (turning it on sends two answers of its own)
        self.assertTrue(self.profile().prompt_state['reminder']['accepted'])

    def test_answers_given_quickly_are_saved_in_order_on_a_slow_connection(self):
        self.set_profile(reminder_amounts=True)
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('home'))
        # the first request is the slow one: sent side by side, "off" would arrive after "on"
        page.evaluate('''() => { const real = window.fetch; let n = 0; window.arrived = [];
            window.fetch = (url, o) => new Promise(done => setTimeout(done, n++ ? 0 : 600))
                .then(() => { window.arrived.push(JSON.parse(o.body).value); return real(url, o); });
            window.tmrPrompt('reminder_amounts', 'choice', 'off'); window.tmrPrompt('reminder_amounts', 'choice', 'on'); }''')
        page.wait_for_function('window.arrived.length === 2')
        self.assertEqual(page.evaluate('window.arrived'), ['off', 'on'])

    def test_not_now_is_remembered_and_the_question_goes(self):
        page = self.asking_page(granted=False)
        self.answer_prompt(page, '#tmr-day-drawer [data-remind-when="ask"] [data-remind-later]')
        page.wait_for_selector('#tmr-day-drawer [data-remind]', state='hidden')
        self.assertEqual(self.profile().prompt_state['reminder']['n'], 1)
        self.assertEqual(page.evaluate("document.activeElement.hasAttribute('data-finish')"), True)

    def test_showing_amounts_is_asked_about_once(self):
        from expenses.models import Category
        food = Category.objects.get(user=self.user, name='Food')
        food.limit = Decimal('90000')
        food.save()
        self.set_profile(reminder_amounts=False, prompt_state={'reminder': {'accepted': True}})
        page = self.asking_page(granted=True)
        if not page.is_visible('#tmr-day-drawer [data-tomorrow-row]'):
            self.assertEqual((self.today + timedelta(days=1)).day, 1)    # no figure to give as an example on a month's last day
            return
        self.assertIn(page.inner_text('#tmr-day-drawer [data-tomorrow]'), page.inner_text('#tmr-day-drawer [data-amounts-example]'))
        self.answer_prompt(page, '#tmr-day-drawer [data-amounts-yes]')
        self.assertTrue(self.profile().reminder_amounts)
        self.assertEqual(self.profile().prompt_state['reminder_amounts']['choice'], 'on')

    def test_todays_note_is_in_the_drawer_and_then_on_home(self):
        with self.settings(INSIGHTS_ENGINE_MODE='on'):
            from expenses.models import NothingSpentDay
            first = self.today.replace(day=1)
            NothingSpentDay.objects.bulk_create([NothingSpentDay(user=self.user, date=first + timedelta(days=n))
                                                 for n in range(3) if first + timedelta(days=n) < self.today - timedelta(days=2)])
            page = self.asking_page(granted=True)
            if not page.is_visible('#tmr-day-drawer [data-daily]'):
                self.assertLess(self.today.day, 6)                       # early in a month there may be nothing to say yet
                return
            told = page.inner_text('#tmr-day-drawer [data-daily-text]')
            page.click('#tmr-day-drawer [data-finish]')
            page.wait_for_selector('#simple-note')
            self.assertEqual(page.inner_text('#simple-note .sdx-note-text'), told)

    def test_escape_closes_an_open_list_before_the_drawer(self):
        page = self.new_page(self.user)
        self.open(page, f"{reverse('home')}?checkin={self.today.isoformat()}&add=1")
        self.view(page, 'add')
        page.click('#tmr-day-drawer #tmr-manual')
        page.click('#tmr-day-drawer [data-field="category"] .searchable-select-btn')
        page.wait_for_selector('#tmr-day-drawer .searchable-select-dropdown.show')
        page.keyboard.press('Escape')
        page.wait_for_selector('#tmr-day-drawer .searchable-select-dropdown.show', state='hidden')
        self.view(page, 'add')
        page.keyboard.press('Escape')
        page.wait_for_selector('#tmr-day-drawer', state='hidden')

    def test_closing_the_plus_menu_while_the_drawer_loads_leaves_the_link_working(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('home'))
        held = []
        page.route('**/day-check/drawer/', lambda route: held.append(route))
        with page.expect_request('**/day-check/drawer/'):
            page.click('#global-fab')
        page.click('#addActionsSheet.show [data-day-drawer]')
        page.locator('.offcanvas-backdrop').click(position={'x': 10, 'y': 10})
        page.wait_for_selector('#addActionsSheet', state='hidden')
        held[0].continue_()
        page.wait_for_function("!document.querySelector('[data-day-drawer][aria-busy]')")
        self.assertFalse(page.is_visible('#tmr-day-drawer'))
        page.click('#global-fab')
        page.click('#addActionsSheet.show [data-day-drawer]')
        self.view(page, 'add')

    def test_undo_in_the_drawer_puts_the_balance_back_in_the_form(self):
        page = self.new_page(self.user)
        self.open(page, f"{reverse('home')}?checkin={self.today.isoformat()}&add=1")
        self.view(page, 'add')
        balance = "document.querySelector('#tmr-day-drawer #tmr-account').selectedOptions[0].textContent"
        self.fill(page, '60', 'Lunch')
        before = page.evaluate(balance)
        page.click('#tmr-day-drawer #tmr-add-another')
        page.wait_for_selector('#tmr-day-drawer [data-added-undo]')
        page.wait_for_function(f"{balance} !== {before!r}")
        page.click('#tmr-day-drawer [data-added-undo]')
        page.wait_for_function(f"{balance} === {before!r}")

    def test_add_expense_opens_again_after_the_drawer_has_been_closed(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('home'))
        for _ in range(2):
            page.click('#global-fab')
            page.click('#addActionsSheet.show [data-day-drawer]')      # fails if a backdrop covers the menu
            self.view(page, 'add')
            page.click('#tmr-day-drawer .btn-close-drawer')
            page.wait_for_selector('#tmr-day-drawer', state='hidden')
            page.wait_for_selector('.offcanvas-backdrop', state='detached')

    def test_a_save_that_fails_after_the_drawer_closed_is_still_reported(self):
        page = self.new_page(self.user)
        self.open(page, f"{reverse('home')}?checkin={self.today.isoformat()}&add=1")
        self.view(page, 'add')
        self.fill(page, '60', 'Lunch')
        held = []
        page.route('**/api/expense-composer/save/', lambda route: held.append(route))
        with page.expect_request('**/api/expense-composer/save/'):
            page.click('#tmr-day-drawer #tmr-add')
        page.click('#tmr-day-drawer .btn-close-drawer')
        page.wait_for_selector('#tmr-day-drawer', state='hidden')
        held[0].abort()
        page.wait_for_selector('.tmr-toast--danger')
        self.assertFalse(self.expenses(self.today).exists())

    def test_if_the_drawer_cannot_load_the_page_form_opens(self):
        page = self.new_page(self.user, phone=True)
        self.open(page, reverse('home'))
        page.route('**/day-check/drawer/', lambda route: route.abort())
        page.click('#global-fab')
        page.click('#addActionsSheet.show [data-day-drawer]')
        page.wait_for_selector('#tmr-composer:not([data-drawer])')
        self.assertIn(reverse('expense-create'), page.url)

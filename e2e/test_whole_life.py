"""One person's whole life in the app, from signing up to deleting the account, on one long visit through the real screens.

Run it after any major change to the logic:

    RUN_E2E=1 python manage.py test e2e.test_whole_life e2e.test_whole_life_phone

How it checks the money: the test keeps its own books (`self.books`, what each account should hold) and works every figure
out by itself, never with the app's code. After each step the app's balances must agree with the books, and `worth(change)`
says how much a step may move the net worth shown on the accounts page.

Every step is a method in STEPS. A failure names the step; the steps before it have passed. To work on one part, set
WHOLE_LIFE_UNTIL to a step's name and the test stops after it.
"""
import io
import os
import re
import zipfile
from contextlib import contextmanager
from datetime import datetime, time, timedelta
from decimal import Decimal
from itertools import count
from unittest.mock import patch
from urllib.parse import urlparse

from dateutil.relativedelta import relativedelta
from django.apps import apps
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.test import Client, override_settings, tag
from django.urls import reverse
from django.utils import timezone

from e2e.base import E2ETestCase, make_account, make_user
from e2e.type_helpers import balance_on, deposit_value, exact_in, open_account
from expenses.account_types import ACCOUNT_TYPES
from expenses.models import (
    Account,
    CapitalEvent,
    Category,
    Expense,
    FamilyShare,
    FXRate,
    Holding,
    Income,
    Loan,
    LoanRepayment,
    Notification,
    RecurringTransaction,
    SavingsGoal,
    SubscriptionPlan,
    Transfer,
    UserProfile,
)
from expenses.utils import format_indian_number

D = Decimal
EMAIL, PASSWORD, NEW_PASSWORD = 'asha.whole.life@example.com', 'Sup3r-secret-pw!', 'Mango-river-2041!'
SHEET = '#tmr-money-sheet [data-kind]:not([hidden]) '
CHECKOUT = """window.Razorpay = function (o) { this.open = () => o.handler({razorpay_payment_id: 'pay_' + (o.order_id || o.subscription_id), razorpay_signature: 's',
  razorpay_order_id: o.order_id, razorpay_subscription_id: o.subscription_id}); };"""
SUBMIT = 'main form button[type="submit"]:visible, main form input[type="submit"]:visible'


@tag('story')
class Person(E2ETestCase):
    """What the person does and what they expect to see: used by every step."""
    phone = False

    def setUp(self):
        super().setUp()
        patcher = patch('expenses.views_payment.razorpay.Client')
        self.razorpay = patcher.start().return_value
        self.addCleanup(patcher.stop)
        outside = patch('requests.get', side_effect=OSError('no internet in this test'))       # (fund prices, exchange rates)
        outside.start()
        self.addCleanup(outside.stop)
        orders, subscriptions = count(1), count(1)                   # (every payment has its own id, as Razorpay's do)
        self.razorpay.order.create.side_effect = lambda **_: {'id': f'order_{next(orders)}'}
        self.razorpay.subscription.create.side_effect = lambda *_, **__: {'id': f'sub_{next(subscriptions)}'}
        for tier, price in (('PLUS', 499), ('PRO', 999)):
            for duration in ('YEARLY', 'MONTHLY'):
                SubscriptionPlan.objects.update_or_create(tier=tier, duration=duration, defaults={
                    'price': price, 'razorpay_plan_id': f'plan_{tier}_{duration}', 'is_active': True})
        self.today = timezone.localdate()
        self.books = {}                                              # account name -> what it should hold
        self.neighbour = make_user('neighbour')                      # somebody else, whose records must never change
        self.neighbours = make_account(self.neighbour, 'Neighbour Bank', balance=70000)
        Expense.objects.create(user=self.neighbour, account=self.neighbours, amount=D('123'), category='Food', description='Not yours',
                               date=self.today, currency='₹')
        self.page = self.new_page(phone=self.phone)
        self.page.set_default_timeout(int(os.environ.get('WHOLE_LIFE_TIMEOUT', 30000)))
        self.page.route('https://checkout.razorpay.com/**', lambda r: r.fulfill(content_type='text/javascript', body=CHECKOUT))
        self.said = []                                               # what the app's own message boxes said
        self.page.on('dialog', lambda d: (self.said.append(d.message), d.accept()))

    # -- the other journeys start further on -----------------------------------
    STEPS = ()

    def live(self):
        """Take the steps one after another, and check the books after each."""
        until = os.environ.get('WHOLE_LIFE_UNTIL')
        for number, name in enumerate(self.STEPS, 1):
            try:
                getattr(self, name)()
                self.check_books()
            except Exception as error:
                error.add_note(f'The step that failed: {number}. {name.replace("_", " ")} (at {self.page.url})')
                raise
            if name == until:
                break

    def settle_in(self, tier='PRO', **accounts):
        """Somebody who signed up a while ago (test_whole_life.py does that part through the screens), with these bank accounts."""
        user = make_user('asha')
        User.objects.filter(pk=user.pk).update(email=EMAIL, first_name='Asha')
        UserProfile.objects.filter(user=user).update(tier=tier, is_lifetime=tier != 'FREE', subscription_end_date=None)
        for name in ('Food', 'Bills', 'Shopping', 'Travel'):
            Category.objects.get_or_create(user=user, name=name)
        for name, balance in accounts.items():
            make_account(user, name.replace('_', ' '), balance=balance)
            self.books[name.replace('_', ' ')] = D(balance)
        self.bank = next(iter(self.books), None)
        self.come_back()

    def come_back(self):
        """Signed in again, whatever became of the last visit (sessions end while the clock moves)."""
        client = Client()
        client.force_login(self.me)
        self.page.context.add_cookies([{'name': 'sessionid', 'value': client.cookies['sessionid'].value, 'url': self.live_server_url}])

    def sign_in(self, password=PASSWORD):
        self.open(self.page, '/accounts/login/')
        self.page.fill('input[name="login"]', EMAIL)
        self.page.fill('input[name="password"]', password)
        self.page.locator('form button[type="submit"]:visible').first.click()

    def sign_out(self):
        self.page.context.clear_cookies(name='sessionid')

    # -- a clock that can be moved ------------------------------------------------
    def hold_the_clock(self):
        """Take charge of the time, for the server and the browser. It keeps ticking, and move_to() takes it further."""
        from freezegun import freeze_time            # (requirements-e2e.txt)
        noon = timezone.make_aware(datetime.combine(self.today, time(12)))
        freezer = freeze_time(noon, tick=True, ignore=['asyncio', 'playwright'])
        self.clock = freezer.start()
        self.addCleanup(freezer.stop)
        self.page.clock.install(time=noon)

    def move_to(self, day):
        """It is noon on `day`: the person has not opened the app since."""
        self.page.goto('about:blank')
        noon = timezone.make_aware(datetime.combine(day, time(12)))
        # A small request the last page sent as it closed may still be on its way. Were its session over by the time it is answered,
        # the answer would sign the browser out again, after come_back() signed it in.
        Session.objects.update(expire_date=noon + timedelta(days=14))
        self.clock.move_to(noon)
        self.page.clock.set_system_time(noon)
        self.today = day
        self.come_back()

    def nightly(self):
        """The jobs the server runs every day (the reminders; emails and phone messages go nowhere)."""
        with patch('expenses.management.commands.send_notifications.send_user_notification'):
            call_command('send_notifications', stdout=io.StringIO())
            call_command('process_recurring_transactions', stdout=io.StringIO())

    # -- looking things up ---------------------------------------------------
    @property
    def me(self):
        return User.objects.get(email=EMAIL)

    def account(self, name):
        return Account.objects.get(user=self.me, name=name)

    def mine(self, model, **match):
        return model.objects.filter(user=self.me, **match)

    def ago(self, days):
        return self.today - timedelta(days=days)

    # -- moving about ----------------------------------------------------------
    def go(self, name, query='', **kwargs):
        self.open(self.page, reverse(name, kwargs=kwargs or None) + query)

    def edit(self, name, record):
        """An edit or delete page, whichever way its address names the record."""
        self.go(name, pk=getattr(record, 'uuid', None) or record.pk)

    def submit(self, selector=SUBMIT):
        with self.page.expect_navigation():
            self.page.locator(selector).first.click()

    def close_account(self, name, move_to=None):
        """The question on the account's page: where the money went, or that it is not there any more."""
        page = self.page
        self.edit('account-detail', self.account(name))
        page.click('[aria-label="Account actions"]:visible')
        page.click('.dropdown-menu.show a:has-text("Close account")')
        page.wait_for_selector('#accountSheet.show')
        if move_to:
            self.set_select(page, '#accountSheet select[name="move_to"]', str(self.account(move_to).pk))
        elif page.locator('#accountSheet label[for="money_gone"]').count():
            page.click('#accountSheet label[for="money_gone"]')
        self.submit('#accountSheet button[type="submit"]')
        self.assertFalse(self.mine(Account).get(name=name).is_active)

    def confirm_delete(self):
        self.submit('main form button.btn-action-danger:visible, main form button:has-text("Delete"):visible')

    def fill(self, **fields):
        for name, value in fields.items():
            if self.page.locator(f'select#id_{name}').count():
                self.set_select(self.page, f'#id_{name}', str(value))
            else:
                self.page.fill(f'#id_{name}', value.isoformat() if hasattr(value, 'isoformat') else str(value))

    def shows(self, text):
        self.assert_shows(self.page, text)

    # -- the books ---------------------------------------------------------------
    def check_books(self):
        """The app's balance of every account is what the books say, and the page of each shows it."""
        if not self.books:
            return
        balances = {a.name: a.balance for a in self.mine(Account) if a.name in self.books}
        wrong = {name: f'{balances.get(name)}, should be {D(held)}' for name, held in self.books.items() if balances.get(name) != held}
        self.assertFalse(wrong, f'the app and the books disagree: {wrong}')

    def see_balance(self, name):
        open_account(self, self.page, self.account(name))
        self.assertEqual(balance_on(self.page), self.books[name])

    def net_worth(self):
        """The figure at the top of the accounts page (it stands below zero while more is owed than owned)."""
        self.go('account-list', '?status=active')                          # (the page remembers its filter until it is cleared)
        self.assertIn('Net worth', self.page.text_content('.acx-nw .acx-label'))
        figure = self.page.locator('.acx-nw-amount').first
        amount = abs(exact_in(figure))
        return -amount if figure.text_content().strip()[0] in '-\u2212' else amount

    @contextmanager
    def worth(self, change, within='0'):
        """What happens inside must move the net worth on the accounts page by exactly `change`."""
        before = self.net_worth()
        yield
        moved = self.net_worth() - before
        self.assertLessEqual(abs(moved - D(str(change))), D(within), f'net worth moved by {moved}, not {change}')

    # -- the things done many times -------------------------------------------------
    def type_expense(self, text, category='Food'):
        self.go('expense-create')
        self.page.fill('#tmr-quick-input', text)
        self.page.click('#tmr-go')
        self.page.wait_for_selector('#tmr-add', state='visible')
        if self.page.input_value('#tmr-category') != category:       # (the app's guess is corrected when it is not theirs)
            self.page.locator('#tmr-category option', has_text=category).first.wait_for(state='attached')
            self.set_select(self.page, '#tmr-category', category)

    def add_expense(self, text, amount, account=None, category='Food'):
        account = account or self.bank
        before = set(self.mine(Expense).values_list('pk', flat=True))
        self.type_expense(text, category)
        self.page.click('#tmr-add')
        self.page.wait_for_url('**/expenses/')
        made = self.mine(Expense).exclude(pk__in=before).get()
        self.assertEqual((made.amount, made.account.name), (D(amount), account))
        self.books[account] -= D(amount)
        self.check_books()
        return made

    def row_menu(self, text, address=None):
        """Open what a row in a list offers: its menu on a computer, its sheet on a phone."""
        if address:
            self.go(address)
        if self.phone:
            self.page.locator('.tx-row:visible', has_text=text).first.locator('.tx-row__hit').click(position={'x': 30, 'y': 15})
            return self.page.locator('#txSheet.show')
        self.page.locator('tr', has_text=text).locator('[data-bs-toggle="dropdown"]').first.click()
        return self.page.locator('.dropdown-menu.show')

    @property
    def import_button(self):
        return self.page.locator('[data-import-submit]' if self.phone else '#import-submit')

    def open_sheet(self, kind):
        """Add income or Move Money, from the menu."""
        page = self.page
        if not page.url.endswith(reverse('income-list')):
            self.go('income-list')
        if self.phone:
            page.click('[data-bs-target="#addActionsSheet"]')
            page.click(f'#addActionsSheet.show [data-money-sheet="{kind}"]')
        else:
            page.click('.navbar .dropdown-toggle:has-text("Add"), header .dropdown-toggle:has-text("Add")')
            page.click(f'.dropdown-menu.show [data-money-sheet="{kind}"]')
        page.wait_for_selector('#tmr-money-sheet.show:not(.showing)')
        page.wait_for_selector(SHEET + '[data-line]')

    def sheet(self, kind, text):
        """Add income or Move Money: type one line, and let the app read it."""
        page = self.page
        self.open_sheet(kind)
        page.fill(SHEET + '[data-line]', text)
        page.click(SHEET + '[data-go]')
        page.wait_for_selector(SHEET + '[data-step="check"]', state='visible')

    def choose(self, row, text):
        """Pick a value for one line of the sheet's summary."""
        page = self.page
        if text in ' '.join(page.inner_text(SHEET + f'[data-row="{row}"] [data-value]').split()):
            return
        if page.get_attribute(SHEET + f'[data-row="{row}"]', 'aria-expanded') != 'true':
            page.click(SHEET + f'[data-row="{row}"]')
        page.click(SHEET + f'[data-field="{row}"] [data-pills] button:text-is("{text}")')

    def save_sheet(self):
        with self.page.expect_navigation():
            self.page.click(SHEET + '[data-add]')
        self.page.wait_for_selector('.tmr-toast')

    def new_account(self, kind, name, second=None, **fields):
        """Add an account of any type. `fields` go on the first step, `second` on the one with the details."""
        page = self.page
        self.go('account-create', f'?type={kind}')
        self.fill(name=name, **fields)
        if second:
            page.click('#nextBtn')
            page.wait_for_selector(f'#id_{next(iter(second))}', state='visible')
            self.fill(**second)
        elif page.locator('#nextBtn').is_visible():
            page.click('#nextBtn')
        self.submit()
        made = self.account(name)
        self.assertEqual(made.account_type, kind)
        self.books[name] = made.balance if second else D(fields.get('balance', 0))
        return made

    def tick(self, *descriptions):
        self.go('expense-list')
        if self.phone:
            self.page.click('#mobileSelectToggle')
            for text in descriptions:
                self.page.locator('.tx-row', has_text=text).locator('.tx-row__hit').first.click()
        else:
            for text in descriptions:
                self.page.locator('tr', has_text=text).locator('.expense-checkbox').check()

    def transfer(self, source, destination, amount):
        self.go('transfer-create')
        self.set_select(self.page, '#id_from_account', str(self.account(source).pk))
        self.set_select(self.page, '#id_to_account', str(self.account(destination).pk))
        self.fill(amount=amount)
        self.submit('#moveMoneySubmit')
        self.books[source] -= amount
        self.books[destination] += amount
        self.check_books()

    def due_since(self, start):
        """The monthly dates from `start` up to today, counted without the app."""
        return sum(start + relativedelta(months=n) <= self.today for n in range(60))

    def add_recurring(self, kind, name, amount, start, frequency='MONTHLY', catch_up=False, **last):
        page = self.page
        self.go('recurring-create')
        self.set_select(page, '#id_transaction_type', kind)
        self.fill(amount=amount, description=name)
        page.click('#nextBtn')
        self.set_select(page, '#id_frequency', frequency)
        self.fill(start_date=start)
        if catch_up:
            page.check('#id_create_historical_entries')
        page.click('#nextBtn')
        for field, value in last.items():
            self.set_select(page, f'#id_{field}', str(value))
        self.submit()
        return self.mine(RecurringTransaction).get(description=name)

    def loan(self, name):
        return self.mine(Loan).get(name=name)

    def add_loan(self, name, principal, kind='HOME', received=None, **more):
        self.go('loan-create', '?quick=1')
        box = self.page.locator('#id_record_received')
        if box.is_visible():
            box.set_checked(bool(received))
        selects = {'received_account': self.account(received).pk} if received else {}
        self.loan_form(name, principal, kind=kind, **more, **selects)
        if received:
            self.books[received] += principal
        self.check_books()
        self.assertEqual(self.loan(name).loan_type, kind)

    def guided_loan(self, name, principal, kind, how, *, start=None, past=False, paid_before=0, down=0):
        """The step-by-step setup that Add loan opens."""
        page = self.page
        self.go('loan-create')
        page.wait_for_selector('#stepCounterBadge')

        def forward():
            page.locator('#tmr-flow-form-loan button:has-text("Next")').locator('visible=true').first.click()

        for field, value in (('name', name), ('principal', principal), ('annual_rate', 9), ('tenure_months', 24), ('start_date', (start or self.today).isoformat())):
            page.fill(f'input[name="{field}"]', str(value))
        self.set_select(page, 'select[name="loan_type"]', kind)
        self.set_select(page, 'select[name="repayment_type"]', how)
        page.uncheck('input[name="record_loan_received"]')
        forward()
        schedule = page.locator('input[name="create_repayment_schedule"]')
        schedule.wait_for()
        if past:
            self.set_select(page, 'select[name="payment_account"]', str(self.account(self.bank).pk))
            page.check('input[name="create_historical_entries"]')
        else:
            schedule.uncheck()
        forward()
        page.locator('input[name="mid_tenure"]').wait_for()
        if paid_before:
            page.check('input[name="mid_tenure"]')
            page.fill('input[name="opening_paid_principal"]', str(paid_before))
        if down:
            page.check('input[name="include_down_payment"]')
            page.fill('input[name="down_payment_amount"]', str(down))
            self.set_select(page, 'select[name="down_payment_account"]', str(self.account(self.bank).pk))
        forward()
        self.review_text(page, 'loan', 'What we')
        page.locator('[data-confirm-btn]').locator('visible=true').first.click()
        page.wait_for_url(lambda url: '/flows/loan' not in url)
        self.assertEqual((self.loan(name).loan_type, self.loan(name).repayment_type), (kind, how))

    def window(self, name, **fields):
        """Open one of the windows on a loan's page, fill it in and save it."""
        page = self.page
        if self.phone:                                               # (its button can be in a folded part of the page)
            fold = page.locator(f'.ld-fold:has([data-bs-target="#{name}"]) .ld-fold-head[aria-expanded="false"]:visible')
            if not page.locator(f'[data-bs-target="#{name}"]:visible').count() and fold.count():
                fold.first.click()
        page.locator(f'[data-bs-target="#{name}"]:visible').first.click()
        self.window_fill(name, **fields)

    def window_fill(self, name, **fields):
        page = self.page
        page.wait_for_selector(f'#{name}.show')
        page.wait_for_function(f"!bootstrap.Modal.getInstance('#{name}')._isTransitioning")
        for field, value in fields.items():
            box = page.locator(f'#{name} [name="{field}"]').first
            if box.evaluate('e => e.tagName') == 'SELECT':
                self.set_select(page, f'#{name} [name="{field}"]', str(value))
            else:
                box.fill(value.isoformat() if hasattr(value, 'isoformat') else str(value))
                box.press('Tab')
        page.wait_for_timeout(300)                                   # (the split into principal and interest follows the amount)
        self.submit(f'#{name} button[type="submit"]')

    def loan_form(self, name, principal='1200000', rate='9', months='120', start=None, kind=None, **selects):
        page = self.page
        self.fill(name=name, initial_principal=principal, interest_rate=rate, duration_months=months, start_date=start or self.today)
        if kind:
            self.set_select(page, 'select[name="loan_type"]', kind)
        for field, value in selects.items():
            self.set_select(page, f'#id_{field}', str(value))
        self.submit()

    def open_holding_form(self):
        self.page.locator('#investAddMenu:visible').click()
        self.page.locator('.dropdown-menu.show [data-bs-target="#addHoldingModal"]').click()

    def holding_action(self, holding, label, window, _value=None, **fields):
        self.go('holding-detail', pk=holding.pk)
        self.page.locator('main .dropdown button[aria-label="More actions"]:visible, .hd-head button[aria-label="More actions"]:visible').first.click()
        self.page.locator(f'.dropdown-menu.show [data-bs-target="#{window}"]', has_text=label).click()
        if _value is not None:
            self.page.wait_for_selector(f'#{window}.show')
            self.page.fill('#sellValue', str(_value))
        self.window_fill(window, **fields)

    def big_purchase(self, kind, amount, **selects):
        self.go('capital-event-create')
        self.fill(amount=amount)
        self.set_select(self.page, '#id_subtype', kind)
        for field, value in {'account': self.account(self.bank).pk, **selects}.items():
            self.set_select(self.page, f'#id_{field}', str(value))
        self.submit()
        return self.mine(CapitalEvent).get(amount=amount)

    def set_budget(self, category, limit):
        page = self.page
        self.go('budget')
        page.click('[data-bdx-new] >> visible=true')
        page.wait_for_selector('#bdx-new', state='visible')
        page.wait_for_function("!bootstrap.Modal.getInstance('#bdx-new')._isTransitioning")
        self.set_select(page, '#bdx-new-cat', str(self.mine(Category).get(name=category).pk))
        page.fill('#bdx-new-amount', str(limit))
        page.click('#bdx-new-save')
        page.wait_for_selector('#bdx-new', state='hidden')

    def budget_of(self, category, month=''):
        """What the budget page works with, for one category."""
        page = self.page.evaluate('url => fetch(url).then(r => r.json())', reverse('budgets-api') + (f'?month={month}' if month else ''))
        return next(row for row in page['categories'] if row['name'] == category)

    def delete_from(self, address):
        """The Delete of a row's menu, and the window that asks first."""
        self.page.locator(f'[data-bs-target="#deleteModal"][data-url*="{address}"]').first.dispatch_event('click')
        self.page.wait_for_selector('#deleteModal.show')
        with self.page.expect_navigation():
            self.page.click('#deleteModalConfirmBtn')

    def import_statement(self, *rows, account=None):
        """Bring in a statement of (date, description, amount) rows, taking everything the app ticks."""
        page = self.page
        text = 'Date,Description,Amount\n' + ''.join(f'{day},{name},{amount}\n' for day, name, amount in rows)
        self.go('upload')
        self.set_select(page, 'select[name="account"]', str(self.account(account or self.bank).pk))
        page.set_input_files('#formFile', {'name': 'statement.csv', 'mimeType': 'text/csv', 'buffer': text.encode()})
        page.locator('button[hx-target="#import-preview"] >> visible=true').click()
        page.wait_for_selector('#import-check', state='attached')


@override_settings(FAMILY_ENABLED=True, ACCOUNT_DELETION_ASYNC=False, CURRENCY_RECALCULATION_ASYNC=False)
class WholeLifeTests(Person):
    STEPS = ('sign_up', 'sign_back_in', 'welcome', 'first_look_at_home', 'first_expenses', 'first_income',
             'search_and_filter', 'the_free_plan_ends_somewhere', 'free_trial',
             'every_kind_of_account', 'change_close_and_reopen_accounts', 'categories_and_budgets', 'edit_many_at_once',
             'buy_pro', 'move_money', 'recurring', 'loans', 'loans_paid_changed_and_deleted',
             'shares_funds_and_a_sip', 'big_purchases', 'refund', 'goals', 'import_and_export', 'look_around', 'settings',
             'family', 'notifications', 'plan_runs_out_and_comes_back', 'leave_for_good')

    def test_a_whole_life(self):
        self.live()

    # -- 1. Getting in ----------------------------------------------------------------
    def sign_up(self):
        page = self.page
        self.open(page, '/accounts/signup/')
        page.fill('input[name="email"]', EMAIL)
        page.fill('input[name="password1"]', PASSWORD)
        page.fill('input[name="password2"]', PASSWORD)
        page.click('#btn_continue')
        page.wait_for_selector('#consent_section', state='visible')
        self.assertTrue(page.locator('#btn_submit_consent').is_disabled())       # nothing is agreed to on their behalf
        for box in ('[name=consent_transactions]', '[name=consent_device]', '#id_confirm_age'):
            page.check(box)
        page.click('#btn_submit_consent')
        page.wait_for_url('**/onboarding**')
        self.assertEqual(self.me.profile.active_tier, 'FREE')

    def sign_back_in(self):
        self.sign_out()
        self.open(self.page, reverse('home'))
        self.assertIn('/accounts/login', self.page.url)
        self.sign_in('not-the-password')
        self.page.wait_for_selector('text=not correct')
        self.sign_in()
        self.page.wait_for_url('**/onboarding**')                    # straight back to where they left off

    # -- 2. The welcome and the first days ------------------------------------------------
    def welcome(self):
        page = self.page
        for panel in ('#step0Panel', '#step1Panel'):                 # language and currency, then how they earn
            page.wait_for_selector(panel, state='visible')
            page.click('#primaryBtn')
        page.wait_for_selector('#step2Panel', state='visible')
        page.fill('#salaryInput', '60000')
        if not page.locator('#balanceInput').is_visible():           # (on a phone, where the money lands is a screen of its own)
            page.click('#primaryBtn')
        page.click('[data-bank="HDFC"]')
        page.fill('#balanceInput', '35000')
        page.click('#primaryBtn')
        page.wait_for_selector('#step3Panel', state='visible')
        page.fill('#quickAddInput', 'swiggy dinner 450')
        page.click('#quickAddGoBtn')
        page.wait_for_selector('#understoodCard', state='visible')
        page.click('#primaryBtn')
        page.wait_for_selector('#finalPanel', state='visible')
        self.bank = self.mine(Account).get().name                    # (the welcome named it after the bank)
        self.assertIn('HDFC', self.bank)
        self.assertEqual(self.mine(Income).get().amount, D('60000'))
        self.books[self.bank] = D('35000') - D('450')                # the balance typed is today's: the salary is already in it
        with page.expect_navigation():
            page.locator('#finalPanel a:visible, #primaryBtn:visible').last.click()

    def first_look_at_home(self):
        self.go('home')
        self.assertEqual(self.me.profile.dashboard_view, 'SIMPLE')
        for text in ('Spent this month', '₹60,000', '₹59,550', 'Swiggy dinner', 'Recent'):        # money in, what is left of it, the entry
            self.shows(text)
        self.see_balance(self.bank)

    def first_expenses(self):
        page = self.page
        self.add_expense('auto 120 yesterday', 120, category='Bills')
        groceries = self.add_expense('groceries 1800', 1800)
        tea = self.add_expense('tea 40', 40)
        self.assertEqual(self.mine(Expense, amount=120).get().date, self.ago(1))

        self.edit('expense-edit', groceries)                         # change one
        page.fill('input[name="amount"]', '1650')
        self.submit()
        self.books[self.bank] += D('150')
        self.check_books()

        self.edit('expense-delete', tea)                             # remove one
        self.confirm_delete()
        self.books[self.bank] += D('40')
        self.check_books()
        self.assertNotIn(tea.pk, self.mine(Expense).values_list('pk', flat=True))

        self.type_expense('snack 60')                                # "Save and add another", then Undo
        page.click('#tmr-add-another')
        page.locator('.tmr-toast__btn', has_text='Undo').click()
        self.wait_until(lambda: not self.mine(Expense, amount=60).exists(), 'the expense was not taken back')
        self.see_balance(self.bank)

    def first_income(self):
        page = self.page
        for text, source, amount in (('freelance work 8000', 'Freelance / Consulting', 8000), ('interest 210', 'Other', 210)):
            self.sheet('income', text)
            if 'Choose' in page.inner_text(SHEET + '[data-row="source"] [data-value]'):
                self.choose('source', source)
            self.save_sheet()
            self.books[self.bank] += amount
            self.assertTrue(self.mine(Income, amount=amount).exists())
        self.check_books()
        self.edit('income-edit', self.mine(Income).get(amount=8000))
        self.fill(amount='8500')
        self.submit()
        self.books[self.bank] += 500
        self.edit('income-delete', self.mine(Income).get(amount=210))
        self.confirm_delete()
        self.books[self.bank] -= 210
        self.see_balance(self.bank)

    def search_and_filter(self):
        """Everything entered so far can be found again, and the totals follow what is asked for."""
        page = self.page
        self.go('expense-list')
        self.shows('Groceries')
        if self.phone:
            page.locator('[data-tx-search]:visible').first.click()
        else:
            page.locator('.tmr-search-input >> visible=true').first.click()
        page.locator('input[type="search"]:visible, .tmr-search-input:visible').first.fill('groceries')
        page.wait_for_function("() => !document.querySelector('main').innerText.includes('Auto')")
        self.shows('Groceries')
        page.wait_for_url('**search=groceries**')
        self.go('expense-list', '?search=')                          # (the list remembers the search until it is cleared)
        self.shows('Auto')
        self.go('all-transactions', '?type=INCOME&time_period=all')
        page.wait_for_function("() => document.querySelector('main').innerText.includes('Freelance')")
        self.assertNotIn('Groceries', page.inner_text('main'))

    # -- 3. Running out of the free plan --------------------------------------------------
    def the_free_plan_ends_somewhere(self):
        self.new_account('CASH_WALLET', 'Pocket Cash', balance='500')          # the second and last one of the Free plan
        self.go('account-create', '?type=SAVINGS_ACCOUNT')
        self.fill(name='One too many', balance='100')
        self.submit()
        self.assertIn(reverse('pricing'), self.page.url)             # refused, and shown the plans
        self.go('loan-create', '?quick=1')                           # (loans are not in the Free plan at all)
        self.assertIn(reverse('pricing'), self.page.url)
        self.assertEqual((self.mine(Account).count(), self.mine(Loan).count()), (2, 0))

    def free_trial(self):
        page = self.page
        self.go('pricing')
        page.get_by_role('button', name='Start 7-Day Free Trial').click()
        page.get_by_text('Your free trial ends on').wait_for()
        self.assertEqual(self.me.profile.active_tier, 'PRO')
        self.assertEqual(round((self.me.profile.subscription_end_date - timezone.now()).total_seconds() / 86400), 7)
        self.go('account-create')                                    # what was refused a minute ago is allowed now
        self.assertEqual(page.locator('#comparePlansModal.show').count(), 0)

    # -- 4. Every kind of account --------------------------------------------------------------
    def every_kind_of_account(self):
        """One of every type the app offers. A type added to the app without being added here fails the test."""
        start, kinds = self.today - relativedelta(years=1), {}

        def add(kind, name, *args, **fields):
            kinds[kind] = self.new_account(kind, name, *args, **fields)
            return kinds[kind]

        with self.worth(75000 + 20000 + 700):
            add('SALARY_ACCOUNT', 'ICICI Salary', balance='75000')
            add('CURRENT_ACCOUNT', 'Shop Current', balance='20000')
            add('DIGITAL_WALLET', 'Paytm', balance='700')
        kinds.update(SAVINGS_ACCOUNT=self.account(self.bank), CASH_WALLET=self.account('Pocket Cash'))

        # deposits and schemes: 1,00,000 for a year at 8%, each grown the way its own type is paid
        schemes = ('FD', 'PPF', 'EPF', 'VPF', 'SSY', 'POST_OFFICE', 'APY')
        before = self.net_worth()
        for kind in schemes:
            add(kind, f'My {kind}', dict(deposit_principal='100000', deposit_rate='8', deposit_start_date=start,
                                         **({'deposit_maturity_date': self.today + relativedelta(years=2)} if kind == 'FD' else {})))
        add('NPS', 'My NPS', dict(deposit_principal='50000'))        # (its rate is not fixed, so it is not asked for)
        grown = sum(deposit_value(100000, 8, start, self.today, kinds[kind].deposit_compounding) for kind in schemes)
        self.assertGreaterEqual(grown, 7 * 108000)
        self.assertLessEqual(abs(self.net_worth() - before - grown - 50000), 1)
        add('RD', 'My RD', dict(rd_installment_amount='5000', rd_installment_day='5', deposit_rate='7', deposit_start_date=self.today))

        # what is owned: counted at its cost until a newer value is entered; a policy at what has been paid for it (nothing yet)
        with self.worth(4500000 + 800000):
            for kind, name, cost in (('REAL_ESTATE', 'Pune Flat', '4500000'), ('VEHICLE', 'Swift', '800000')):
                add(kind, name, dict(acquisition_cost=cost, acquisition_date=self.ago(300)))
            add('LIFE_INSURANCE', 'LIC', dict(asset_name='LIC Jeevan', premium_amount='24000', sum_assured='1000000', policy_start_date=self.ago(200)))
            add('HEALTH_INSURANCE', 'Star Health', dict(asset_name='Star Family', premium_amount='18000'))
            add('CREDIT_CARD', 'Visa Card', dict(credit_limit='100000', credit_card_billing_day='5', credit_card_due_day='22'))
            add('BNPL', 'Simpl', dict(credit_limit='10000'))
            add('OVERDRAFT', 'Shop OD', dict(credit_limit='200000'))
            for kind in ('DEMAT', 'MUTUAL_FUND', 'ETF', 'SGB', 'ULIP', 'GOLD'):
                add(kind, f'My {kind}')
        # (the seven kinds of loan account need a loan to follow: see loans)
        offered = {code for group, choices in ACCOUNT_TYPES if group not in ('Legacy', 'Long-Term Loans') for code, _label in choices}
        self.assertEqual(set(kinds), offered)
        for kind, account in kinds.items():
            open_account(self, self.page, account)                   # each has a page that opens
        self.assertEqual(self.mine(Account).count(), len(offered))

    def change_close_and_reopen_accounts(self):
        page = self.page
        self.edit('account-edit', self.account('Paytm'))             # rename
        self.fill(name='Paytm Wallet')
        if page.locator('#nextBtn').is_visible():
            page.click('#nextBtn')
        self.submit()
        self.books['Paytm Wallet'] = self.books.pop('Paytm')
        self.check_books()

        with self.worth(-20000):                                     # close it: it stops counting
            self.close_account('Shop Current')
        with self.worth(20000):                                      # and open it again
            self.edit('account-detail', self.mine(Account).get(name='Shop Current'))
            page.click('[data-closed-note] button')
            page.wait_for_selector('#accountReopen.show')
            self.submit('#accountReopen button[type="submit"]')
        self.assertTrue(self.account('Shop Current').is_active)

        self.go('account-reconcile', pk=self.account('Pocket Cash').uuid)      # the wallet really has 460: correct the app
        page.fill('input[name="statement_date"]:visible', self.today.isoformat())
        page.fill('input[name="statement_balance"]:visible', '460')
        page.get_by_role('button', name='Compare').click()
        with page.expect_navigation():
            page.get_by_role('button', name='Correct my balance').click()
        self.books['Pocket Cash'] = D('460')
        self.see_balance('Pocket Cash')

    # -- 5. Categories and budgets -----------------------------------------------------------------
    def categories_and_budgets(self):
        page = self.page
        for name in ('Pets', 'Gifts', 'Mistake'):
            self.go('category-create')
            page.fill('input[name="name"]', name)
            self.submit()
        self.edit('category-edit', self.mine(Category).get(name='Pets'))
        page.fill('input[name="name"]', 'Pet care')
        self.submit()
        self.edit('category-delete', self.mine(Category).get(name='Mistake'))
        self.confirm_delete()
        names = set(self.mine(Category).values_list('name', flat=True))
        self.assertTrue({'Pet care', 'Gifts'} <= names and not {'Pets', 'Mistake'} & names, names)
        self.add_expense('dog food 900', 900, category='Pet care')
        self.assertEqual(self.mine(Expense, amount=900).get().category, 'Pet care')

        for name, limit in (('Pet care', '500'), ('Food', '6000')):          # one already overspent, one with room left
            self.set_budget(name, limit)
        self.go('budget')
        self.shows('₹6,500')                                         # the whole budget
        attention = page.locator('#bdx-attn').locator('xpath=ancestor::section[1]').inner_text()
        self.assertIn('Pet care', attention)
        self.assertNotIn('Food', attention)

    def edit_many_at_once(self):
        """Tick several expenses: give them all another category, then delete one lot."""
        page = self.page
        for text, amount in (('gift card 300', 300), ('flowers 200', 200)):
            self.add_expense(text, amount, category='Gifts')
        self.tick('Gift card', 'Flowers')
        page.locator('.bulk-edit-btn:visible').first.click()
        page.wait_for_selector('#bulkEditModal.show')
        self.set_select(page, 'select[name="bulk_category"]', 'Food')
        page.click('#bulkEditModal button[type="submit"]')
        self.wait_until(lambda: {e.category for e in self.mine(Expense, amount__in=(300, 200))} == {'Food'}, 'the category was not changed')
        self.check_books()                                           # (and no money moved)
        self.tick('Gift card', 'Flowers')
        page.locator('.bulk-delete-btn:visible').first.click()
        page.wait_for_selector('#bulkDeleteModal.show')
        page.click('#bulkDeleteModal .btn-action-danger')
        self.wait_until(lambda: not self.mine(Expense, amount__in=(300, 200)).exists(), 'they were not deleted')
        self.books[self.bank] += 500

    # -- 6. Paying for the app ------------------------------------------------------------------------
    def buy_pro(self):
        page = self.page
        self.go('pricing')
        page.get_by_role('button', name='Subscribe to Pro').click()
        page.wait_for_url('**upgraded=true')
        profile = self.me.profile
        self.assertEqual((profile.active_tier, profile.auto_renews), ('PRO', True))
        self.assertEqual(round((profile.subscription_end_date - timezone.now()).total_seconds() / 86400), 365)
        self.go('payment-history')
        self.shows('999')

    # -- 7. Moving money ----------------------------------------------------------------------------------
    def move_money(self):
        page = self.page
        with self.worth(0):                                          # moving is not spending
            self.sheet('move', 'move 5000 from hdfc to pocket cash')
            self.choose('from', self.bank)
            self.choose('to', 'Pocket Cash')
            self.save_sheet()
            self.books[self.bank] -= 5000
            self.books['Pocket Cash'] += 5000
            self.check_books()
            moved = self.mine(Transfer).get(amount=5000)

            self.edit('transfer-edit', moved)
            page.fill('#id_amount', '4000')
            self.submit()
            self.books[self.bank] += 1000
            self.books['Pocket Cash'] -= 1000
            self.check_books()

            self.transfer(self.bank, 'My DEMAT', 20000)              # money waiting to be invested
            self.transfer('Pocket Cash', self.bank, 300)
            self.edit('transfer-delete', self.mine(Transfer).get(amount=300))
            self.confirm_delete()
            self.books[self.bank] -= 300
            self.books['Pocket Cash'] += 300
        with self.worth(-2500):                                      # a card: spending is owed, paying the bill is a move
            self.go('expense-create')
            self.type_expense('shoes 2500 visa card', category='Shopping')
            page.click('#tmr-add')
            page.wait_for_url('**/expenses/')
            self.books['Visa Card'] -= 2500
            self.check_books()
            self.transfer(self.bank, 'Visa Card', 1500)
        self.see_balance('Visa Card')

    # -- 8. What repeats ----------------------------------------------------------------------------------------
    def recurring(self):
        page = self.page
        bank, start, soon = self.account(self.bank), self.ago(65), self.today + timedelta(days=1)
        times = self.due_since(start)
        self.assertGreaterEqual(times, 3)
        with self.worth(times * (12000 - 1500)):                     # started in the past: every missed one is entered
            self.add_recurring('EXPENSE', 'Broadband', 1500, start, catch_up=True, account=bank.pk, category='Bills')
            self.add_recurring('INCOME', 'Shop rent', 12000, start, catch_up=True, account=bank.pk, source='Rental Income')
            self.books[self.bank] += times * (12000 - 1500)
            self.check_books()
        self.assertEqual(self.mine(Expense, amount=1500).count(), times)
        self.assertEqual(self.mine(Income, amount=12000).count(), times)

        with self.worth(0):                                          # these start later, or are left alone: nothing moves yet
            netflix = self.add_recurring('EXPENSE', 'Netflix', 649, soon, account=bank.pk, category='Bills')
            self.add_recurring('EXPENSE', 'Old gym', 999, self.ago(40), account=bank.pk, category='Bills')
            self.add_recurring('TRANSFER', 'Save for later', 2000, soon, from_account=bank.pk, to_account=self.account('My PPF').pk)
            self.add_recurring('EXPENSE', 'Water', 120, soon, frequency='WEEKLY', account=bank.pk, category='Bills')
            self.add_recurring('INSURANCE_PREMIUM', 'LIC premium', 24000, soon, frequency='YEARLY', account=bank.pk,
                               physical_asset=self.account('LIC').linked_physical_asset_id)
            self.edit('recurring-edit', netflix)
            self.fill(amount=799)
            page.click('#nextBtn')
            page.click('#nextBtn')
            self.submit()
            self.assertEqual(self.mine(RecurringTransaction).get(description='Netflix').amount, 799)
            self.edit('recurring-delete', self.mine(RecurringTransaction).get(description='Water'))
            self.confirm_delete()
        self.go('home')                                              # opening the app again enters nothing twice
        self.assertEqual(self.mine(Expense, amount=1500).count(), times)
        self.go('recurring-list')
        for text in ('Broadband', 'Shop rent', 'Netflix', 'Save for later', 'LIC premium'):
            self.shows(text)
        self.assertNotIn('Water', page.inner_text('main'))

    # -- 9. Loans -------------------------------------------------------------------------------------------------------
    def loans(self):
        page, bank = self.page, self.account(self.bank)
        with self.worth(-1200000):                                   # owed for a while already: the money came before the app
            self.add_loan('Home Loan', 1200000, start=self.ago(100))
        with self.worth(0):                                          # borrowed today: the money is in the bank, and it is owed
            self.add_loan('Car Loan', 500000, 'CAR', received=self.bank)
        with self.worth(-(100000 + 50000)):
            self.add_loan('Business Loan', 100000, 'BUSINESS', rate='0')
            self.add_loan('Cousin', 50000, 'OTHER')

        # the guided way, which also takes the other ways of paying back, and what happened before the app
        with self.worth(-300000):
            self.guided_loan('Personal Loan', 300000, 'PERSONAL', 'BULLET')
        before = self.net_worth()
        self.guided_loan('Education Loan', 200000, 'EDUCATION', 'INTEREST_ONLY', start=self.ago(100), past=True)
        paid = list(self.loan('Education Loan').repayments.values_list('amount', 'principal_portion'))
        self.assertGreaterEqual(len(paid), 3)
        self.assertEqual({row for row in paid}, {(D('1500'), D('0'))})         # 9% a year on 2,00,000, and nothing off the loan
        self.books[self.bank] -= 1500 * len(paid)
        self.check_books()
        self.assertEqual(self.net_worth(), before - 200000 - 1500 * len(paid))
        with self.worth(-60000 - 20000):                             # part paid already, and the down payment leaves the bank
            self.guided_loan('Bike Loan', 100000, 'CAR', 'EMI', paid_before=40000, down=20000)
            self.books[self.bank] -= 20000
        self.assertEqual(self.loan('Bike Loan').remaining_principal, 60000)

        # paid out in stages: a quarter so far, with only the interest on it until the full EMI starts
        self.go('loan-create', '?quick=1')
        start = self.ago(75)
        page.click('[data-chip-value="STAGES"]')
        self.fill(first_payout_amount=1000000, emi_start_date=self.today + timedelta(days=60))
        before = self.account(self.bank).balance
        self.loan_form('Plot Loan', 4000000, rate='12', months='240', start=start, received_account=bank.pk, pre_emi_account=bank.pk)
        plot = self.loan('Plot Loan')
        interest = list(plot.repayments.values_list('amount', 'principal_portion'))
        self.assertGreaterEqual(len(interest), 2)
        for amount, principal in interest:
            self.assertEqual(principal, 0)
            self.assertLessEqual(amount, 10500)                      # 10,00,000 at 12%: at most about 10,000 a month
        self.books[self.bank] = before + 1000000 - sum(amount for amount, _principal in interest)
        self.see_balance(self.bank)

        # an account can follow a loan; it is the same debt, so it must not be counted twice
        with self.worth(0):
            for kind, name in (('HOME_LOAN', 'Home Loan'), ('VEHICLE_LOAN', 'Car Loan'), ('EDUCATION_LOAN', 'Education Loan'),
                               ('PERSONAL_LOAN', 'Personal Loan'), ('BUSINESS_LOAN', 'Business Loan'), ('LAP', 'Plot Loan'), ('GOLD_LOAN', 'Cousin')):
                self.go('account-create', f'?type={kind}')
                self.fill(name=f'{name} account')
                self.set_select(page, '#id_linked_loan', str(self.loan(name).pk))
                if page.locator('#nextBtn').is_visible():
                    page.click('#nextBtn')
                self.submit()
                self.assertEqual(self.account(f'{name} account').account_type, kind)
        self.go('loan-list')
        for name in ('Home Loan', 'Car Loan', 'Personal Loan', 'Education Loan', 'Business Loan', 'Cousin', 'Bike Loan', 'Plot Loan'):
            self.shows(name)

    def loans_paid_changed_and_deleted(self):
        page, bank = self.page, self.account(self.bank)
        self.edit('loan-detail', self.loan('Home Loan'))
        with self.worth(-9000):                                      # a month of 9% on 12,00,000; the rest pays the loan down
            self.edit('loan-detail', self.loan('Home Loan'))
            self.window('repaymentModal', amount=20000, from_account=bank.pk, date=self.today)
            paid = self.loan('Home Loan').repayments.get()
            self.assertEqual((paid.interest_portion, paid.principal_portion), (D('9000'), D('11000')))
            self.books[self.bank] -= 20000
        with self.worth(0):                                          # borrowing more: it arrives, and it is owed
            self.edit('loan-detail', self.loan('Home Loan'))
            self.window('topupModal', amount=100000, received_account=bank.pk)
            self.books[self.bank] += 100000
        self.assertEqual(self.loan('Home Loan').remaining_principal, D('1289000'))
        with self.worth(0):
            self.edit('loan-detail', self.loan('Home Loan'))
            self.window('rateModal', interest_rate='10.5')
            self.assertEqual(self.loan('Home Loan').interest_rates.order_by('-effective_date', '-pk').first().interest_rate, D('10.5'))

        interest = (D('1289000') * D('10.5') / 1200).quantize(D('0.01'))       # the one-tap EMI, split at the new rate
        with self.worth(-interest, within='1'):
            self.go('pay-emi', f'?loan={self.loan("Home Loan").uuid}')
            self.set_select(page, 'main form [name="from_account"]', str(bank.pk))
            self.submit('main form button:has-text("Record EMI")')
            emi = self.loan('Home Loan').repayments.order_by('pk').last()
            self.assertAlmostEqual(emi.interest_portion, interest, delta=1)
            self.books[self.bank] -= emi.amount

        self.edit('loan-edit', self.loan('Cousin'))                  # rename one, then delete it: the debt goes with it
        self.fill(name='Cousin (settled)')
        self.submit()
        with self.worth(50000):
            self.edit('loan-detail', self.loan('Cousin (settled)'))
            page.locator(f'[data-bs-target="#deleteModal"][data-url*="{reverse("loan-delete", args=[self.loan("Cousin (settled)").uuid])}"]').first.dispatch_event('click')
            page.wait_for_selector('#deleteModal.show')
            with page.expect_navigation():
                page.click('#deleteModalConfirmBtn')
        self.assertFalse(self.mine(Loan, name__startswith='Cousin').exists())
        self.edit('loan-detail', self.loan('Home Loan'))
        page.click('#tab-schedule-btn')
        page.wait_for_function("document.querySelectorAll('#tab-schedule-pane.active tr').length > 100")

    # -- loans: the form every loan is added with (used again below) ---------------------------------
    # -- 10. Investing ----------------------------------------------------------------------------------------------------
    def shares_funds_and_a_sip(self):
        """The share account has 20,000 waiting in it (see move_money). What is bought comes out of that; what it is worth is units x price."""
        page, bank = self.page, self.account(self.bank)
        with self.worth(0):
            self.go('holding-list')
            self.open_holding_form()
            self.window_fill('addHoldingModal', account_id=self.account('My DEMAT').pk, instrument_name='Infosys', units=10, avg_cost=1500)
            infosys = Holding.objects.get(account__user=self.me, instrument_name='Infosys')
            self.go('holding-detail', pk=infosys.pk)
            self.window('purchaseModal', date=self.today, units=2, price=1800)
            infosys.refresh_from_db()
            self.assertEqual((infosys.units, infosys.avg_cost), (D('12'), D('1550')))        # (15,000 + 3,600) / 12
        with self.worth(12 * 1700 - 18600):                          # the price moves
            self.holding_action(infosys, 'Update value', 'holdingValueModal', unit_price=1700)
        with self.worth(0):                                          # selling turns shares into money in the bank
            self.holding_action(infosys, 'Sell', 'sellModal', price=1700, move_to=bank.pk, _value=4)
            infosys.refresh_from_db()
            self.assertEqual((infosys.units, infosys.avg_cost), (D('8'), D('1550')))
            self.books[self.bank] += 4 * 1700
            self.books['My DEMAT'] -= 4 * 1550                       # (its balance is what the shares cost, plus the money waiting)

        with self.worth(0):                                          # a SIP starting today: the first one goes out straight away
            self.add_recurring('TRANSFER', 'Index SIP', 3000, self.today, from_account=bank.pk, to_account=self.account('My MUTUAL_FUND').pk)
            self.go('home')
            self.books[self.bank] -= 3000
            self.books['My MUTUAL_FUND'] += 3000
        self.see_balance(self.bank)
        self.go('holding-list')
        self.shows('Infosys')
        self.go('portfolio-summary')
        self.shows('Infosys')

    # -- 11. Big one-time things ----------------------------------------------------------------------------------------------
    def big_purchases(self):
        with self.worth(-40000):
            sofa = self.big_purchase('large_purchase', 45000)
            self.edit('capital-event-edit', sofa)
            self.fill(amount=40000)
            self.submit()
            self.books[self.bank] -= 40000
            self.check_books()
            hospital = self.big_purchase('medical_lump_sum', 9000)
            self.edit('capital-event-delete', hospital)
            self.confirm_delete()
            self.check_books()
        with self.worth(5000 - 2000):
            self.big_purchase('gift_received', 5000)
            self.big_purchase('gift_given', 2000)
            self.books[self.bank] += 3000
        owed = self.loan('Car Loan').remaining_principal
        with self.worth(0):                                          # paying a loan early: less money, less debt
            self.big_purchase('loan_prepayment', 100000, linked_loan=self.loan('Car Loan').pk)
            self.books[self.bank] -= 100000
        self.assertEqual(self.loan('Car Loan').remaining_principal, owed - 100000)
        self.go('capital-event-list')
        self.shows('40,000')

    def refund(self):
        """Half the groceries go back to the shop: the money returns, and it is less spending, not income."""
        page = self.page
        groceries = self.mine(Expense).get(description='Groceries')
        with self.worth(650):
            self.go('income-create')
            self.fill(amount=650)
            self.set_select(page, '#id_source_type', 'Refund / Reimbursement')
            self.set_select(page, '#id_refund_for_expense', str(groceries.pk))
            self.set_select(page, '#id_account', str(self.account(self.bank).pk))
            self.submit()
            self.books[self.bank] += 650
        groceries.refresh_from_db()
        self.assertEqual(groceries.refunded_base, D('650'))

    # -- 12. Saving for something ---------------------------------------------------------------------------------------------------
    def goals(self):
        page = self.page
        self.go('goal-create')
        self.fill(name='Goa trip', target_amount=50000, target_date=self.today + timedelta(days=200))
        self.submit()
        goal = self.mine(SavingsGoal).get()
        self.edit('goal-edit', goal)
        self.fill(name='Goa in May')
        self.submit()
        for amount in (2500, 700):
            self.edit('goal-detail', goal)
            self.window('addContributionModal', amount=amount, account=self.account(self.bank).pk)
            self.books[self.bank] -= amount
            self.check_books()
        self.edit('goal-detail', goal)
        gone = goal.contributions.get(amount=700)
        self.delete_from(reverse('goal-contribution-delete', args=[getattr(gone, 'uuid', gone.pk)]))
        self.books[self.bank] += 700
        goal.refresh_from_db()
        self.assertEqual((goal.name, goal.current_amount), ('Goa in May', D('2500')))
        self.go('goal-create')
        self.fill(name='Never mind', target_amount=100)
        self.submit()
        self.edit('goal-delete', self.mine(SavingsGoal).get(name='Never mind'))
        self.confirm_delete()
        self.go('goal-list')
        self.shows('Goa in May')
        self.assertNotIn('Never mind', page.inner_text('main'))

    # -- 13. In and out of the app --------------------------------------------------------------------------------------------------
    def import_and_export(self):
        page, before = self.page, self.mine(Expense).count()
        rows = ((2, 'Zomato', 450), (3, 'Uber', 230), (4, 'Medplus', 1200))
        self.import_statement(*((self.ago(n), name, amount) for n, name, amount in rows))
        page.locator('#import-submit, [data-import-submit]').locator('visible=true').first.click()
        self.wait_until(lambda: self.mine(Expense).count() == before + 3, 'the statement was not imported')
        self.books[self.bank] -= 1880
        self.check_books()
        self.go('import-history')
        self.shows('statement.csv')
        menu = page.locator('.imp-table [data-bs-toggle=dropdown]:visible')
        if menu.count():                                            # (on a computer it is in the row's menu, on a phone a button)
            menu.first.click()
        page.locator('button:has-text("Undo") >> visible=true').first.click()
        page.wait_for_selector('#deleteModal.show')
        page.click('#deleteModalConfirmBtn')
        self.wait_until(lambda: self.mine(Expense).count() == before, 'the import was not undone')
        self.books[self.bank] += 1880
        self.check_books()

        self.go('export-data')
        for box in page.locator('input[name="entities"]').all():     # everything, not only what is ticked to begin with
            box.check()
        with page.expect_download() as download:
            page.locator('button:has-text("Export Now") >> visible=true').click()
        with zipfile.ZipFile(io.BytesIO(open(download.value.path(), 'rb').read())) as archive:
            data = b''.join(archive.read(name) for name in archive.namelist()).decode('utf-8-sig', 'ignore')
        for mine in ('Groceries', 'Freelance work', 'Home Loan', 'Goa in May'):
            self.assertIn(mine, data)
        self.assertNotIn('Not yours', data)

    # -- 14. The pages that add everything up -------------------------------------------------------------------------------------------
    def look_around(self):
        page = self.page
        worth = self.net_worth()
        payday = self.today.replace(day=25)                          # (their month runs from payday to payday)
        month = payday if self.today >= payday else payday - relativedelta(months=1)
        these = {'date__gte': month, 'date__lte': self.today}
        spent = sum(e.amount - e.refunded_base for e in self.mine(Expense, **these))
        spent += sum(r.interest_portion for r in LoanRepayment.objects.filter(loan__user=self.me, **these))        # (interest is a cost, the rest is not)
        income = sum(i.amount for i in self.mine(Income, **these) if not i.refund_for_expense_id)                  # (a refund is not income)
        self.go('home')
        for figure in (spent, income):
            self.assertIn(f'₹{format_indian_number(figure.quantize(D("1"))).split(".")[0]}', page.text_content('main'))
        for name, text in (('calendar', self.today.strftime('%B')), ('analytics', 'Spending'), ('analytics-cashflow', 'Came in' if self.phone else 'Income'), ('analytics-networth', 'Net worth'),
                           ('budget', 'Pet care'), ('loan-list', 'Home Loan'), ('flow-landing', 'Already set up'), ('year_in_review_default', self.today.strftime('%Y'))):
            self.go(name)
            self.shows(text)
        self.go('home', '?view=detailed')
        shown = re.sub(r'[^0-9.LCr]', '', page.inner_text('body'))
        self.assertTrue(shown)
        self.assertEqual(self.net_worth(), worth)               # looking changes nothing

    def settings(self):
        page = self.page
        self.go('profile-settings')
        page.fill('input[name="first_name"]', 'Asha')
        self.submit('button[form="profile-form"][type="submit"]:visible')
        self.assertEqual(self.me.first_name, 'Asha')
        for payday in ('5', '25'):                                   # the month runs from payday, so the budgets move with it
            self.go('profile-settings')
            self.set_select(page, 'select[name="salary_date"]', payday)
            self.submit('button[form="profile-form"][type="submit"]:visible')
            self.assertEqual(self.me.profile.salary_date, int(payday))
            self.go('budget')
            began = self.today.replace(day=int(payday))
            self.shows(f'{int(payday)} {(began if began <= self.today else began - relativedelta(months=1)):%b}')
        for code, word in (('hi', 'खर्च'), ('mr', 'खर्च'), ('en', 'Expenses')):
            self.go('language-settings')
            if self.phone:
                self.submit(f'button[name="language"][value="{code}"]:visible')
            else:
                self.set_select(page, 'select[name="language"]', code)
                self.submit('form:has(select[name="language"]) button[type="submit"]')
            self.go('expense-list')
            self.assertEqual(page.get_attribute('html', 'lang'), code)
            self.shows(word)

        for code, rate in (('USD', '0.01'), ('INR', '100')):         # (today's rate, so that nothing is asked of the internet)
            FXRate.objects.create(from_currency='INR' if code == 'USD' else 'USD', to_currency=code, rate=rate, as_of_date=self.today)
        rupees = self.net_worth()
        self.change_currency('$')
        self.assertAlmostEqual(self.net_worth(), rupees / 100, delta=1)
        self.check_books()                                           # (the accounts themselves stay in rupees)
        self.change_currency('₹')
        self.assertAlmostEqual(self.net_worth(), rupees, delta=1)
        with self.worth(10000):                                      # money kept in another currency
            self.new_account('SAVINGS_ACCOUNT', 'Dollar account', balance='100', currency='$')

        page.evaluate("localStorage.setItem('theme', 'dark')")
        self.go('home')
        self.assertEqual(page.get_attribute('html', 'data-bs-theme'), 'dark')
        page.evaluate("localStorage.setItem('theme', 'light')")

        self.go('account_change_password')
        for box, text in (('oldpassword', PASSWORD), ('password1', NEW_PASSWORD), ('password2', NEW_PASSWORD)):
            page.fill(f'input[name="{box}"]', text)
        page.locator('form:has(input[name="oldpassword"]) button[type="submit"]').click()
        self.wait_until(lambda: self.me.check_password(NEW_PASSWORD), 'the password was not changed')
        self.go('home')                                              # still signed in
        self.shows('Asha')

    def change_currency(self, symbol):
        page = self.page
        self.go('currency-settings')
        if self.phone:
            page.locator(f'[data-currency="{symbol}"]:visible').click()
            page.locator('[data-currency-confirm]').click()
        else:
            self.set_select(page, '#currencyForm select', symbol)
            page.click('#submitBtn')
            page.wait_for_selector('#currencyConfirmModal.show')
            page.click('#confirmSubmit')
        self.wait_until(lambda: self.me.profile.currency == symbol, 'the currency was not changed')

    # -- 15. Family --------------------------------------------------------------------------------------------------------------------------
    def family(self):
        page = self.page
        self.go('family-home')
        with page.expect_navigation():
            page.get_by_role('button', name='Create your family').locator('visible=true').click()
        self.go('family-home')
        if self.phone:
            page.tap('.fp-headrow [data-tx-open]')
            page.locator('#txSheet.show:not(.showing)').wait_for()
            page.fill('#fp-invite-email', self.neighbour.email)
            self.submit('#txSheet button:has-text("Send invite")')
            link = page.input_value('[data-fp-link]')
        else:
            page.fill('#fam-invite-email', self.neighbour.email)
            self.submit('button:has-text("Send invite")')
            link = page.input_value('#fam-link-input')

        theirs = self.new_page(self.neighbour, phone=self.phone)     # the other person opens the link they were sent
        self.open(theirs, urlparse(link).path)
        theirs.check('#fam-consent')
        with theirs.expect_navigation():
            theirs.get_by_role('button', name='Join family').click()
        self.open(theirs, reverse('family-inventory'))
        self.assertNotIn(self.bank, theirs.inner_text('main'))       # joining shares nothing

        self.go('family-share')
        switch = self.family_switch()
        if self.phone:
            switch.tap()
            page.locator('#txSheet.show:not(.showing)').wait_for()
            self.submit('#txSheet button:has-text("Share with family")')
        else:
            with page.expect_navigation():
                switch.click()
            if page.locator('#fam-share-form').count():
                self.submit('#fam-share-form button:has-text("Save sharing"), #fam-share-form button[type="submit"]:visible')
        self.assertEqual(FamilyShare.objects.get(owner=self.me).account.name, self.bank)
        self.open(theirs, reverse('family-inventory'))
        self.assert_shows(theirs, self.bank)
        self.assertNotIn('Pocket Cash', theirs.inner_text('main'))   # only what was chosen
        for name in ('family-networth', 'family-emergency', 'family-preview'):
            self.go(name)

        self.go('family-share')                                      # and it can be taken back
        with page.expect_navigation():
            self.family_switch().click()
        self.assertFalse(FamilyShare.objects.filter(owner=self.me).exists())
        self.open(theirs, reverse('family-inventory'))
        self.assertNotIn(self.bank, theirs.inner_text('main'))

        self.go('family-home')
        home = self.me.household_membership.household
        if self.phone:
            page.locator('.fp .tx-row__hit[aria-label="Delete family"]').tap()
            page.locator('#txSheet.show:not(.showing)').wait_for()
            page.fill('#fp-delete-name', home.name)
            self.submit('#txSheet button:has-text("Delete family for everyone")')
        else:
            if not page.locator('#fam-delete-name').is_visible():
                page.locator('summary:has-text("Delete"), button:has-text("Delete family")').locator('visible=true').first.click()
            page.fill('#fam-delete-name', home.name)
            self.submit('[data-fam-delete-go]')
        self.assertFalse(type(home).objects.exists())
        theirs.close()

    def family_switch(self):
        """The switch that shares the bank account (a long list of accounts starts folded)."""
        unfold = self.page.get_by_text('Expand all').locator('visible=true')
        if unfold.count():
            unfold.click()
        return self.page.locator(f'.fam-switch[aria-label*="{self.bank}"]').locator('visible=true').first

    # -- 16. What the app has to say -------------------------------------------------------------------------------------------------------------
    def notifications(self):
        page = self.page
        now = timezone.make_aware(datetime.combine(self.today, time(9, 30)))
        with patch('django.utils.timezone.now', return_value=now), patch('expenses.management.commands.send_notifications.send_user_notification'):
            call_command('send_notifications', stdout=io.StringIO())
        mine = self.mine(Notification)
        self.assertTrue(mine.filter(kind='bills', message__contains='Netflix').exists(), list(mine.values_list('title', 'message')))      # due tomorrow
        self.assertTrue(mine.filter(title__contains='Pet care').exists(), list(mine.values_list('title', flat=True)))     # over its budget
        self.go('notification-list')
        self.shows('Pet care')
        note = mine.filter(title__contains='Pet care').first()
        if self.phone:                                               # the bell opens a sheet, on a computer it is the page of them all
            self.go('home')
            page.tap('#simple-bell')
            page.wait_for_selector('#notificationsSheet.show')
        where = '#notificationsSheet' if self.phone else 'main'
        with page.expect_navigation():
            page.locator(f'{where} a:visible', has_text=note.title).first.click()
        note.refresh_from_db()
        self.assertTrue(note.is_read)
        self.shows('Pet care')                                       # and it opened the page it is about

    # -- 17. The plan ends --------------------------------------------------------------------------------------------------------------------------
    def plan_runs_out_and_comes_back(self):
        """They stop paying. Nothing is lost: what is over the Free plan is locked, and opens again when they come back."""
        page = self.page
        self.go('payment-history')
        with page.expect_navigation():                               # (the page reads itself again when it is done)
            page.click('#cancelSubscriptionBtn')
        self.wait_until(lambda: not self.me.profile.auto_renews, 'the subscription was not cancelled')
        self.assertEqual(self.me.profile.active_tier, 'PRO')         # paid for until the end
        accounts, loans, worth = self.mine(Account).count(), self.mine(Loan).count(), self.net_worth()
        UserProfile.objects.filter(user=self.me).update(subscription_end_date=timezone.now() - timedelta(days=1))
        self.assertEqual(self.me.profile.active_tier, 'FREE')
        self.go('account-list', '?status=active')
        self.assertEqual(page.locator('.acx-row.is-locked').count(), accounts - 2)
        self.go('loan-list')
        self.shows('Locked')
        self.go('loan-create')
        self.assertIn(reverse('pricing'), page.url)
        self.assertEqual((self.mine(Account).count(), self.mine(Loan).count()), (accounts, loans))
        self.check_books()
        page.get_by_role('button', name='Subscribe to Pro').click()
        page.wait_for_url('**upgraded=true')
        self.assertEqual(self.me.profile.active_tier, 'PRO')
        self.assertEqual(self.net_worth(), worth)

    # -- 18. Goodbye ----------------------------------------------------------------------------------------------------------------------------------
    def leave_for_good(self):
        page, me = self.page, self.me.pk
        self.go('user-delete')
        page.locator('a:has-text("Cancel"):visible').first.click()   # not yet
        page.wait_for_url(lambda url: reverse('user-delete') not in url)
        self.assertTrue(User.objects.filter(pk=me).exists())
        self.go('user-delete')
        page.locator('main form button[type="submit"]:visible, .card form button[type="submit"]:visible').last.click()
        self.wait_until(lambda: not User.objects.filter(pk=me).exists(), 'the account was not deleted')
        for model in apps.get_models():                              # nothing of theirs is left anywhere
            for field in model._meta.fields:
                if field.is_relation and field.related_model is User:
                    self.assertFalse(model._base_manager.filter(**{field.name: me}).exists(), f'{model.__name__}.{field.name} still names them')
        self.sign_in(NEW_PASSWORD)
        page.wait_for_selector('text=not correct')
        self.assertEqual(Account.objects.get(pk=self.neighbours.pk).balance, D('69877'))         # and nobody else lost anything
        self.assertEqual(Expense.objects.filter(user=self.neighbour).count(), 1)
        self.books = {}
        self.sign_up()                                               # the same email can start again, from nothing
        self.assertEqual(self.mine(Account).count(), 0)

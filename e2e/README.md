# Browser (end to end) tests

These tests drive a real Chromium through the app, the way a person does: sign in, add an expense, move money, pay an
EMI, switch the language, open every page on a computer and on a phone. They fail when a page throws a script error,
when a button does nothing, or when a flow stops saving, which unit tests cannot see.

They use Django's live test server and a throwaway database, so they never touch real data.

## Run them

```bash
pip install -r requirements-e2e.txt
playwright install chromium          # once: downloads the browser

RUN_E2E=1 python manage.py test e2e --noinput
```

Without `RUN_E2E=1` they are skipped, so the normal `python manage.py test` stays fast and needs no browser.

If a Chromium is already installed (for example in a container), point at it instead of downloading one:

```bash
RUN_E2E=1 E2E_CHROMIUM_PATH=/path/to/chrome python manage.py test e2e --noinput
```

### Run them fast

A serial run of everything takes about 16 minutes. `scripts/run_e2e.py` runs the files in 6 processes at once (each with its
own database file and browser) and takes about 4:

```bash
python scripts/run_e2e.py                 # everything, 6 processes
python scripts/run_e2e.py loans           # only the files with "loans" in their name
python scripts/run_e2e.py loans phone -w 4
python scripts/run_e2e.py --list          # show the split and run nothing
python scripts/run_e2e.py --fresh         # build the test databases again (they are kept between runs by default)
```

Django's own `--parallel` cannot be used here: the browser tests need a database file, and on macOS Django's parallel
runner only clones an in-memory one. The runner remembers how long each file took (`.e2e_timings.json`, not in git) and shares
the files out by it, so the processes finish together. More than about 6 processes only competes for the processor and
makes pages slow enough to time out.

Run one file or one test: `RUN_E2E=1 python manage.py test e2e.test_move_money --noinput`.

### After a big change: the whole life of a user

`test_whole_life.py` is one long story, on a computer (and again on a phone in `test_whole_life_phone.py`): someone signs up, uses
every part of the app, lets the plan run out, comes back, and deletes the account. After every step the balance of every account is
compared with a set of books the test keeps itself, and most steps also check how far the net worth moved. Run it whenever the logic
behind money changes (about 4 minutes for each):

```bash
RUN_E2E=1 python manage.py test e2e.test_whole_life e2e.test_whole_life_phone --noinput
```

Five shorter stories go further into one part of a life each (about a minute each). They keep the same books, and three of them move the
clock (`requirements-e2e.txt`), so months pass between one visit and the next:

| File | The story |
|---|---|
| `test_whole_life_plans.py` | A failed payment and a second try, Plus and its limits, moving to Pro, a one-time plan beside a subscription, renewals that work, fail or arrive twice, a downgrade and coming back, the monthly limit however an entry is made, a trial that runs out |
| `test_whole_life_year.py` | Thirteen months: salary, rent, SIPs, EMIs, pre-EMI interest and RD instalments on their days, a deposit that matures, the card's bill cycle, budgets that start afresh, the net worth of every month, a loan paid to the end |
| `test_whole_life_records.py` | Entries turned into something else, "Your usual", voice and paste, messy and 1,000-row statements, categories and budgets changed, sorting and the calendar's day, loan and share records taken back, an account with a past deleted, every Guided Setup |
| `test_whole_life_family.py` | Two phones: invitations that are taken back, replaced and run out, the family's figure against both people's own, asking for the emergency sheet (refused, not answered, extended, withdrawn), a new owner, leaving and being removed |
| `test_whole_life_settings.py` | A forgotten password, an email to confirm, Claude connected, adding, undoing and sent away, the Detailed figures, the home page rearranged, every kind of reminder switched off, consent withdrawn |

```bash
RUN_E2E=1 python manage.py test e2e --noinput --tag story --exclude-tag again       # (the long story and these five)
RUN_E2E=1 python manage.py test e2e --noinput --tag again                           # (on a phone, and with every save arriving twice)
```

`test_whole_life_phone.py` lives them on a phone. `test_whole_life_twice.py` lives three of them on a connection so bad that every save
arrives twice: the books must come out the same, so a new form that saves twice fails there without a test of its own.
`test_every_account_type.py` takes every account type through its whole life (added, saved untouched, renamed, money in and out, deleted,
brought back) and `test_account_type_cases.py` the cases beside it; a new type joins by itself (`--tag types`).

CI runs the pages, the account types, the stories and the stories again as four jobs side by side.

A failure names the step it stopped at. The steps are listed in `STEPS` of each file; `WHOLE_LIFE_UNTIL=recurring` stops after that one, and
`WHOLE_LIFE_TIMEOUT=9000` (milliseconds) fails sooner while you are working on it. A new kind of account must be added to
`every_kind_of_account`, which fails until it is. `TMR_TEST_TODAY=2028-02-29` runs the story on another day.

## What they cover

| File | Flows |
|---|---|
| `test_whole_life*.py` | One person's whole life with the app, from sign-up to deleting the account, and five stories that go further into one part (see above) |
| `test_sent_twice.py` | An answer that is lost, no connection for a while, the same entry changed on two devices |
| `test_other_tongue.py` | A day in Hindi, in Marathi and in other currencies, on a phone |
| `test_smoke.py` | Every main page opens for a person with real data (computer and phone), shows its heading, no server error, no script error |
| `test_public_and_more.py` | The public pages (computer and phone), landing to sign-up and sign-in, signing out, adding income, the calendar, the first-visit tour |
| `test_signup_onboarding.py` | Sign-up with the consent step, age confirmation, a taken username; the three-step welcome that creates the account, salary and first expense |
| `test_accounts.py` | Sign in and out through the real form; wrong password; add an account by kind and type, and by typing; the deposit hint |
| `test_add_expense.py` | Type an expense, add it, find it in the list and on the account; on a phone; "Add another" and Undo |
| `test_move_money.py` | Balances change; the notes for money going into, out of and between investments; a renewed FD counts only the new money |
| `test_deposit_maturity.py` | The "When it matures" card: Add interest opens income for that account, Move Money opens from it |
| `test_data_flows.py` | CSV import with preview and undo, a one-time big purchase from the composer hint, categories, renaming an account, deleting a transfer, profile settings, export, searching the list |
| `test_loans_create.py` | Adding every kind of loan, the live EMI preview, the form's rules, editing and deleting, the Loans list (status filters, charts, empty state) and the plan limits |
| `test_loans_detail.py` | A loan's page: the figures, the Overview, Schedule and History tabs, interest-only, bullet, future and overdue loans, charts, grouping of amounts |
| `test_loans_repayments.py` | The Record Repayment window and its split, deleting a repayment, paying off, making a repayment recurring, the Pay EMI page |
| `test_loans_rates_prepayments.py` | Changing the interest rate (including one that starts later), down payments and prepayments linked to a loan, closing and reopening |
| `test_loans_recurring.py` | EMIs that post by themselves: catching up past dates, the rate and balance of each day, the last instalment, stopping with the loan |
| `test_loans_received.py` | The loan amount arriving in an account: recording and deleting it, and the Guided Setup switch for a new loan |
| `test_loans_guided_and_phone.py` | The whole Guided Setup loan flow with every option and check, and the Loans pages on a phone |
| `test_loans_everywhere.py` | The public EMI calculator, net worth on the Accounts page and the Dashboard, transactions, calendar, export, other currencies, Hindi and Marathi |
| `test_planning.py` | A subscription (three-step form), a loan, a goal, a budget set from the page, the Guided Setup salary flow |
| `test_guided_setup.py` | Every Guided Setup flow (read from the registry) opens, walks to its review, and creates its records when confirmed; the landing list; a phone; the SIP Funds step (search, amounts, split saved, RD has no funds step) |
| `test_everyday.py` | Edit and delete an expense, Pay EMI, goal contribution, language switch, Analytics tabs, the phone bottom bar and More sheet, the first-run redirect |
| `test_accounts_and_family.py` | Deleting an account, deleting your own account, Family sharing and its tabs |

## What fails a test, besides its own checks

* An **uncaught script error** on any page.
* A request the app answers with a **server error** (500), even one a page makes in the background.

## In CI

`.github/workflows/tests.yml` runs two jobs on every pull request and on pushes to `main`: the unit suite, and these
browser tests (with the screenshots of any failure kept as a build artifact).

## Writing a new one

Subclass `E2ETestCase` (`e2e/base.py`). The helpers:

* `make_user(...)`, `make_account(...)`: a signed-in-able Pro user and accounts.
* `self.new_page(user, phone=False)`: a page already signed in as `user` (no need to go through the sign-in form).
* `self.open(page, path)`: go to a path; it must answer with a success.
* `self.set_select(page, selector, value)`: pick an option of a restyled dropdown.
* `self.wait_until(check)`: wait for something the app saves a moment after a click.

Two things are checked for you on every test: an uncaught script error fails the test (even if the page looked right), and
a failing test saves a screenshot of every page to `e2e/artifacts/` (not committed).

Prefer waiting for what you need (`page.wait_for_selector`, `page.wait_for_url`, `self.wait_until`) over fixed sleeps or
"network idle": a page may hold requests open.

Scripts loaded from a CDN (the tour, the confetti) are unreachable in some sandboxes. The errors that causes are listed in
`IGNORED_ERRORS` in `e2e/base.py`, and `E2E_CDN_DIR=/folder` serves files such as `driver.js.iife.js` and `driver.css`
from a folder, so the tour test can run offline. Without a network and without that folder the tour test skips itself.

## Run them in Safari's engine

Every browser on an iPhone is Safari underneath. `playwright install webkit`, then:

```bash
E2E_BROWSER=webkit RUN_E2E=1 python manage.py test e2e.test_whole_life_phone e2e.test_move_money --noinput
```

It is worth doing after a change to forms, buttons or windows. It is not part of the checks on a pull request: a few tests
need tools only Chromium has (made-up touches, the service worker, a slowed-down connection), and on a busy machine the
engine now and then ignores a click the test makes while the page is still moving.

## Run them as if it were another day

Tests that work out "this month", a salary cycle or a due date from the clock behave differently on the 1st, the 31st,
in January or on 29 February. Rather than waiting for such a day, pin the date (needs `pip install freezegun`):

```bash
TMR_TEST_TODAY=2026-12-01 python scripts/run_e2e.py        # the server and the browser both think it is 1 December, 12 noon IST
TMR_TEST_TODAY=2028-02-29 python manage.py test --parallel 4   # the unit suite on a leap day
```

CI runs the unit suite on today's date and on 1 Dec, 31 Dec, 1 Jan, 29 Feb and 31 Mar, and the browser suite on today's date. The browser suite also runs on 1 Dec and 31 Dec every Monday and when
started by hand from the Actions tab (it is too slow for every pull request). See `.github/workflows/tests.yml`. The clock is in `finance_tracker/test_clock.py`. A test that must read the real calendar (the
security.txt renewal reminder) skips itself when the date is pinned.

When you write a test, do not assume the current month has days before today or after it: put dated rows on today or on
a date worked out from `timezone.localdate()` that stays in the month the page shows.

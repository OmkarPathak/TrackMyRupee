---
description: "How to log expenses in TrackMyRupee so your budget, analytics and net worth stay accurate: amount, category, account, date, notes and bulk actions."
---

# Adding Expenses

Log every outgoing payment so your budget, analytics, and net worth stay accurate.

---

## 1. Opening the Expense Form


![The Add menu](img/add-menu-desktop.webp){ loading=lazy }


- **Desktop**: Click **Add** in the top navbar, then select **Add Expense**.
- **Mobile**: Tap the **+** button in the bottom tab bar, then tap **Add Expense** from the sheet that appears.

You can also use the **+ Add** shortcut next to **Expenses** in the sidebar on desktop.

A window called **Add an expense** opens over the page you are on, and it starts with a single line to type in. When you are done, you are back where you were.

---

## 2. Type It Like You Would Text a Friend

You do not need to open a form and tick through boxes. The box at the top says **What did you spend on?** with an example that names your own account, such as *petrol 500 icici*. Type the way you would message a friend, press **Enter** (or tap **Go**), and TrackMyRupee reads your sentence and shows you what it understood.


![The composer after typing a line](img/composer-parsed-desktop.webp){ loading=lazy }


Here are a few lines it understands:

| You type | What it picks up |
|---|---|
| `swiggy 320` | Amount 320, description Swiggy, and a category it guesses from your history |
| `uber to airport 450 upi yesterday` | Amount 450, UPI, yesterday's date, description "Uber to airport" |
| `groceries 1,850 hdfc cc` | Amount 1,850, your HDFC credit card account, Credit Card as the payment method |
| `rent 1.5k cash 3 oct` | Amount 1,500, Cash, 3 October |
| `laptop bag 2 lakh` | Amount 2,00,000 (it understands k, lakh, and crore, and will ask you to confirm a big amount, see [Safety Nets](#4-safety-nets)) |
| `coffee 250 gpay` | Amount 250, UPI (GPay counts as UPI), description Coffee |

It understands:

- **Amounts** written as `450`, `1,250`, `1.5k`, `2 lakh` or `1 crore`, with or without ₹, Rs, or a currency word
- **Dates** such as *today*, *yesterday*, *day before yesterday*, *3 oct*, *3rd october*, *03/10*, and *2025-10-03* (year, month, day). A date typed with a month name needs the month, so *12 oct* works but a bare *12th* does not. Common Hindi and Marathi words for yesterday and today work too.
- **Payment methods** such as UPI, GPay, PhonePe, Paytm, credit card, debit card, cash, and net banking
- **Account names**, when you mention the bank or card by name. If two accounts share a word (two HDFC accounts), add the word that tells them apart, such as `hdfc regalia`; otherwise the app asks you to check the account.
- **Categories**, from your own category names (as whole words) and from common words such as *dinner*, *petrol*, *electricity*. Part of a word does not count: *teacher* is not *tea*. Long numbers with no ₹ sign, such as a phone number, are never taken as the amount.
- **Hindi and Marathi**, including Devanagari numerals

Anything it does not recognise as one of those becomes the **description**.

!!! example "Think of it like a good waiter"
    A good waiter does not hand you a form listing every dish. You say "the usual, but less spicy", and he writes it down correctly. The composer does the same: you give it the short version, and it fills in the long version for you to approve.

### Your usual

Under the box, you will often see a row of chips labelled **Your usual**, such as `swiggy 320` or `auto 80`. They are worked out from your own entries: what you have added at least twice in the last three months, with what you are most likely to add now first. The time of day, the day of the week, and whether something monthly is about due all count, and what you have already added today steps back. When the amount differs every time, as with groceries, the chip shows only the name and asks you for the amount. What a subscription adds by itself is left out, so nothing is counted twice. Until you have some of your own, you see examples under **Try one of these**. Tap one and the summary fills in at once, including the category, account, and payment method you used last time. It is the fastest way to log your daily chai or your regular auto ride.

### Speak or paste instead of typing

The small microphone button next to **Go** lets you say the expense out loud. Allow microphone access when your browser asks. If voice is not available in your app view, use the microphone on your phone keyboard to dictate into the same box instead.

The clipboard button beside it reads a message you have copied, such as a bank alert.

---

## 3. Check, Then Add

After you press Enter, you see a summary of what was understood: the amount on top, and a line each for **Description**, **Category**, **Paid from**, **Payment method** and **Date**. Nothing is saved yet.

- Tap a line to change it, or **Edit** next to the amount.
- A line marked **Choose one** is something TrackMyRupee was not sure of, most often the category. Its choices are already open; tap one and it moves on to the next.
- **Last used** under **Paid from** means it picked the account you used most recently.
- Future dates are not allowed.

Then choose one of two buttons:

- **Add expense** saves it.
- **Save and add another** saves it and clears the form, which is ideal when you are logging a pile of receipts.

If you would rather skip the typing completely, tap **Enter details manually** under the box and fill the fields yourself.

### It gets smarter as you use it

Each time you save, TrackMyRupee remembers what you picked for that kind of expense. The next time you type *swiggy*, it will fill in the same category, account, and payment method you used last time, so you are asked less and less. If you change your mind later, just pick differently once, and it will follow your latest choice.

---

## 4. Safety Nets

### Big one-off purchases

For a one-off big payment, a hint above the form suggests **Log as big purchase**, so it does not wreck your monthly budget.

### Undo for ten minutes

After you add an expense, a message appears that says **Added** followed by a short summary, with an **Undo** button. Tap it within **ten minutes** and the expense is removed. After that, delete it from the Expenses list instead. On a phone, a small wallet stands on that message and celebrates. If you would rather not see it, turn off **Settings → Profile → Wallet animations**.

### Double taps are harmless

If you tap **Add expense** twice, or your connection hiccups and you retry, the expense is saved only once.

### Monthly limit on the Free plan

The Free plan has a monthly cap on the number of expenses. If you reach it, the composer tells you and offers an **Upgrade** button rather than failing silently. The cap counts expenses dated in the current month, and it applies to every way an expense can be created: the composer, an upload, and converting a big purchase into an expense. Expenses dated in earlier months do not count towards it.

---

## 5. Filling the Form Manually

If you prefer the classic way, use **Enter details manually**, then fill in:

1. **Amount** (required): The amount you spent. The box on its left shows the currency; click it to pick another (type to search). Digits are grouped as you type, the way that currency is written (`100000` shows as **1,00,000** for the rupee and **100,000** for others), and the plain number is what is saved.
2. **Category** (required): The spending category, such as Food, Transport, or Bills.
3. **Description** (optional): A short note about what you spent on.
4. **Account**: The account the money came from. **Required.** It is pre-selected for you (the account you paid from last, else the cash or bank account you use most, else Cash). If you clear it, the form shows "Select the account this was paid from" under the field and nothing is saved, so every expense is always taken out of an account. If you have no account yet, add one first from **Accounts**. Expenses saved before this rule that have no account keep working; pick an account when you next edit one and its balance is charged then.
5. **Date**: Defaults to today.
6. **Payment Method**: Tap one of Cash, Credit Card, Debit Card, UPI, or NetBanking.

Click **Add expense** when you are done.

---

## 6. Where the Expense Appears

After saving, the expense appears in several places at once:


![The Expenses page](img/expenses-list-desktop.webp){ loading=lazy }


- The **Expenses** list at `/expenses/`
- The **Transactions** list at `/transactions/`
- The **Dashboard** Spent tile for the current period
- The **Budget** bar for the category you selected

---

## 7. Editing or Deleting an Expense

Find the expense in the Expenses list. On a computer, open the row's **⋮** menu and choose **Edit** or **Delete**. On a phone, tap the row and use the same buttons. **Delete** asks you to confirm before the record is removed.

Rules the form enforces, on every screen:

- The **amount** must be greater than zero.
- The **date** cannot be in the future.
- The **account** must be one of your own active accounts.

### What happens to your account balance

Your account balances follow your expenses automatically, so you never adjust them by hand.

| You do this | The account balance |
|---|---|
| Add an expense | Goes down by the amount (a credit card owes more) |
| Edit the amount | Changes only by the difference |
| Move it to another account | The old account gets the money back and the new one is charged |
| Delete it (or **Undo** it) | Gets the money back |
| Leave the account empty | Nothing changes |

### Spending in another currency

Pick a different currency in the form and TrackMyRupee converts it to your own currency at the rate of the day you save it. Your totals, budgets, and charts use the converted amount. If the account is in yet another currency, it is charged in that account's currency. The Expenses list shows the converted amount with the original in brackets beneath it, and the CSV export includes the rate and the converted amount.

---

## 8. Managing Your Expenses

The **Expenses** page lists your expenses, 20 to a page. It opens on the current period.

- **Search** looks in the description.
- **Filters** narrow by category, payment method, account, amount, or recurring. See [Search and Filters](../14-filters-and-search/index.md).
- **Sort** by date or amount, highest or lowest first.
- The line under the page title shows the **count and total** of whatever you are looking at.

### Change or delete many at once

Tick the expenses you want, then use the edit or delete icon at the top.

- **Bulk edit** changes the **category** and/or **payment method** of all selected expenses. Amounts, dates, and accounts are not changed in bulk, and account balances stay as they are.
- **Bulk delete** removes them and gives every amount back to its account.

You can only pick from your own categories and the five payment methods.

### When someone pays you back for part of an expense

If you paid for a group dinner and friends send their share, the expense should show what it really cost you, not the full bill. Open the expense's menu and choose **Add refund**: the income form opens with this expense already chosen and the Source Type set to **Refund / Reimbursement**. Type what you received and save. You can also add the refund from the income form and pick the expense with the search box. See [Refunds and Reimbursements](../04-transactions-income/index.md#4-refunds-and-reimbursements-link-them-to-what-they-paid-back).

- The expense stays on its date, but counts for **its amount less the refunds**: in the Expenses total, your category totals, the budget, the Dashboard, and Analytics.
- On the Expenses list, an expense with refunds shows **refunded** and **Net** under its amount. Open it for editing to see each refund, what has been refunded so far, and the net cost.
- The refund is **not income**, so your savings are not inflated.
- Your account balances are untouched by the netting: the account was charged the full amount and credited what you received.

### Turn an expense into a Big Purchase

If you logged something big as an ordinary expense, open its menu and choose **Convert to big purchase** (you will be asked to confirm). The expense is removed and an equal big purchase is created for the same date, account, and amount, so the money is charged once, and your monthly budget no longer includes it. See [big purchases](../09-capital-events/index.md).

### Export to CSV

On every plan, the export button downloads exactly what the list is showing: the same period, search, filters, and sort. The file has the date, description, amount, currency, exchange rate, amount in your currency, category, payment method, and account. It opens correctly in Excel with the ₹ sign and Hindi text, and any text that starts with `=`, `+`, `-` or `@` is saved with a leading quote so a spreadsheet shows it as text instead of running it as a formula.

To take **all** your data, use **Settings → Export Data**: expenses, income, transfers, loan repayments, subscriptions, goals and goal contributions, accounts (with their current balance), big purchases, loans, and categories with their budgets. One choice gives a CSV file; several are packed into a ZIP.

!!! example "Real-world use case"
    After a Swiggy delivery arrives, Meera opens **Add Expense**, types `swiggy dinner 450 upi`, and presses Enter. The amount, UPI, and the Food category are filled in for her, because she has logged Swiggy before and the app remembered. She glances at the form, taps **Add expense**, and the whole thing takes about ten seconds.

    A moment later she notices the date should have been yesterday, since the order came last night. She taps **Undo** on the message that appeared, types the line again with the word *yesterday* added, and saves. Her Food budget bar on the Dashboard moves forward by exactly ₹450, and not by ₹900.

---

## Related Links
- [Quick Add from Your Phone](quick-add.md)
- [Adding Income](../04-transactions-income/index.md)
- [Budgets](../07-budgets/index.md)
- [Calendar](../10-calendar/index.md)

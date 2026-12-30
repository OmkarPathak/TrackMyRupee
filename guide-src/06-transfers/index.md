---
description: "Move money between your own accounts in TrackMyRupee without double-counting it as income or an expense."
---

# Transfers

Move money between your own accounts without double-counting it as income or an expense.

---

## 1. Overview

A **transfer** (the **Move Money** option in the Add menu) moves money from one account you own to another. It does not change your net worth because the money stays within your own financial ecosystem. It is excluded from your income and expense totals in Analytics and the Dashboard.

Common uses include:

- Moving your month-end surplus from a salary account into a savings or investment account
- Sweeping idle cash from a savings account into a mutual fund account
- Moving physical cash into a bank account

---

## 2. Opening the Transfer Form

- **Desktop**: Click **Add** in the top navbar, then select **Move Money**.
- **Mobile**: Tap the **+** button in the bottom tab bar, then tap **Move Money**.

A small sheet opens over the page you are on. You need at least two accounts; with only one, the sheet says so and offers **Add account**.

### Type it, check it, move it

Under **How much, and where to?**, type a line and press **Enter** or tap the arrow (**Go** on a computer):

| You type | What it picks up |
|---|---|
| `2000 hdfc to cash` | ₹2,000 from your HDFC account to your cash account |
| `credit card bill 1200` | ₹1,200 to your credit card. With more than one card, it asks which |
| `sip 5000 groww` | ₹5,000 into your Groww account |


![The Move Money sheet after typing a line](img/move-money-sheet-desktop.webp){ loading=lazy }


You then see a summary with **From**, **To**, **Date** and **Note**. Each account shows its balance now and what it will be after the move, so you can spot a mistake before it happens. Tap a line to change it, or **Edit** next to the amount. A line marked **Choose one** still needs your answer.

The button says exactly what it will do, for example **Move ₹2,000**. Afterwards a message with an **Undo** button appears for a few seconds. A move is not counted as spending.

- **Your usual** shows the moves you make most, from your own last three months. Tap one to fill in both accounts, and the amount too when it is usually the same.
- The **microphone** and **clipboard** buttons work as they do when [adding income](../04-transactions-income/index.md#speak-or-paste).

### The full form

Prefer to fill in the lines yourself? Tap **Enter details manually**; you stay in the sheet.

You need the full form only to say which funds your money went into. When you move money into an investment account, the sheet offers **Choose funds**, which takes you there with what you have filled in so far.


![The full Move Money form](img/add-transfer-desktop.webp){ loading=lazy }


---

## 3. Filling the Form

The full form has these fields:

1. **Amount**: The amount you are moving.
2. **Date**: When the transfer happens. Defaults to today.
3. **From Account**: The account money leaves.
4. **To Account**: The account money arrives in.
5. **Description** (optional): A short note such as "Monthly savings sweep".

Click **Add transfer** to save.

### Allocating a transfer to funds

When the **To Account** is a Mutual Fund, Demat, ETF, SGB, ULIP or Gold account, an **Allocate to funds** section appears. Click **Add fund** for each fund the money went into, pick the fund (or **New fund…** and type its name), and enter the **Amount** and the **Units** you were allotted. The price per unit is worked out for you. For a mutual fund you can leave the **Units** empty: they are then worked out from the NAV, as described in [Which NAV a Purchase Gets](../02-accounts/holdings.md#which-nav-a-purchase-gets). A line under the rows shows how much is allocated and how much stays as cash.

- The funds can add up to the transfer or to less; what you leave out stays as uninvested cash in the account.
- Each row becomes a purchase on that fund's page (**Investments → Market → the fund → Purchases**), tied to this transfer, so you can always see how much of it went where. The transfer list shows the funds under the description.
- It works for transfers between accounts in the same currency. You can add more rows later by editing the transfer. Deleting the transfer removes its purchases.
- A transfer that has been allocated cannot be moved to another account, or reduced below the amount allocated, until you remove those purchases.

---

!!! tip "Shortcuts on the form"
    The **Date** is three chips (**Today**, **Yesterday**, **Pick date**), as on the New Expense form. Above **From Account**, **Recent** lists the pairs of accounts you move money between most often: tap one to fill both accounts. Under **To Account**, **Often to** offers the accounts you send money to most; under **Amount**, **Amounts used before** offers the amounts you have moved between the two accounts you picked. Each shortcut only fills in the same fields you would, so you can still change anything before you save. In **Allocate to funds**, the cut-off question is two chips: **Before the cut-off** and **After the cut-off**.

## 4. What Happens After a Transfer

The transfer debits the **From Account** and credits the **To Account** immediately. Both account balances update the moment you click Add transfer.


![The list of transfers](img/transfers-list-desktop.webp){ loading=lazy }


All your transfers are listed under **Accounts → Transfers** (`/transfers/`), newest first, 20 to a page. The page has the same toolbar as the other lists:

- **Search** matches the description and either account's name.
- **Time range** (All time by default), **Sort**, and **Filter** by **From Account**, **To Account** and **Amount**. Click the **Amount** heading to sort by amount; transfers between accounts in different currencies are compared by their value in your own currency.
- The line under the title shows how many transfers match and the total moved, in your currency. A transfer from a foreign-currency account shows its own amount with the converted value underneath.

The transfer also appears in the **Transactions** list at `/transactions/` with a special transfer indicator. It does not appear in the Expenses or Income lists.

### Rules a transfer follows

- The amount must be greater than zero, and the two accounts must be different and both yours and active.
- **Different currencies**: the amount is in the **From Account's** currency and is converted for the receiving account at the current exchange rate (Rs. 8,000 into a dollar account at 80 credits $100).
- **Credit cards** can be the source: the balance simply goes further negative.
- **Locked accounts** (over your plan's limit) cannot be used.
- **Double clicks** are safe: the form carries a one-time key, so submitting twice creates one transfer.
- **Editing** a transfer moves only the difference. **Deleting** it returns the money to the From Account and takes it back from the To Account.

!!! warning "Do not log a transfer as Expense and Income"
    A common mistake is logging the outflow as an expense from one account and the inflow as income to another. This double-counts the money in your Analytics, inflating both your total expense and total income figures by the transferred amount. Always use Add → Move Money instead.

---

## 5. Setting Up Recurring Transfers for SIPs

For automated monthly investments such as a Systematic Investment Plan (SIP), set up a recurring Transfer rather than logging separate manual records each month:

1. Go to **Add → Add Subscription**.
2. Set **Transaction Type** to `TRANSFER`.
3. Set **From Account** to your bank account (for example, HDFC Salary).
4. Set **To Account** to your investment account (for example, Mutual Funds).
5. Set **Frequency** to `Monthly` and enter your SIP amount.
6. Click **Save Subscription**.

!!! tip "Prefer a guided form?"
    The [I started a SIP](../13-tmr-flows/savings-and-investments.md#i-started-a-sip) Flow does all of the above, and creates the investment account too, from one short form.

Every month, money automatically moves from your bank account balance into your Mutual Fund account's cash pool. Record which fund each instalment bought under [Holdings and Portfolio](../02-accounts/holdings.md): open the fund, choose **Buy more**, and pick the instalment in **Paid by transfer**.

!!! example "Real-world use case"
    After checking the Trends page and finding that Rs. 80,000 has been sitting idle in his SBI Savings Account for three cycles, Arjun decides to sweep Rs. 25,000 into his Mutual Funds account each month. He sets up the transfer via Add → Move Money, From Account: SBI Savings, To Account: Mutual Funds, Amount: 25,000, and clicks Add transfer. His Accounts page immediately shows SBI balance down by Rs. 25,000 and Mutual Funds up by Rs. 25,000. His net worth is unchanged but his asset allocation is now working harder.

---

## 6. Investing, Maturity and Renewals

Money moved into an investment or deposit account (an FD, RD, PPF, mutual funds and so on) counts as **invested**. Money moved back out to a bank, cash or card account counts against it. A move between two investment accounts is neither. So **Invested = money moved in, minus money taken out**, and it shows on the Dashboard's **Invested** tile and in Analytics.

An FD that matures and is renewed is the common case. Here is what happens to the numbers:

| Step | What you do | Effect on Invested |
|---|---|---|
| 1 | **Move Money** from ICICI Savings to FD 1: Rs. 1,00,000 | +1,00,000 |
| 2 | The FD matures. **Add the interest** as income (Rs. 10,000) on the FD account | none (it is income, not investing) |
| 3 | **Move Money** from FD 1 back to ICICI Savings: Rs. 1,10,000 | -1,10,000 |
| 4 | **Move Money** from ICICI Savings to FD 2: Rs. 1,10,000 | +1,10,000 |
| | **Invested for the period** | **Rs. 1,00,000** |

Only the Rs. 1,00,000 you actually put in counts. The renewal does not count as new money, and the Rs. 10,000 interest shows as income.

### When an FD matures

Open the deposit's account page. When the maturity date is within a week, or has passed, a **When it matures** card lists the two steps, with a button for each:

1. **Add interest** opens a new income entry for that account, with the source set to Investment Returns. Skip this step if the interest was paid straight into your bank account.
2. **Move Money** opens the transfer form with the deposit as the From Account.

If you renew into a new FD, move the money to the new deposit. It does not count as new investing.

!!! tip "Move Money tells you what it will do"
    Under the **To** account, a short note appears when an investment account is involved: whether the move counts as money invested, lowers Invested, or is not counted at all.

If more was taken out of investments than put in during a period, **Invested** shows a negative amount, with the words "More taken out than put in".

---

## Related Links
- [Holdings and Mutual Funds Portfolio](../02-accounts/holdings.md)
- [Accounts and Net Worth](../02-accounts/index.md)
- [Adding Expenses](../03-transactions-expenses/index.md)
- [Analytics: Spending, Cashflow and Net Worth](../11-analytics-and-health/index.md)

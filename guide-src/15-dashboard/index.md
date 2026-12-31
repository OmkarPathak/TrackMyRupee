---
title: Dashboard
description: How the TrackMyRupee Dashboard works out income, spending, savings, categories, trends and net worth for the period you are viewing.
keywords: TrackMyRupee dashboard, savings rate, spending by category, salary cycle, month on month, net worth
---

# Dashboard

The Dashboard is your month at a glance: what came in, what went out, what you kept, and where the money went. Every number on it is worked out from the transactions you have logged, in your own currency.

---

## Simple or Detailed

TrackMyRupee has two dashboards. Choose the one you want in **Settings → Profile → Your dashboard**, or on the last screen of the first-time setup.

**Simple** is one calm page with what you need each day:

- **Safe to spend today**: what is left of your budget, spread over the days left in your salary cycle. It reads *On track*, *A little ahead of pace* or, when the budget is used up, how much over you are. With no budget set it shows what you have spent, with a link to set one.
- **Income, Spent and Saved** for the cycle: the same figures as on the Detailed dashboard.
- **Coming up**: bills, EMIs and subscriptions due in the next 7 days. **Recent**: your latest transactions.
- **Net worth**, with how far it has moved since last month, then **Goals** and one small insight.
- A link to every page in the app, so nothing is hidden.

Simple always shows your current salary cycle. The period filters below belong to the Detailed dashboard, and a link that carries those filters opens the Detailed dashboard for that visit.

**Detailed** is the dashboard described on the rest of this page, with every chart and breakdown.

Accounts set up before Simple existed stay on Detailed. A line near the top of the Detailed dashboard offers Simple; close it, or choose Detailed yourself, and it does not come back.

---

## Colours (Themes)

In **Settings → Profile → Colours** you can choose from six sets of colours: Default (the usual green), Ocean, Violet, Berry, Coffee and Graphite. Tap one and the whole app changes at once, on every device you use. Light and dark is still a separate switch, and every set works with both. To go back to the original look, tap **Default**. Money in stays green and money out stays red.

## 1. Choosing the period

By default the Dashboard shows the **current month**. If you have set a salary day (see [Getting Started](../01-getting-started/index.md)), it shows the current **salary cycle** instead, for example 25 Sep to 24 Oct, and says so in the header.

Use the period picker to switch to last month, the last 3 or 6 months, this year, all time, a single month and year, or a custom date range. The charts adapt: a single month or cycle shows **daily** bars, longer periods show **monthly** bars.

!!! info "Foreign currencies"
    Amounts in another currency are converted to your currency when you log them, and every total on the Dashboard uses that converted amount.

---

## 2. The headline numbers

| Number | What it is |
|---|---|
| **Income** | All income in the period, including cashback and refunds, but not a refund you [linked to the expense or big purchase it paid back](../04-transactions-income/index.md#4-refunds-and-reimbursements-link-them-to-what-they-paid-back) (that is not income) |
| **Spent** | Expenses (each one for what it really cost: its amount less any refunds linked to it), plus the **interest** part of loan repayments (the whole repayment if you turned on [Count all loan payments as spending](../11-analytics-and-health/index.md#counting-all-loan-payments-as-spending)), plus any [big purchase](../09-capital-events/index.md) you chose to count in averages |
| **Saved** | Income minus Spent |
| **Savings rate** | Saved divided by income, leaving cashback and refunds out of the income used for the rate |
| **Invested** | Money you moved into investment accounts, minus money you took out of them. Moving money between two investment accounts does not count, so a matured FD that you renew is not counted twice. It shows a negative amount, with the words "More taken out than put in", when more came out than went in. It is shown separately and is **not** taken off Saved. See [Investing, Maturity and Renewals](../06-transfers/index.md#6-investing-maturity-and-renewals) |

The loan principal you repay is not spending: your cash goes down and your debt goes down by the same amount, so only the interest reduces your savings. This is the same definition used everywhere else in the app. See [Analytics: Spending, Cashflow and Net Worth](../11-analytics-and-health/index.md) for a worked example.

### Compared with last month

When you look at exactly one month or cycle, each number shows how it changed against the previous month (or previous cycle) as a percentage and an amount. The previous period is read with the **same filters** as the one you are viewing, so filtering to one category compares that category with itself last month.

---

## 3. Where the money went

- **Categories**: spending per category, largest first. The chart shows the top five and groups the rest as **Others**. Loan interest appears as its own line. Big purchases that you did not exclude from budget appear under their subtype name, the same way the [Budgets](../07-budgets/index.md) page counts them. The card has two tabs: **Breakdown** is the chart, and **All categories** lists every category as a bar, biggest first, with its amount and share of the total. Click a bar to see that category's expenses.
- **Budget bars**: for each category that has a limit, how much of it you have used. The bar turns amber at 85 percent and red once you pass the limit. For a period longer than a month the limit is scaled up to match (a 3-month view compares against three months of budget). On the current month the Dashboard also shows where you are heading at your current pace.
- **Payment methods**: the split of expenses by how you paid.
- **Top expenses**: your five largest single expenses in the period.
- **Income vs expenses**: income, spending and savings for each day or month, using the same definitions as the headline numbers.

### Filters

You can filter by category, payment method and account. Category and payment method narrow **spending** only: income is not tagged with them, so it stays as it is. An account filter narrows everything (income, expenses, loan repayments, big purchases and transfers) to that account.

---

## 4. Net worth

The **Net Worth** tile adds up what you hold and subtracts what you owe, including loans, credit cards and goals. Under the figure, **Available cash** shows what you can spend today: your cash and bank accounts, without deposits, investments or accounts you have set aside ([how it works](../02-accounts/index.md#available-cash)). The rules, such as how funds, deposits and loans are valued, are in [Accounts and Net Worth](../02-accounts/index.md#6-how-net-worth-is-calculated).

- **Change this month** is how far your net worth has moved since the end of last month, taken from the snapshot saved that night, so it matches the trend line. With no snapshot yet (a new account, for example) it is what you saved this month, the same figure as Saved.
- The **allocation** chart splits what you hold by type (cash and bank, fixed income, investments and so on). Credit cards and loans are liabilities, so they never appear as a slice.
- The small trend line shows your net worth at the end of each of the last six months, from the snapshots TrackMyRupee saves every night, then continues forward at your recent average saving. A month with no snapshot is worked back from today's net worth by that month's savings, so the line is always complete, but for those months it is an estimate. Snapshots are kept daily for 90 days, then one per month.

---

## 5. Year-to-date projection

When you are saving, the Dashboard can tell you where you would end the year if you keep this pace. It takes your savings for the year so far (income minus the same Spent as above), divides by the months passed, and extends that average to the months left. If your savings so far are zero or negative, no projection is shown.

---

## Related Links
- [Analytics: Spending, Cashflow and Net Worth](../11-analytics-and-health/index.md)
- [Budgets](../07-budgets/index.md)
- [Accounts and Net Worth](../02-accounts/index.md)
- [big purchases](../09-capital-events/index.md)
- [Search and Filters](../14-filters-and-search/index.md)

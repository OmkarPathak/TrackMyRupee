title: Loans
description: Track loan repayments, outstanding principal, and differences between EMI and bullet-style loan behavior in TrackMyRupee.
keywords: TrackMyRupee loans, EMI, gold loan, bullet repayment, outstanding principal

# Loans

Track your active loans, watch repayment progress, and let the app calculate your remaining principal automatically.

!!! note "Plan required"
    The Loans feature is available on the Plus and Pro plans. **Plus** lets you track **one active loan at a time**, **Pro** has no limit. A loan that is fully paid off no longer uses up your allowance, so on Plus you can add your next loan as soon as the current one closes. On the Free plan the Loans pages take you to the pricing page. If you move to a smaller plan with more loans than it includes, the oldest one stays open and the others are **locked**: they stay in the list and in your net worth, but they cannot be opened until you upgrade. See [When a plan ends](../23-plans-and-billing/index.md#when-a-plan-ends).

!!! tip "The quickest way to add a loan"
    The [I took a loan](../13-tmr-flows/debt.md#i-took-a-loan) Flow creates the loan, its interest rate, a recurring EMI, and an optional down payment from one short form, and shows you the calculated EMI before you confirm.

---

## 1. Opening the Loans Page

Navigate to **Sidebar → Loans** on desktop, or go to **More → Loans** on mobile.


![The Loans and Liabilities page](img/loans-list-desktop.webp){ loading=lazy }


Click **Add** to open the **I took a loan** guided setup, which also adds the repayment schedule and can add the EMIs already paid. For the one-screen Add New Loan form described below, choose **Quick add** at the top of the guided setup.

---

## 2. Filling the Loan Form

Complete the following required fields:


![The Add New Loan form](img/add-loan-desktop.webp){ loading=lazy }


1. **Loan Name**: A short label, for example "HDFC Home Loan" or "Personal Loan Oct 2024".
2. **Loan Type**: Home Loan, Car Loan, Personal Loan, Education Loan, Business Loan, or Other.
3. **Currency**: Defaults to your profile currency.
4. **Principal Amount**: The total amount borrowed. It must be more than zero.
5. **Interest Rate (%)**: The annual interest rate, from 0 to 100.
6. **Duration (Months)**: The total repayment tenure, from 1 to 600 months.
7. **Start Date**: The date the loan was disbursed.
8. **Add the loan amount to an account** (on by default): the account the lender paid the loan into (**Received in account**, which starts on the account you use most). The amount is added to that account's balance as money received. It is not income. Switch it off if you have already entered the money by hand.

As you fill in the numbers, the form shows a live **Estimated Monthly EMI** preview at the bottom.

Click **Create Loan** to save. The rate you enter becomes the loan's first interest rate, effective from the start date.

!!! info "Interest-only and bullet loans"
    This form creates a standard **EMI** loan. For a loan where you pay only interest each month and settle the whole principal at the end (a bullet or interest-only loan, such as many gold loans), use the [I took a loan](../13-tmr-flows/debt.md#i-took-a-loan) Flow and choose that repayment type. These loans show a schedule of interest-only payments, with the full principal due with the last payment. The same Flow also lets you enter a loan you are already part-way through (principal already paid before you started tracking).

You can also try the numbers first with the free [EMI calculator](https://trackmyrupee.com/loan-emi-calculator/), which works without signing in.

---

!!! tip "Loan type"
    **Loan Type** is a row of chips with an icon each (Home, Car, Personal, Education, Business, Other): tap one.

## 3. How Repayments Are Logged

There are two ways, and you can mix them.

**Automatically, with a subscription.** Set up a recurring **Loan Repayment** (**Add → Add Subscription**, Transaction Type `Loan Repayment`, linked to the loan). Each time the recurring engine posts it, the repayment is split into interest and principal for you. See [Subscriptions](../05-transactions-recurring/index.md). The [I took a loan](../13-tmr-flows/debt.md#i-took-a-loan) Flow sets this up for you.

**Quickest, with Pay EMI.** Open **Add → Pay EMI** (on a phone, tap **+** then **Pay EMI**). The amount is filled in from your loan, **Paid from** starts on the account you used last time, and the date is today. Tap **Record EMI**. The split between principal and interest is worked out for you; open **Split into principal and interest** only if you want to type your own. With more than one loan, pick which one at the top. On the Free plan Pay EMI is marked **Plus**.

![The Pay EMI page](img/pay-emi-desktop.webp){ loading=lazy }

**By hand, from the loan page.** Open the loan and use **Record Repayment**. Enter the **amount**, the **account** it was paid from, and the **date** (it cannot be in the future). You can leave the split blank, and TrackMyRupee estimates the interest from the current balance and rate and treats the rest as principal. Or fill in the **principal** and **interest** portions yourself; they must add up to the amount. If you pay more principal than is left, the extra is trimmed, so you can pay a loan off in full. Tick **Make this a recurring loan repayment** to turn it into a subscription with the same amount.

In the window, changing the **principal portion** fills in the **interest portion** (and the other way round), so the two always add up to the amount.

Either way, the account you paid from goes down by the amount, and the remaining principal goes down by the **principal portion only**. To undo a repayment, delete it from the **History** tab and the money goes back to the account.

### How interest is worked out

Interest each month is the **annual rate divided by 12, applied to the balance still owed**: at 12 percent on Rs. 1,00,000, the first month's interest is Rs. 1,000. This is the same rule the EMI formula and the schedule use, so what is posted always matches the schedule. As the balance falls, so does the interest and more of each EMI goes to principal.

### When the rate changes

Use **Update Interest Rate** on the loan page and give the **New Annual Rate** and the date it is **Effective From**. A rate only applies from its effective date: a rate you enter for next month does not change this month's interest. When the app catches up several months of EMIs, each month uses the rate that was in force in that month.

Choose **What stays the same?**. **Keep my EMI** (the default, and what banks do) leaves your EMI as it is: when the rate goes up the loan runs longer, and when it goes down it ends sooner. **Keep the end date** leaves the end of the loan where it is and changes the EMI instead (your recurring EMI schedule is updated for you once the rate is in force).

A rate you record for a future date shows as **Upcoming** in the **Interest Rate History**. The **Interest Rate** at the top of the page and the schedule keep using the rate in force today, and switch on the effective date.

### Down payments and prepayments

A lump sum, such as a down payment or a prepayment, is recorded as a [big purchase](../09-capital-events/index.md) with the subtype **Loan Down Payment** or **Loan Prepayment**, linked to the loan (the loan page has an **Add big purchase for this Loan** shortcut). It counts fully as principal paid. Big purchases with other subtypes do not change the loan.

### Recording the money you received

When the lender pays the loan into your account, the loan page has a **Money received** card with a **Record amount received** button. Choose the account it arrived in, the amount (it starts as the loan amount you have not recorded yet) and the date. The amount is added to that account's balance, and the loan's balance in the ledger grows with it. It is **not income**, so your income and savings figures do not change.

New loans set up through [Guided Setup](../13-tmr-flows/debt.md) record this for you. **Loans you added earlier are left as they are**, because many people already entered the money by hand: if yours is not in the account's balance yet, use **Record amount received** once. To undo it, delete the entry from the card or from the account's activity list, and the amount is taken out of the account again. To change an amount, delete it and record it again.


### Loans the lender pays out in stages (pre-EMI interest)

Home loans, and some others, are paid out in stages as the work progresses. Until the full EMI starts you pay **interest only**, every day on the money paid out so far. Banks call it pre-EMI interest.

- **Setting it up.** In the Add Loan form and in the **I took a loan** Flow, choose **In stages** under **How is the money paid out?**. Enter the amount paid out so far, the date the full EMI starts, the day of the month the bank takes the interest, and the account it is paid from. The Flow adds a step for this, and its review lists the first payout and the interest-only stretch.
- **Each later payout.** Record it on the loan page with **Record amount received** as it arrives.
- **On a loan you already have.** The **Pre-EMI interest** card on the loan page has **Set up pre-EMI interest**. The months that were already due are added straight away.
- **How the interest is worked out.** For each day, the amount paid out so far times the loan's rate, divided by 365. A later payout raises the interest from the day it arrives, and a rate change applies from its date. This is an estimate: banks round differently.
- **It adds itself.** After each bill day (and for the last time on the day the full EMI starts) the month's interest is added as an interest-only payment from the account you chose. It counts as interest paid on the loan, takes nothing off the principal, and the loan's balance does not change. Switch off **Post the interest every month** to record each month yourself.
- **Correct a month.** Use the pencil on a month to enter the bank's figure. It replaces the estimate and the account is adjusted by the difference. A month you delete stays deleted and is not added again.
- **The full EMI.** Its schedule starts on the date you gave, so the first EMI is posted then.

!!! note "How the EMI is worked out"
    For a loan paid out in stages, the EMI and the schedule start on the date the full EMI starts and run over the months left of the loan's term. They are worked out on the money paid out so far, so they rise as you record each later payout. When you create the schedule in the **I took a loan** guided setup, the EMI is worked out on the first payout, the way lenders do; the loan page offers to update it as each later stage comes in. They can still differ from your bank's figures: use your bank's EMI when you create the schedule.

### Loans you add for the past

The Add Loan form records the loan and, if you ask, the amount received. It does **not** add the EMIs from the months since the loan began, so a loan that began months ago starts with no repayments and shows the whole principal as owed. To bring it up to date, use **Record Repayment** on the loan page for each EMI, or use the **I took a loan** Flow and turn on **Create historical entries** on its Repayment Schedule step: the review then says how many past EMIs it will add. Leave the option off and the review says they are not added.

### Topping up a loan

If you borrow more on a loan you already have, use **Top up** at the top of the loan's page. Fill in:

- **Amount added** and **Date**: the extra amount is added to what you owe from that date.
- **Received in account** (optional): if the lender paid it into one of your accounts, it is added to that balance and is not counted as income.
- **Months added to the term** and **New interest rate (%)** (both optional): when the top-up also lengthens the loan or changes its rate.
- **Note** (optional).

Before you save, the form shows what you **would owe** and what the **EMI would be about**. The EMI is only a suggestion: you decide whether to update your repayment schedule. After saving, the loan's total amount and remaining balance include the top-up, and the same suggestion is shown again.

To undo a top-up, delete it from the loan's page: the amount that came with it is taken out of the account again. An amount received that came with a top-up cannot be deleted on its own, only together with the top-up.

### Where the money you received shows

Every amount you record as received also appears in the main **Transactions** list as **Loan received**, with the loan's name, the account and the amount, in green with a plus sign. It is money in that is neither income nor spending, so it is left out of every total, including your savings rate. You can find it with the **Loan received** type filter or by searching for the loan's name, and delete it from there like the entry on the loan's page.

---

## 4. Reading the Paid-Off Percentage and Remaining Balance

On the Loans list page, each loan card shows:


![A loan with its overview cards](img/loan-detail-desktop.webp){ loading=lazy }


- A paid-off percentage bar: how much of the original principal is gone, counting EMI principal, capital-event prepayments, and any principal you had already paid when you started tracking
- The remaining principal

At the top, **Total Remaining Debt** adds up the remaining principal of all your active loans. If a loan is in a different currency from your own, it is converted to your currency for these totals, while each card keeps its own currency.

Use the **Active**, **Paid Off**, and **All Loans** tabs to switch between loans still running and finished ones. Click any loan card to open its detail page, which shows the repayment history, the amortization schedule, the principal-versus-interest breakdown, the interest rate history, and any linked big purchases.

### The amortization schedule

The **Schedule** tab lists the payments still to come: from this month until the end of the term, using the remaining balance and the rate in force today. The last payment clears whatever is left. A loan that has not started yet shows its whole term from the start date, and a loan past its term that still owes money shows one final payment. Interest-only and bullet loans show interest every month and the principal with the last payment.

### Pay 1 Extra EMI a Year

For an EMI loan, the **Overview** tab shows what you would save by paying one additional EMI against the principal each year: the **time saved** and the **interest saved**. It is an estimate based on the current balance and rate.

---

## 5. What Happens When a Loan Is Fully Paid Off

When the remaining principal reaches zero, whether through repayments or a prepayment, TrackMyRupee automatically marks the loan as **closed** (inactive). You do not need to do anything manually.

The closed loan moves to the **Paid Off** tab for your records, and its **EMI subscription stops at once**, so it no longer shows as renewing soon or on the calendar. Until then, what you owe counts against your net worth on both the Dashboard and the Accounts page, whether or not you made a loan account for it. Once closed, it no longer counts as a liability, and on the Plus plan it frees your loan slot. The status always follows the numbers: if you delete the last repayment, or raise the principal when you edit the loan, it reopens by itself.

### Editing and deleting a loan

Use **Edit** to change the name, type, principal, term, start date, or rate. If the loan has only one rate, editing the rate changes that rate; if you have added rate changes since, they are left as they are (use **Update Interest Rate** for new ones). **Deleting** a loan removes all its repayments (and gives the money back to the accounts they were paid from) and its recurring repayment. Big purchases you had linked to it are kept, just unlinked.

!!! example "Real-world use case"
    Ravi took a Rs. 1,20,000 personal loan 6 months ago to fund a travel trip. He adds it to TrackMyRupee with Principal Amount Rs. 1,20,000, Interest Rate 14 percent, Duration 12 months, and the disbursement date. The app calculates his estimated EMI at approximately Rs. 10,774 per month. Each time he makes a payment, the recurring engine auto-posts a Loan Repayment entry, and the paid-off percentage bar on the loan card ticks upward, giving him a visible motivation to make an extra prepayment and close it in 10 months instead of 12.

---

## Related Links
- [Accounts and Net Worth](../02-accounts/index.md)
- [Recurring Transactions and Subscriptions](../05-transactions-recurring/index.md)
- [big purchases](../09-capital-events/index.md)

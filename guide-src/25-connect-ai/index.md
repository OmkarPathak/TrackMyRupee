---
title: Connect with your AI
description: Connect Claude or ChatGPT to TrackMyRupee and ask about your money in your own words. It sees only what you choose to share, can add entries if you allow it, and you can disconnect at any time.
keywords: TrackMyRupee Claude, TrackMyRupee ChatGPT, AI assistant, MCP connector, custom connector, ask about spending, add expense with AI
---

# Connect with your AI

Ask Claude or ChatGPT about your money in your own words: *"How much did I spend on food last month?"* The assistant reads the figures from your TrackMyRupee account and answers.

It can **read** what you choose to share. If you also allow it, it can **add** expenses, income and transfers for you. It can never change or delete your other records, and it cannot move real money.

!!! info "Pro plan"
    Connecting an AI assistant needs **TrackMyRupee Pro** (the Pro trial counts).

---

## 1. Copy your link

In TrackMyRupee, open **Settings**, then **Connect with your AI**, and choose **Copy link**.

## 2. Add it to your assistant

### In Claude

On [claude.ai](https://claude.ai) or the Claude desktop app:

1. Open **Customize**, then **Connectors**.
2. Choose **+ Add**, then **Add custom connector**.
3. Paste your link. If Claude asks for a sign-in method, keep the suggested one (**OAuth**).
4. Choose **Add**, then **Connect**.

Once it is added, it also works in the Claude app on your phone.

!!! note "Claude plans"
    On Claude's free plan you can add one custom connector. On a Claude **Team** or **Enterprise** account, an owner of the organisation has to add the connector first; after that you connect it yourself.

### Or add it in ChatGPT

OpenAI offers custom connections on ChatGPT **Business, Enterprise and Edu** accounts, on the web. An admin or owner may have to add it.

1. Open [Plugins](https://chatgpt.com/plugins).
2. Choose the **+** button, then **Add custom MCP server**.
3. Give it a name, paste your link as the connection URL and keep **OAuth** as the sign-in method.
4. Accept the warning, then choose **Create as a plugin**.

## 3. Choose what to share

A TrackMyRupee page opens. Sign in if asked, tick what the assistant may do, and choose **Allow**.

| You tick | The assistant can read |
|---|---|
| **Account names and balances** | Your active accounts and their balances |
| **Transactions: date, amount, category, description and account** | Your expenses, income, transfers and other money movements, with totals |
| **Budgets and spending by category** | Each category's budget, what is spent and what is left |

### Let it add entries

**Add expenses, income and transfers** is a separate choice and is not ticked to begin with. Tick it if you want to say *"Add 450 for lunch today from my savings account"* and have it recorded.

!!! note "Not on the page?"
    We are turning this on gradually, so you may not see the choice yet. If you connected your assistant before you got it, choose **Disconnect** in TrackMyRupee and connect again to be asked.

## 4. Ask

* "What are my account balances?"
* "How much did I spend last month, by category?"
* "Show my payments to Swiggy this year."
* "Which budgets am I close to crossing?"
* "How much did I save this month?"

An assistant can be wrong. Check anything important in the app.

## 5. Add entries by asking

If you ticked it, you can also say:

* "Add 450 for lunch today from HDFC Bank."
* "I got my salary, 80,000, into HDFC Bank."
* "Record 5,000 moved from HDFC Bank to Axis Savings."
* "Undo that."

How it stays safe:

* **It asks instead of guessing.** If the account or category is not clear, it is given your list to ask you from.
* **No doubles.** An entry with the same amount, date and account as one you already have is not added until you say it is a second one.
* **You can see what it added.** A small stars symbol marks these entries under **Transactions**, **Expenses**, **Income** and **Transfers**, and one notification a day sums them up.
* **You can undo it.** Open **Settings**, then **Connect with your AI**. **Added by your assistant** lists the last 90 days, each with **Undo**, which also puts your balances back. The assistant itself can undo only what it added in the last 24 hours, and not after you have edited it.
* **There is a limit** of 50 entries in 24 hours.

It cannot add budgets, loans, investments or subscriptions, and it cannot edit an entry.

## What it never sees

* Your private notes. Anything you typed into a name or a description, an account number for example, is read as you wrote it.
* What you hold inside your investment accounts, savings goals, family data and Insights. An investment bought or sold does show among your transactions, with its name.
* Anything you did not tick.
* Anyone else's records.

What the assistant reads to answer you goes to its company (Anthropic for Claude, OpenAI for ChatGPT), and is handled under that company's terms and your settings there.

A repeating entry that falls due today may be missing from an answer until you have opened the app.

## Disconnect

Open **Settings**, then **Connect with your AI**, and choose **Disconnect**. The assistant loses access at once. Changing or resetting your password disconnects every app too.

Remove it from the assistant as well: in Claude under **Customize**, then **Connectors**; in ChatGPT under **Plugins**.

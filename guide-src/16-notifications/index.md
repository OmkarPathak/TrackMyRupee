---
title: Notifications and Reminders
description: What TrackMyRupee notifies you about, when, and how to control it - the bell, push notifications, email digests and the daily reminder.
keywords: TrackMyRupee notifications, reminders, push notifications, budget alerts, goal milestones
---

# Notifications and Reminders

TrackMyRupee tells you about things that need your attention: a bill that is about to fall due, a budget you are close to, a goal you have hit. This page lists every alert, when it fires, and how it reaches you.

---

## 1. The bell and the Notifications page

The **bell** shows your open alerts in two groups: **Needs you** first, with what is due soonest on top, then **Good to know**. The red badge counts **all** your unread alerts (it reads **9+** once there are more than nine). On a computer the bell is in the top bar and lists the latest nine.

On a phone each alert has a button for the next step, such as **Pay now** or **Move money**. If now is not a good time, tap **Remind me tomorrow**: the alert leaves the list and comes back the next day. **Undo** brings it back at once.

Open **Notifications** (`/notifications/`) for the full list, 20 to a page. **Mark all as read** clears the badge in one go. Alerts are kept for 90 days, except goal milestones, which are kept so that they are never announced twice.

---

## 2. What you get alerted about

| Alert | When it fires |
|---|---|
| **An account is short** | When the payments of the next 5 days need more than an account will have. It says how much is missing, and **Move money** opens with the amount filled in |
| **Payment or income coming up** | The day before a subscription, recurring income, recurring transfer or insurance premium is due. Several on the same day are one alert |
| **Card bill** | 3 days before the payment due day you set on a credit card, with what you owe. If you set only the billing day, you hear 3 days before the bill closes |
| **EMI due** | On the day an EMI is due, for a loan that is not on a schedule. **Record it** adds the same amount as last time |
| **Budget close to its limit** | When a category reaches its warning level, or is on pace to run out early (see [Budgets](../07-budgets/index.md)). It says how much a day keeps you within it |
| **Budget over its limit** | When that category goes over its limit |
| **Added twice?** | When two entries have the same day, amount, account and description |
| **Price went up** | When a subscription's latest entry is at least 5% above the amount you set. Plus and Pro |
| **Deposit maturing** | 7 days before a deposit matures, with about how much you will get |
| **Goal milestone** | When a [goal](../12-goals/index.md) reaches **50%**, **90%** and **100%**. Each is sent **once, ever**: a goal that stays at 60% does not remind you every month. If one deposit jumps a goal from 40% to 100%, you get the 100% alert only |
| **Greetings** | On the new year, and up to 3 days before Holi, Eid, Raksha Bandhan, Diwali and Christmas, so there is time to set a limit |
| **Financial year** | Mid-March (the year is ending), 1 April (a new one begins) and mid-July (tax returns). Like the festivals, for people who use rupees |
| **A monthly look** | Early in the month: last month in [Analytics](../11-analytics-and-health/index.md). Around the 11th: what is still to come, in the [Calendar](../10-calendar/index.md). Around the 20th: your net worth |
| **Plan ending** | 2 days before a paid plan (Plus or Pro, not lifetime) ends |
| **Currency change** | When recalculating your history to a new base currency finishes, or fails |

Recurring and budget alerts are sent **at most once a month** for each item, and an alert goes away by itself once it is sorted out. Choose which kinds you want in **Settings → Profile → Alerts**. Your plan's limits apply here too: you are alerted only for the subscriptions, budget categories and goals your plan keeps open.

---

## 3. How alerts reach you

- **In the app**: always, in the bell and on the Notifications page.
- **Push notifications**: if you have turned them on in your browser or in the installed app. You get **at most one a day, never at night**, and it opens the page it is about. On Android and computers it can also have buttons, so an EMI can be recorded from the lock screen. An iPhone shows no buttons: tap it to open the app.
- **What the lock screen shows**: no names or amounts, unless you turn on **Show names and amounts** in **Settings → Profile**. **Send alerts to my phone** turns these pushes off.
- **Permission**: Allow notifications when your browser asks, and open the app once on each device you want them on.
- **Email**: Plus and Pro get one **digest** a day listing everything new (a single alert is sent with its own title instead). Free accounts get no alert emails.

---

## 4. The daily expense reminder

Once a day you can get a push reminder to log your expenses. It is **skipped on any day you have already added an expense**, and it does not create an entry in the bell.

It arrives at **9 pm IST**, on every plan, including Free. Turn it on or off in **Settings → Profile → Daily expense reminder**. The switch is on by default, but a reminder can only reach a device that has push turned on.

**You do not need to install the app.** In Chrome, Edge, Firefox and Safari on a computer or Android phone, tap **Remind me at 9 pm** (on the dashboard, in the setup wizard, or in Settings) and allow notifications when the browser asks. Settings shows whether reminders are on, off or blocked for the browser you are using.

**On iPhone and iPad** push only works from the installed app: tap Share, choose **Add to Home Screen**, open TrackMyRupee from your Home Screen, then turn reminders on.

If you tap **Not now** on the dashboard card it comes back after 3 days, then 7, 14 and 30, and then stays away. You can always turn reminders on from Settings.

---

## 5. Common questions

**I added a transaction but my budget alert has not come.** Alerts are checked by a scheduled job, not the moment you save, so they arrive on its next run. The Budget page itself updates immediately.

**I get the same alert every month.** Recurring and budget alerts are monthly by design, because your bill and your spending are monthly. Goal milestones are one-time.

**I turned push on but nothing arrives.** Push needs a browser that supports it (on iPhone, the installed app) and notification permission for the site. If you tapped Block once, allow notifications again in the browser's site settings (the lock icon next to the address). See [the mobile app](../20-mobile-app/index.md).

---

## Related Links
- [Budgets](../07-budgets/index.md)
- [Savings Goals](../12-goals/index.md)
- [Recurring and Subscriptions](../05-transactions-recurring/index.md)
- [Accounts](../02-accounts/index.md)

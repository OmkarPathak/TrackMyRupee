# Market holidays (movable days with no NAV)

`nav_rules` knows weekends and the fixed-date holidays (26 Jan, 14 Apr, 1 May, 15 Aug, 2 Oct, 25 Dec). The rest move
every year (Holi, Good Friday, Diwali, Eid...), so they live in the `MarketHoliday` table, which `nav_rules.load_holidays`
reads when a mutual fund purchase is priced. The table is filled by one command.

## Where the list comes from

In this order: `--file holidays.json`, or `--url https://...` (or the `MARKET_HOLIDAYS_URL` setting), or the list that
ships with the app (`expenses/data/market_holidays.json`). There is no automatic feed: the exchange does not offer
one that a script may use, so the list is maintained by hand once a year (see below). A page you host yourself, with
the same JSON, lets you update it without a deploy.

## Loading it

```bash
python manage.py sync_market_holidays --dry-run     # see what would change
python manage.py sync_market_holidays               # this year and the next, from the list that ships with the app
```

Years are relative to the day it runs: with no `--year` it loads this year and the next. It is safe to repeat: a date
already in the table is updated, never duplicated. Other options:

| Option | What it does |
|---|---|
| `--year 2027` (repeat) | load only these years |
| `--file holidays.json` | read the list from a file instead of the one that ships with the app |
| `--url https://...` | fetch the list from a page (or set `MARKET_HOLIDAYS_URL`) |
| `--include-unconfirmed` | also load entries marked `"confirmed": false` |
| `--prune` | remove dates of the loaded years that are no longer in the list |
| `--dry-run` | show what would change, write nothing |

A bad or unreachable list makes the command exit with an error, so a cron job fails loudly.

## Once a year

1. When the exchange publishes next year's trading holidays (around December), add the year to
   `expenses/data/market_holidays.json` from the circular (nseindia.com > Resources > Exchange Communication >
   Holidays), listing only weekdays that are not fixed-date holidays, and deploy.
2. Run the command, or let the cron job do it:

```bash
# crontab: 06:00 on 2 January every year (the day is for the year it runs in: it loads that year and the next)
0 6 2 1 * cd /path/to/app && python manage.py sync_market_holidays

# or from an external service such as cron-job.org (POST or GET, secret in a header):
curl -X POST -H "X-Cron-Secret: $CRON_SECRET" "https://trackmyrupee.com/api/cron/sync-market-holidays/"
#   optional: ?year=2027&year=2028   &prune=1   &include_unconfirmed=1
```

An entry in the file can carry `"confirmed": false`: it is skipped (and named in the output) until someone has checked
the date against the circular. A day listed as a holiday that was really a trading day would price purchases at the
wrong NAV, so only checked dates are loaded by default.

## What it does and does not fix

Standard (equity, hybrid, debt) funds still find the right NAV when a holiday is missing from the table, because a
purchase is priced at the first NAV actually published on or after the date. Liquid and overnight funds look back
to the last NAV the fund published, so they do not depend on the table either. The table makes the *predicted* date
of a pending purchase right, and keeps the calendar correct for the fixed rules in `nav_rules`.

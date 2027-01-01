"""The expenses behind the Spending tab, read once: what was a bill, what looks like one, and what an ordinary month costs.

Nothing here is about a phone: these are figures any page can use. Everything works on ``Entry`` rows, so a page that shows
several of them costs one read of the expenses and one of the schedules.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import cached_property
from typing import NamedTuple
from uuid import UUID

ZERO = Decimal('0')
MONTHS_BACK = 6                            # how many full months an ordinary month is the average of
BILL_RUN = 3                               # this many months in a row before a payment looks like a bill
BILL_GAP = (24, 38)                        # days from one payment of a monthly bill to the next
BILL_SWING = Decimal('1.35')               # the dearest payment of a bill against its cheapest (electricity moves, rent does not)
RECURRING_MARK = '(recurring)'             # what a schedule adds to the description of the expense it records
OFTEN = ('DAILY', 'WEEKLY', 'BIWEEKLY', 'MONTHLY')

_MONTH_WORDS = re.compile(r'\b(jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|sep(t(ember)?)?|oct(ober)?|nov(ember)?|dec(ember)?)\b')


class Entry(NamedTuple):
    uuid: UUID
    day: date
    text: str
    category: str
    amount: Decimal                        # in the person's own currency, less anything refunded
    method: str


@dataclass(frozen=True)
class Bill:
    """Payments that come round every month but are not one of the person's subscriptions or bills."""
    name: str
    category: str
    amount: Decimal                        # the last one
    last: Entry
    months: int                            # in a row, up to the last one
    entries: tuple[Entry, ...]


@dataclass(frozen=True)
class Due:
    name: str
    category: str
    amount: Decimal
    day: date
    frequency: str
    uuid: UUID


def add_months(first: date, step: int) -> date:
    index = first.year * 12 + first.month - 1 + step
    return date(index // 12, index % 12 + 1, 1)


def plain(text: str) -> str:
    """A description without the parts that change every month: "Rent Dec 2026" and "Rent Jan 2027" are the same payment."""
    text = re.sub(r'[\d/#:.,_()\-]+', ' ', (text or '').lower().replace(RECURRING_MARK, ' '))
    return ' '.join(_MONTH_WORDS.sub(' ', text).split())


def looks_like_bills(entries: Iterable[Entry]) -> list[Bill]:
    """The payments among these that come about a month apart, for about the same amount, three times or more in a row."""
    groups: dict[str, list[Entry]] = {}
    for entry in entries:
        if entry.amount > 0:
            groups.setdefault(plain(entry.text) or plain(entry.category), []).append(entry)
    found = []
    for name, rows in groups.items():
        if not name or len(rows) < BILL_RUN:
            continue
        rows.sort(key=lambda e: e.day)
        run = [rows[0]]
        runs = [run]
        for entry in rows[1:]:
            if BILL_GAP[0] <= (entry.day - run[-1].day).days <= BILL_GAP[1]:
                run.append(entry)
            else:
                run = [entry]
                runs.append(run)
        if len(rows) > sum(len(r) for r in runs if len(r) >= BILL_RUN) * 1.3:       # bought now and then, not once a month
            continue
        for run in runs:
            amounts = [e.amount for e in run]
            if len(run) >= BILL_RUN and max(amounts) <= min(amounts) * BILL_SWING:
                last = run[-1]
                found.append(Bill((last.text or last.category).strip(), last.category, last.amount, last, len(run), tuple(run)))
    return sorted(found, key=lambda b: b.amount, reverse=True)


class SpendLog:
    """The expenses of a page's period and of the last months before today, with the toolbar's filters."""

    def __init__(self, page):
        self.page = page
        self.this_month = page.today.replace(day=1)
        self.months = [add_months(self.this_month, step) for step in range(-MONTHS_BACK, 0)]       # the full months before this one

    @cached_property
    def all(self) -> list[Entry]:
        from ..models import Expense
        from ..refunds import NET_EXPENSE
        page = self.page
        rows = Expense.objects.filter(user=page.user, date__gte=min(page.period.start, self.months[0]), date__lte=max(page.period.end, page.today))
        if page.categories:
            rows = rows.filter(category__in=page.categories)
        if page.account_ids:
            rows = rows.filter(account_id__in=page.account_ids)
        rows = rows.order_by('date', 'id').annotate(cost=NET_EXPENSE)
        return [Entry(u, d, t or '', c or '', a or ZERO, m or '') for u, d, t, c, a, m in rows.values_list(
            'uuid', 'date', 'description', 'category', 'cost', 'payment_method')]

    @cached_property
    def period(self) -> list[Entry]:
        start, end = self.page.period.range
        return [e for e in self.all if start <= e.day <= end]

    @cached_property
    def schedules(self) -> list:
        """The active schedules that cost money, of every kind but a loan's (its interest is not an expense entry)."""
        from ..models import RecurringTransaction
        return list(RecurringTransaction.objects.filter(user=self.page.user, is_active=True, transaction_type__in=('EXPENSE', 'INSURANCE_PREMIUM')))

    @cached_property
    def _scheduled_texts(self) -> tuple[set[str], set[str]]:
        def texts(kinds):
            return {s.description.strip().lower() for s in self.schedules if s.transaction_type in kinds and (s.description or '').strip()}
        return texts(('EXPENSE',)), texts(('EXPENSE', 'INSURANCE_PREMIUM'))

    def planned(self, entry: Entry) -> bool:
        """Whether an expense matches one of the person's subscriptions or bills (the Dashboard's Spend Ratio has the same rule)."""
        text = entry.text.lower()
        return RECURRING_MARK in text or text.strip() in self._scheduled_texts[0]

    def scheduled(self, entry: Entry) -> bool:
        """The same, and insurance premiums with a schedule too: what must not be counted as ordinary spending as well."""
        return self.planned(entry) or entry.text.strip().lower() in self._scheduled_texts[1]

    @cached_property
    def bills(self) -> list[Bill]:
        known = {plain(text) for text in self._scheduled_texts[1]}
        return [b for b in looks_like_bills(e for e in self.all if not self.scheduled(e)) if plain(b.name) not in known]

    @cached_property
    def current_bills(self) -> list[Bill]:
        """Those still going on: the last payment is not much more than a month old."""
        return [b for b in self.bills if (self.page.today - b.last.day).days <= BILL_GAP[1]]

    @cached_property
    def _bill_ids(self) -> set[UUID]:
        return {e.uuid for b in self.bills for e in b.entries}

    def is_bill(self, entry: Entry) -> bool:
        """A fixed cost: one of their bills, or what looks like one."""
        return entry.uuid in self._bill_ids or self.scheduled(entry)

    def like_bill(self, entry: Entry) -> bool:
        return entry.uuid in self._bill_ids

    # ── An ordinary month, and the ones to come ──────────────────────
    @cached_property
    def by_month(self) -> dict[date, Decimal]:
        """What the expenses of each of the last full months came to."""
        out = dict.fromkeys(self.months, ZERO)
        for entry in self.all:
            month = entry.day.replace(day=1)
            if month in out:
                out[month] += entry.amount
        return out

    @cached_property
    def usual(self) -> tuple[Decimal, int]:
        """(an ordinary month without the bills that have a schedule, how many months that is the average of)."""
        sums = dict.fromkeys(self.months, ZERO)
        for entry in self.all:
            month = entry.day.replace(day=1)
            if month in sums and not self.scheduled(entry):
                sums[month] += entry.amount
        counted = [month for month in self.months if self.by_month[month] > 100]
        return (sum((sums[m] for m in counted), ZERO) / len(counted), len(counted)) if counted else (ZERO, 0)

    def due(self, first: date, last: date) -> list[Due]:
        """What the schedules will take between two dates, in order."""
        from ..calendar_data import occurrences
        from ..budgets import normalize_category
        wanted = {normalize_category(c) for c in self.page.categories}
        out = []
        for s in self.schedules:
            if (wanted and normalize_category(s.category or '') not in wanted) or (self.page.account_ids and s.account_id not in self.page.account_ids):
                continue
            out += [Due(s.description, s.category or '', s.base_amount or s.amount, day, s.frequency, s.uuid) for day in occurrences(s, first, last)]
        return sorted(out, key=lambda d: (d.day, d.name))

    def by_category(self, name: str) -> list[Decimal]:
        """One category's spending in each of the last full months."""
        out = dict.fromkeys(self.months, ZERO)
        for entry in self.all:
            month = entry.day.replace(day=1)
            if entry.category == name and month in out:
                out[month] += entry.amount
        return list(out.values())


def spend_log(page) -> SpendLog:
    """The page's log, made once."""
    log = getattr(page, '_spend_log', None)
    if log is None:
        log = page._spend_log = SpendLog(page)
    return log


def last_day(first: date) -> date:
    return add_months(first, 1) - timedelta(days=1)

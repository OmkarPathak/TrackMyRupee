"""Market holidays: the movable days (Holi, Good Friday, Diwali...) on which no NAV is published.

`nav_rules` knows weekends and the fixed-date holidays. The rest move every year, so they come from a list that is
loaded into the MarketHoliday table (which nav_rules reads) by `manage.py sync_market_holidays`.

The list is a JSON file (the one that ships with the app, a file given with --file, or a page given with --url or the
MARKET_HOLIDAYS_URL setting), in this shape:

    {"years": {"2027": [{"date": "2027-03-22", "name": "Holi"}, {"date": "2027-04-02", "name": "Good Friday", "confirmed": false}]}}

An entry marked "confirmed": false is left out unless asked for. Loading is repeatable: a date already in the table
is updated, never duplicated, and (with prune) a date of the years loaded that is no longer in the list is removed.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from django.utils import timezone

from . import nav_rules

BUNDLED_FILE = Path(__file__).resolve().parent / 'data' / 'market_holidays.json'
FETCH_TIMEOUT = 15


class HolidayListError(Exception):
    """The list could not be read or is not in the expected shape."""


@dataclass
class Summary:
    years: list[int]
    created: list[date] = field(default_factory=list)
    updated: list[date] = field(default_factory=list)
    unchanged: list[date] = field(default_factory=list)
    removed: list[date] = field(default_factory=list)
    skipped_weekend_or_fixed: list[date] = field(default_factory=list)
    skipped_unconfirmed: list[date] = field(default_factory=list)
    years_without_entries: list[int] = field(default_factory=list)


def default_years(today: date | None = None) -> list[int]:
    """This year and the next: the next year's list is published in December, so a run late in the year picks it up."""
    year = (today or timezone.localdate()).year
    return [year, year + 1]


def read_list(*, path: str | Path | None = None, url: str | None = None) -> dict:
    """The holiday list from a file, a URL, or (neither given) the one that ships with the app."""
    if url:
        import requests
        try:
            response = requests.get(url, timeout=FETCH_TIMEOUT, headers={'User-Agent': 'TrackMyRupee-HolidaySync/1.0'})
            response.raise_for_status()
            return _parse(response.text, url)
        except requests.RequestException as exc:
            raise HolidayListError(f'Could not fetch {url}: {exc}') from exc
    source = Path(path) if path else BUNDLED_FILE
    try:
        return _parse(source.read_text(encoding='utf-8'), str(source))
    except OSError as exc:
        raise HolidayListError(f'Could not read {source}: {exc}') from exc


def _parse(text: str, where: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise HolidayListError(f'{where} is not valid JSON: {exc}') from exc
    if not isinstance(data, dict) or not isinstance(data.get('years'), dict):
        raise HolidayListError(f'{where} has no "years" object')
    return data


def entries_for(data: dict, years: list[int], *, include_unconfirmed: bool = False) -> tuple[list[dict], Summary]:
    """The entries of ``years`` to load, as [{'date', 'name'}], and a summary that records what was left out."""
    summary = Summary(years=list(years))
    entries: dict[date, str] = {}
    for year in years:
        rows = data['years'].get(str(year))
        if not rows:
            summary.years_without_entries.append(year)
            continue
        for row in rows:
            try:
                day = date.fromisoformat(str(row['date']))
            except (KeyError, ValueError) as exc:
                raise HolidayListError(f'An entry of {year} has no valid date: {row!r}') from exc
            if day.year != year:
                raise HolidayListError(f'{day} is listed under {year}')
            if row.get('confirmed') is False and not include_unconfirmed:
                summary.skipped_unconfirmed.append(day)
                continue
            if not nav_rules.is_business_day(day):       # a weekend or a fixed-date holiday: nav_rules already knows it
                summary.skipped_weekend_or_fixed.append(day)
                continue
            entries[day] = str(row.get('name') or '').strip()[:100]
    return [{'date': day, 'name': name} for day, name in sorted(entries.items())], summary


def apply(entries: list[dict], summary: Summary, *, prune: bool = False, dry_run: bool = False) -> Summary:
    """Load the entries into the MarketHoliday table (nothing is written with dry_run)."""
    from .models import MarketHoliday

    existing = {h.date: h for h in MarketHoliday.objects.filter(date__year__in=summary.years)}
    wanted = {e['date'] for e in entries}
    for entry in entries:
        current = existing.get(entry['date'])
        if current is None:
            summary.created.append(entry['date'])
            if not dry_run:
                MarketHoliday.objects.create(date=entry['date'], name=entry['name'])
        elif current.name != entry['name']:
            summary.updated.append(entry['date'])
            if not dry_run:
                MarketHoliday.objects.filter(pk=current.pk).update(name=entry['name'])
        else:
            summary.unchanged.append(entry['date'])
    if prune:
        # only for the years that have entries: a year with none in the list is left as it is, not wiped
        loaded_years = [y for y in summary.years if y not in summary.years_without_entries]
        stale = sorted(day for day, h in existing.items() if day not in wanted and day.year in loaded_years)
        summary.removed.extend(stale)
        if stale and not dry_run:
            MarketHoliday.objects.filter(date__in=stale).delete()
    return summary


def sync(years: list[int] | None = None, *, path=None, url=None, include_unconfirmed: bool = False,
         prune: bool = False, dry_run: bool = False) -> Summary:
    """Load the holidays of ``years`` (default: this year and the next) from a file, a page, or the list that ships."""
    years = years or default_years()
    data = read_list(path=path, url=url)
    entries, summary = entries_for(data, years, include_unconfirmed=include_unconfirmed)
    return apply(entries, summary, prune=prune, dry_run=dry_run)

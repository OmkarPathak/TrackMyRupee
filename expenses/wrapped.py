"""What the Year in Review ("Wrapped") says about a year, beyond the totals in utils.generate_year_in_review_data.

Everything here is worked out from the person's own records by fixed rules, so the same data always gives the
same story and every claim can be explained. The cards split in two:

  * the Spending story is built only from what was bought (no income, no net worth), so it is safe to share;
  * the Money story (savings rate, net worth) is income-based and is shared only when the person chooses.

`build_wrapped` is pure aggregation: one pass over the year's expenses in Python after a single query.
"""
from __future__ import annotations

import datetime
import statistics
from collections import Counter, defaultdict
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

ZERO = Decimal('0')

# A personality needs enough of a year behind it to mean something.
MIN_EXPENSES = 20
MIN_MONTHS = 3
FOOD_WORDS = ('food', 'dining', 'restaurant', 'cafe', 'coffee', 'swiggy', 'zomato', 'snack', 'eating')
DRINK_WORDS = ('coffee', 'cafe', 'café', 'chai', 'tea', 'starbucks')
# "small stuff" is a purchase under this much, in the person's own currency; a currency without a figure has no such card
SMALL_PURCHASE = {'₹': 200, '$': 5, '€': 5, '£': 5}
TRAVEL_WORDS = ('travel', 'trip', 'flight', 'hotel', 'vacation', 'holiday', 'cab', 'taxi')


def _period(year: int, today: datetime.date) -> tuple[datetime.date, datetime.date]:
    end = min(datetime.date(year, 12, 31), today) if year == today.year else datetime.date(year, 12, 31)
    return datetime.date(year, 1, 1), end


def _pct(part, whole) -> int:
    return int(round(float(part) / float(whole) * 100)) if whole else 0


def _contains(name: str, words) -> bool:
    name = (name or '').lower()
    return any(w in name for w in words)


def _longest_gap(days: set, start: datetime.date, end: datetime.date) -> tuple[int, datetime.date | None]:
    """The longest run of days in [start, end] with no entry: (length, first day of the run)."""
    best, best_start, run, run_start = 0, None, 0, None
    day = start
    while day <= end:
        if day in days:
            run, run_start = 0, None
        else:
            if run == 0:
                run_start = day
            run += 1
            if run > best:
                best, best_start = run, run_start
        day += datetime.timedelta(days=1)
    return best, best_start


def _longest_week_streak(days: set) -> int:
    """The most weeks in a row (Monday to Sunday) with at least one entry."""
    weeks = sorted({d.isocalendar()[:2] for d in days})
    if not weeks:
        return 0
    ordinals = sorted({datetime.date.fromisocalendar(y, w, 1).toordinal() // 7 for y, w in weeks})
    best = run = 1
    for a, b in zip(ordinals, ordinals[1:], strict=False):
        run = run + 1 if b == a + 1 else 1
        best = max(best, run)
    return best


def _personality(f: dict) -> dict:
    """A name and the one-line reason for it, from the first rule that fits. `f` holds the facts."""
    if f['expense_count'] < MIN_EXPENSES or f['months_with_spend'] < MIN_MONTHS:
        return {'key': 'getting_started', 'name': _('The Getting-Started Tracker'),
                'reason': _('Your year of tracking has just begun. The story gets richer with every entry.'),
                'traits': [_('Early days')]}
    rules = []
    if f['biggest_share'] >= 20:
        rules.append(('big_ticket', _('The Big-Ticket Buyer'),
                      _('One purchase made up %(pct)s%% of everything you spent.') % {'pct': f['biggest_share']},
                      [_('Planned splurges'), _('Few, large purchases')]))
    if f['weekend_share'] >= 45:
        rules.append(('weekend', _('The Weekend Splurger'),
                      _('%(pct)s%% of your spending happened on a Saturday or Sunday.') % {'pct': f['weekend_share']},
                      [_('Weekend-heavy'), _('Weekday-light')]))
    if f['food_share'] >= 25:
        rules.append(('foodie', _('The Foodie'),
                      _('Food and dining took %(pct)s%% of everything you spent.') % {'pct': f['food_share']},
                      [_('Good taste'), _('Eats out')]))
    if f['travel_share'] >= 15:
        rules.append(('explorer', _('The Explorer'),
                      _('Travel took %(pct)s%% of your spending, more than most things.') % {'pct': f['travel_share']},
                      [_('Always going somewhere')]))
    if f['no_spend_share'] >= 25:
        rules.append(('minimalist', _('The Minimalist'),
                      _('You spent nothing on %(pct)s%% of the days.') % {'pct': f['no_spend_share']},
                      [_('Intentional'), _('Quiet days')]))
    if f['per_day'] >= 3:
        rules.append(('everyday', _('The Everyday Spender'),
                      _('About %(n)s purchases a day: it is the small ones that add up.') % {'n': f['per_day_text']},
                      [_('Many small purchases'), _('Detail-minded')]))
    if f['steadiness'] is not None and f['steadiness'] <= 0.25:
        rules.append(('steady', _('The Steady Planner'),
                      _('Your monthly spending stayed within a narrow band all year.'),
                      [_('Consistent'), _('Predictable')]))
    if rules:
        key, name, reason, traits = rules[0]
        return {'key': key, 'name': name, 'reason': reason, 'traits': traits}
    return {'key': 'balanced', 'name': _('The Balanced Spender'),
            'reason': _('No single habit ran the year: your spending was spread evenly.'),
            'traits': [_('Well-rounded')]}


def build_wrapped(user, year: int, review: dict) -> dict:
    """The extra story for `year`. `review` is the dict from generate_year_in_review_data (needs has_data)."""
    from .models import Expense, Income

    out: dict = {'has_story': False}
    if not review.get('has_data'):
        return out

    today = timezone.localdate()
    start, end = _period(year, today)
    rows = list(Expense.objects.filter(user=user, date__gte=start, date__lte=end)
                .values_list('date', 'base_amount', 'description', 'category'))
    if not rows:
        return out
    total = sum((r[1] or ZERO for r in rows), ZERO)
    days_with_spend = {r[0] for r in rows}
    income_days = set(Income.objects.filter(user=user, date__gte=start, date__lte=end).values_list('date', flat=True))
    days_logged = days_with_spend | income_days
    span = (end - start).days + 1

    by_month: dict[int, Decimal] = defaultdict(lambda: ZERO)
    by_weekday_count: Counter = Counter()
    weekend_total = ZERO
    by_category: dict[str, Decimal] = defaultdict(lambda: ZERO)
    stops: Counter = Counter()
    stop_names: dict[str, str] = {}
    biggest = ZERO
    for day, amount, description, category in rows:
        amount = amount or ZERO
        by_month[day.month] += amount
        by_weekday_count[day.weekday()] += 1
        if day.weekday() >= 5:
            weekend_total += amount
        by_category[category or ''] += amount
        biggest = max(biggest, amount)
        key = (description or '').strip().lower() if isinstance(description, str) else ''
        if key:
            stops[key] += 1
            stop_names.setdefault(key, description.strip())

    # ---- the Spending story ----
    ranked = sorted(by_category.items(), key=lambda kv: -kv[1])
    top = [{'name': name or _('Uncategorised'), 'total': amount, 'pct': _pct(amount, total)}
           for name, amount in ranked[:3]]
    if top:
        top[0]['width'] = 100
        for item in top[1:]:
            item['width'] = max(6, int(round(float(item['total']) / float(top[0]['total']) * 100)))

    weekday_names = [_('Monday'), _('Tuesday'), _('Wednesday'), _('Thursday'), _('Friday'), _('Saturday'), _('Sunday')]
    busy_day, busy_count = by_weekday_count.most_common(1)[0]
    gap, gap_start = _longest_gap(days_with_spend, start, end)
    stop_key, stop_count = stops.most_common(1)[0] if stops else ('', 0)
    facts = {
        'busiest_weekday': {'name': weekday_names[busy_day], 'pct': _pct(busy_count, len(rows))},
        'no_spend_streak': ({'days': gap, 'start': gap_start, 'end': gap_start + datetime.timedelta(days=gap - 1)}
                            if gap >= 3 and gap_start else None),
        'favourite_stop': ({'name': stop_names[stop_key], 'count': stop_count,
                            'icon': '☕' if _contains(stop_names[stop_key], DRINK_WORDS) else '📍'} if stop_count >= 3 else None),
        'purchases': len(rows),
        'per_day': round(len(rows) / span, 1),
    }

    glow = []
    prev_rows = Expense.objects.filter(user=user, date__year=year - 1)
    if prev_rows.exists():
        previous: dict[str, Decimal] = defaultdict(lambda: ZERO)
        from .refunds import net_sum
        for name, amount in prev_rows.values_list('category').annotate(t=net_sum()):
            previous[name or ''] = amount or ZERO
        for name, amount in ranked[:8]:
            before = previous.get(name, ZERO)
            if before > 0:
                glow.append({'name': name or _('Uncategorised'),
                             'change': int(round((float(amount) - float(before)) / float(before) * 100))})
        glow = sorted((g for g in glow if g['change'] != 0), key=lambda g: -abs(g['change']))[:4]

    month_names = [_('January'), _('February'), _('March'), _('April'), _('May'), _('June'), _('July'),
                   _('August'), _('September'), _('October'), _('November'), _('December')]
    months = sorted(by_month.items(), key=lambda kv: kv[1])
    best_month = month_names[months[0][0] - 1] if len(months) >= 2 else None
    priciest_month = month_names[months[-1][0] - 1] if len(months) >= 2 else None

    milestones = {
        'days_logged': len(days_logged),
        'week_streak': _longest_week_streak(days_logged),
        'goals': review.get('goals_completed') or 0,
    }

    month_values = [float(v) for v in by_month.values()]
    steadiness = None
    if len(month_values) >= MIN_MONTHS and statistics.mean(month_values) > 0:
        steadiness = statistics.pstdev(month_values) / statistics.mean(month_values)
    facts_for_rules = {
        'expense_count': len(rows),
        'months_with_spend': len(by_month),
        'biggest_share': _pct(biggest, total),
        'weekend_share': _pct(weekend_total, total),
        'food_share': _pct(sum((a for n, a in by_category.items() if _contains(n, FOOD_WORDS)), ZERO), total),
        'travel_share': _pct(sum((a for n, a in by_category.items() if _contains(n, TRAVEL_WORDS)), ZERO), total),
        'no_spend_share': _pct(span - len(days_with_spend), span),
        'per_day': len(rows) / span,
        'per_day_text': f'{len(rows) / span:.1f}',
        'steadiness': steadiness,
    }

    out.update(_deeper_cards(user, year, start, end, rows, total, by_month, stops, stop_names, days_with_spend, span,
                             month_names, weekday_names))
    out.update({
        'has_story': True,
        'personality': _personality(facts_for_rules),
        'top': top,
        'facts': facts,
        'glow': glow,
        'best_month': best_month,
        'priciest_month': priciest_month,
        'milestones': milestones,
        'prev_year': year - 1,
    })

    # ---- the Money story (income based; shared only on request) ----
    money = {'savings_rate': review.get('savings_rate'), 'net_saved': review.get('net_saved'),
             'earned': review.get('total_earned'), 'invested': review.get('total_invested'),
             'has_income': bool(review.get('total_earned'))}
    rate = money['savings_rate']
    money['ring_pct'] = max(0, min(100, int(round(float(rate))))) if rate is not None else 0
    money['invested_pct'] = _pct(review.get('total_invested') or 0, review.get('total_earned') or 0)
    try:
        from .ledger_read_service import LedgerReadService
        before = LedgerReadService.get_net_worth(user, as_of=start - datetime.timedelta(days=1))
        now = LedgerReadService.get_net_worth(user, as_of=end)
        money['net_worth_change'] = now - before
        money['net_worth_pct'] = int(round(float(now - before) / abs(float(before)) * 100)) if before else None
    except Exception:    # a missing rate or valuation must not take the whole story down
        money['net_worth_change'] = None
        money['net_worth_pct'] = None
    out['money'] = money
    out['insights'] = _insight_lines(user, year, today)
    return out


def _insight_lines(user, year: int, today: datetime.date) -> list[dict]:
    """The "What we noticed" lines. They are worked out by running the rules, so they are kept for a while (a past
    year never changes) and a failure leaves the card out rather than breaking the page."""
    from django.core.cache import cache
    from django.utils import translation

    from .insights import composers

    key = f'wrapped_insights_{user.pk}_{year}_{translation.get_language()}'
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        lines = [{'title': i.title, 'message': i.message} for i in composers.year_lines(user, year)]
    except Exception:       # noqa: BLE001
        return []
    cache.set(key, lines, 6 * 3600 if year < today.year else 600)
    return lines


def _spending_by_day(rows) -> dict:
    by_day: dict[datetime.date, Decimal] = defaultdict(lambda: ZERO)
    for day, amount, _description, _category in rows:
        by_day[day] += amount or ZERO
    return by_day


def _deeper_cards(user, year, start, end, rows, total, by_month, stops, stop_names, days_with_spend, span,
                  month_names, weekday_names) -> dict:
    """The cards beyond the first few: month by month, the weekly shape, regulars, small stuff, and (income based)
    the months saved and the payday effect. Each is left out when there is too little behind it to say anything."""
    out: dict = {}
    by_day = _spending_by_day(rows)

    def short_month(m):
        return date_format(datetime.date(year, m, 1), 'M')

    # ---- month by month (percent only) ----
    if len(by_month) >= MIN_MONTHS:
        peak_month = max(by_month, key=lambda m: by_month[m])
        peak = by_month[peak_month]
        out['months'] = {
            'bars': [{'label': short_month(m), 'h': max(5, int(round(float(by_month[m]) / float(peak) * 100))) if by_month.get(m) else 0,
                      'peak': m == peak_month} for m in range(1, 13)],
            'peak_name': month_names[peak_month - 1], 'peak_pct': _pct(peak, total)}

    # ---- the shape of a week (percent only) ----
    if len(by_month) >= MIN_MONTHS and total > 0:
        count = Counter()
        day = start
        while day <= end:
            count[day.weekday()] += 1
            day += datetime.timedelta(days=1)
        per_day = {wd: float(sum((a for d, a in by_day.items() if d.weekday() == wd), ZERO)) / count[wd] for wd in count}
        average = float(total) / span
        top_wd = max(per_day, key=lambda w: per_day[w])
        ratio = per_day[top_wd] / average if average else 0
        if ratio >= 1.2:
            highest = per_day[top_wd] or 1
            out['week'] = {
                'bars': [{'label': date_format(datetime.date(2024, 1, 1 + wd), 'D'), 'h': max(5, int(round(per_day.get(wd, 0) / highest * 100))) if per_day.get(wd) else 0,
                          'peak': wd == top_wd} for wd in range(7)],
                'day': weekday_names[top_wd], 'ratio': f'{ratio:.1f}'}

    # ---- regulars: the places and things that keep coming back ----
    regulars = [(stop_names[k], n) for k, n in stops.most_common(5) if n >= 3]
    if len(regulars) >= 2:
        out['regulars'] = [{'name': name, 'count': n, 'width': max(8, int(round(n / regulars[0][1] * 100)))} for name, n in regulars]

    # ---- small stuff adds up ----
    symbol = getattr(getattr(user, 'profile', None), 'currency', '') or '₹'
    limit = SMALL_PURCHASE.get(symbol)
    if limit and len(rows) >= MIN_EXPENSES:
        small = [(a or ZERO) for _d, a, _x, _c in rows if 0 < (a or ZERO) < limit]
        if len(small) >= 5 and total > 0:
            out['small'] = {'limit': f'{symbol}{limit}', 'count': len(small), 'count_pct': _pct(len(small), len(rows)),
                            'spend_pct': _pct(sum(small, ZERO), total)}

    # ---- day by day: one small square per day, down the card (for the person only: it is not shared as an image) ----
    out['days'] = _day_strip(year, start, end, by_day, month_names) if len(by_month) >= MIN_MONTHS else None

    # ---- the big moments: capital events, kept out of everything above ----
    out['moments'] = _big_moments(user, start, end, month_names)

    # ---- the income based pair: months saved, and what happens after payday ----
    from .analytics.facts import load_income_rows
    incomes = load_income_rows(user, start, end)
    income_by_month: dict[int, Decimal] = defaultdict(lambda: ZERO)
    biggest_by_month: dict[int, tuple] = {}
    for row in incomes:
        income_by_month[row.date.month] += row.amount
        if row.date.month not in biggest_by_month or row.amount > biggest_by_month[row.date.month][1]:
            biggest_by_month[row.date.month] = (row.date, row.amount)
    months_with_income = [m for m in income_by_month if income_by_month[m] > 0]
    if len(months_with_income) >= MIN_MONTHS:
        dots, run, best_run, best, best_rate = [], 0, 0, None, None
        for m in range(1, 13):
            earned = income_by_month.get(m, ZERO)
            if earned <= 0:
                dots.append({'label': short_month(m), 'state': 'none'})
                run = 0
                continue
            kept = earned - by_month.get(m, ZERO)
            state = 'saved' if kept > 0 else 'over'
            dots.append({'label': short_month(m), 'state': state})
            run = run + 1 if state == 'saved' else 0
            best_run = max(best_run, run)
            rate = float(kept) / float(earned)
            if state == 'saved' and (best_rate is None or rate > best_rate):
                best, best_rate = m, rate
        saved_count = sum(1 for d in dots if d['state'] == 'saved')
        if saved_count:
            out['saved'] = {'dots': dots, 'saved': saved_count, 'of': len(months_with_income), 'run': best_run,
                            'best': month_names[best - 1] if best else '', 'best_pct': int(round((best_rate or 0) * 100))}
        window_days = set()
        for payday, _amount in biggest_by_month.values():
            for k in range(7):
                day = payday + datetime.timedelta(days=k)
                if day <= end:
                    window_days.add(day)
        after = sum((by_day.get(d, ZERO) for d in window_days), ZERO)
        if total > 0 and window_days:
            out['payday'] = {'share': _pct(after, total), 'days_pct': _pct(len(window_days), span)}
    return out


def _day_strip(year, start, end, by_day, month_names) -> dict | None:
    """The year as rows of seven days (Monday first), for the tall "Day by day" strip."""
    from .analytics.heatmap import _levels, longest_quiet_run
    from .utils import translate_digits

    amounts = {d: a for d, a in by_day.items() if a > 0}
    if not amounts:
        return None
    levels = _levels(list(amounts.values()))
    jan1, dec31 = datetime.date(year, 1, 1), datetime.date(year, 12, 31)
    rows, monday = [], jan1 - datetime.timedelta(days=jan1.weekday())
    while monday <= dec31:
        cells, month = [], ''
        for k in range(7):
            day = monday + datetime.timedelta(days=k)
            if day < jan1 or day > dec31:
                cells.append({'kind': 'pad'})
            elif day > end:
                cells.append({'kind': 'future'})
            else:
                amount = amounts.get(day)
                tip = f"{translate_digits(date_format(day, 'D j M'))}"
                cells.append({'kind': 'day', 'l': levels.get(amount, 0) if amount else 0, 'tip': tip, 'amount': amount or ZERO})
            if day.day == 1 and jan1 <= day <= dec31:
                month = date_format(day, 'M')
        rows.append({'cells': cells, 'month': month})
        monday += datetime.timedelta(days=7)
    quiet, quiet_start = longest_quiet_run(set(amounts), start, end)
    priciest = max(amounts.items(), key=lambda kv: kv[1])[0]
    return {'rows': rows,
            'weekdays': [date_format(datetime.date(2024, 1, 1 + k), 'D')[:1] for k in range(7)],
            'days_with': len(amounts), 'days_total': (end - start).days + 1,
            'quiet': quiet if quiet >= 3 else 0,
            'quiet_from': date_format(quiet_start, 'j M') if quiet >= 3 and quiet_start else '',
            'priciest': date_format(priciest, 'j M')}


def _big_moments(user, start, end, month_names) -> dict | None:
    """The year's capital events (a down payment, a big medical bill, a gift): up to four biggest, kept out of the
    monthly figures. A gift received brings money in, so it is shown with a plus and left out of the total."""
    from .models import CapitalEvent

    labels = {value: str(label) for value, label in CapitalEvent.SUBTYPE_CHOICES}
    year_events = CapitalEvent.objects.filter(user=user, is_deleted=False, date__range=(start, end))
    shown = list(year_events.order_by('-base_amount')[:4])
    if not shown:
        return None
    spent = year_events.exclude(subtype='gift_received')
    biggest = next((e.pk for e in shown if e.subtype != 'gift_received'), None)
    return {
        'items': [{'month': month_names[e.date.month - 1], 'type': labels.get(e.subtype, e.subtype), 'amount': e.base_amount,
                   'received': e.subtype == 'gift_received', 'biggest': e.pk == biggest} for e in shown],
        'count': year_events.count(), 'spent_count': spent.count(),
        'total': spent.aggregate(t=Sum('base_amount'))['t'] or ZERO,
    }

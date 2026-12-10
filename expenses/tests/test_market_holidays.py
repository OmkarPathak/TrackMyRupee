"""Loading the movable market holidays: the years follow the day it runs, the list that ships with the app is sound,
loading is repeatable and careful, and the command and its cron endpoint do what they say."""
import json
import tempfile
from datetime import date
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.core.management import CommandError, call_command
from django.http import JsonResponse
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from expenses import market_holidays, nav_rules
from expenses.models import MarketHoliday


def listing(**years):
    """A list in the file's shape: listing(y2027=[...]) -> {'years': {'2027': [...]}}."""
    return {'years': {name[1:]: rows for name, rows in years.items()}}


HOLI, GOOD_FRIDAY = {'date': '2027-03-22', 'name': 'Holi'}, {'date': '2027-03-26', 'name': 'Good Friday'}


def write(data) -> str:
    handle = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8')
    json.dump(data, handle)
    handle.close()
    return handle.name


class YearsTests(SimpleTestCase):
    def test_this_year_and_the_next_by_default(self):
        self.assertEqual(market_holidays.default_years(date(2026, 11, 29)), [2026, 2027])

    def test_the_years_move_with_the_day_it_runs(self):
        self.assertEqual(market_holidays.default_years(date(2027, 1, 5)), [2027, 2028])
        self.assertEqual(market_holidays.default_years(date(2030, 12, 31)), [2030, 2031])

    def test_today_is_used_when_no_day_is_given(self):
        with patch('django.utils.timezone.localdate', return_value=date(2028, 6, 1)):
            self.assertEqual(market_holidays.default_years(), [2028, 2029])


class ShippedListTests(SimpleTestCase):
    """The list that ships with the app is loaded as it is, so it must be sound."""

    def setUp(self):
        self.data = json.loads(market_holidays.BUNDLED_FILE.read_text(encoding='utf-8'))

    def entries(self):
        for year, rows in self.data['years'].items():
            for row in rows:
                yield year, row

    def test_it_is_a_list_of_years(self):
        self.assertTrue(self.data['years'])
        self.assertTrue(all(year.isdigit() and len(year) == 4 for year in self.data['years']))

    def test_every_entry_has_a_date_in_its_year_and_a_name(self):
        for year, row in self.entries():
            day = date.fromisoformat(row['date'])
            self.assertEqual(str(day.year), year, row)
            self.assertTrue(row['name'].strip(), row)

    def test_no_date_is_listed_twice(self):
        days = [row['date'] for _, row in self.entries()]
        self.assertEqual(len(days), len(set(days)))

    def test_every_entry_is_a_weekday_that_is_not_a_fixed_holiday(self):
        """Weekends and the fixed-date holidays are already known to nav_rules, so listing one would be noise."""
        for _, row in self.entries():
            self.assertTrue(nav_rules.is_business_day(date.fromisoformat(row['date'])), row)

    def test_the_confirmed_flag_is_only_ever_false_when_present(self):
        for _, row in self.entries():
            if 'confirmed' in row:
                self.assertIs(row['confirmed'], False, row)       # a confirmed entry just has no flag

    def test_it_loads_without_an_error(self):
        entries, summary = market_holidays.entries_for(self.data, [int(y) for y in self.data['years']])
        self.assertTrue(entries)


class EntriesTests(SimpleTestCase):
    def test_unconfirmed_entries_are_left_out_unless_asked_for(self):
        data = listing(y2027=[HOLI, {**GOOD_FRIDAY, 'confirmed': False}])
        entries, summary = market_holidays.entries_for(data, [2027])
        self.assertEqual([e['date'] for e in entries], [date(2027, 3, 22)])
        self.assertEqual(summary.skipped_unconfirmed, [date(2027, 3, 26)])
        entries, _ = market_holidays.entries_for(data, [2027], include_unconfirmed=True)
        self.assertEqual(len(entries), 2)

    def test_a_weekend_or_fixed_date_holiday_is_left_out(self):
        data = listing(y2027=[HOLI, {'date': '2027-03-27', 'name': 'a Saturday'}, {'date': '2027-01-26', 'name': 'Republic Day'}])
        entries, summary = market_holidays.entries_for(data, [2027])
        self.assertEqual([e['date'] for e in entries], [date(2027, 3, 22)])
        self.assertEqual(summary.skipped_weekend_or_fixed, [date(2027, 3, 27), date(2027, 1, 26)])

    def test_only_the_asked_for_years_are_taken_and_a_missing_year_is_reported(self):
        data = listing(y2026=[{'date': '2026-03-03', 'name': 'Holi'}], y2027=[HOLI])
        entries, summary = market_holidays.entries_for(data, [2027, 2028])
        self.assertEqual([e['date'] for e in entries], [date(2027, 3, 22)])
        self.assertEqual(summary.years_without_entries, [2028])

    def test_entries_come_back_in_date_order_with_trimmed_names(self):
        data = listing(y2027=[GOOD_FRIDAY, {**HOLI, 'name': '  Holi  '}])
        entries, _ = market_holidays.entries_for(data, [2027])
        self.assertEqual([(e['date'], e['name']) for e in entries], [(date(2027, 3, 22), 'Holi'), (date(2027, 3, 26), 'Good Friday')])

    def test_a_date_under_the_wrong_year_is_refused(self):
        with self.assertRaises(market_holidays.HolidayListError):
            market_holidays.entries_for(listing(y2027=[{'date': '2026-03-03', 'name': 'Holi'}]), [2027])

    def test_a_bad_date_is_refused(self):
        for row in ({'date': 'soon', 'name': 'x'}, {'name': 'no date'}):
            with self.assertRaises(market_holidays.HolidayListError):
                market_holidays.entries_for(listing(y2027=[row]), [2027])


class ReadListTests(SimpleTestCase):
    def test_a_file_is_read(self):
        data = market_holidays.read_list(path=write(listing(y2027=[HOLI])))
        self.assertEqual(data['years']['2027'][0]['name'], 'Holi')

    def test_the_shipped_list_is_read_when_nothing_is_given(self):
        self.assertIn('2026', market_holidays.read_list()['years'])

    def test_a_missing_file_is_an_error(self):
        with self.assertRaises(market_holidays.HolidayListError):
            market_holidays.read_list(path='/nonexistent/holidays.json')

    def test_a_file_that_is_not_json_is_an_error(self):
        path = Path(tempfile.mkstemp(suffix='.json')[1])
        path.write_text('<html>', encoding='utf-8')
        with self.assertRaises(market_holidays.HolidayListError):
            market_holidays.read_list(path=path)

    def test_a_file_without_years_is_an_error(self):
        with self.assertRaises(market_holidays.HolidayListError):
            market_holidays.read_list(path=write({'holidays': []}))

    def test_a_page_is_fetched(self):
        response = MagicMock(text=json.dumps(listing(y2027=[HOLI])))
        with patch('requests.get', return_value=response) as get:
            data = market_holidays.read_list(url='https://example.com/h.json')
        self.assertEqual(data['years']['2027'][0]['name'], 'Holi')
        self.assertEqual(get.call_args.args[0], 'https://example.com/h.json')
        self.assertEqual(get.call_args.kwargs['timeout'], market_holidays.FETCH_TIMEOUT)

    def test_a_page_that_cannot_be_fetched_is_an_error(self):
        import requests
        with patch('requests.get', side_effect=requests.ConnectionError('down')):
            with self.assertRaises(market_holidays.HolidayListError):
                market_holidays.read_list(url='https://example.com/h.json')


class SyncTests(TestCase):
    def sync(self, data, **kwargs):
        return market_holidays.sync([2027], path=write(data), **kwargs)

    def test_the_holidays_are_added(self):
        summary = self.sync(listing(y2027=[HOLI, GOOD_FRIDAY]))
        self.assertEqual(len(summary.created), 2)
        self.assertEqual(list(MarketHoliday.objects.values_list('date', 'name')),
                         [(date(2027, 3, 22), 'Holi'), (date(2027, 3, 26), 'Good Friday')])

    def test_running_it_again_changes_nothing(self):
        data = listing(y2027=[HOLI, GOOD_FRIDAY])
        self.sync(data)
        summary = self.sync(data)
        self.assertEqual((len(summary.created), len(summary.updated), len(summary.unchanged)), (0, 0, 2))
        self.assertEqual(MarketHoliday.objects.count(), 2)

    def test_a_changed_name_is_updated_not_duplicated(self):
        self.sync(listing(y2027=[HOLI]))
        summary = self.sync(listing(y2027=[{**HOLI, 'name': 'Holi (Dhulivandan)'}]))
        self.assertEqual(summary.updated, [date(2027, 3, 22)])
        self.assertEqual(MarketHoliday.objects.get().name, 'Holi (Dhulivandan)')

    def test_a_date_added_by_hand_stays_without_prune(self):
        MarketHoliday.objects.create(date=date(2027, 4, 5), name='By hand')
        self.sync(listing(y2027=[HOLI]))
        self.assertTrue(MarketHoliday.objects.filter(date=date(2027, 4, 5)).exists())

    def test_prune_removes_dates_of_the_loaded_years_that_are_no_longer_listed(self):
        MarketHoliday.objects.create(date=date(2027, 4, 5), name='Cancelled')
        summary = self.sync(listing(y2027=[HOLI]), prune=True)
        self.assertEqual(summary.removed, [date(2027, 4, 5)])
        self.assertEqual(list(MarketHoliday.objects.values_list('date', flat=True)), [date(2027, 3, 22)])

    def test_prune_leaves_other_years_and_years_with_no_list_alone(self):
        MarketHoliday.objects.create(date=date(2026, 3, 3), name='Last year')
        MarketHoliday.objects.create(date=date(2028, 3, 10), name='Next year, not listed yet')
        market_holidays.sync([2027, 2028], path=write(listing(y2027=[HOLI])), prune=True)
        self.assertTrue(MarketHoliday.objects.filter(date=date(2026, 3, 3)).exists())
        self.assertTrue(MarketHoliday.objects.filter(date=date(2028, 3, 10)).exists())

    def test_a_dry_run_writes_nothing_but_reports_everything(self):
        MarketHoliday.objects.create(date=date(2027, 4, 5), name='Cancelled')
        summary = self.sync(listing(y2027=[HOLI]), prune=True, dry_run=True)
        self.assertEqual((summary.created, summary.removed), ([date(2027, 3, 22)], [date(2027, 4, 5)]))
        self.assertEqual(list(MarketHoliday.objects.values_list('date', flat=True)), [date(2027, 4, 5)])

    def test_what_is_loaded_is_what_the_nav_rules_read(self):
        self.sync(listing(y2027=[HOLI]))
        self.assertEqual(nav_rules.load_holidays(date(2027, 3, 1), date(2027, 3, 31)), frozenset({date(2027, 3, 22)}))

    def test_a_year_with_nothing_in_the_list_is_reported_and_loads_nothing(self):
        summary = market_holidays.sync([2031], path=write(listing(y2027=[HOLI])))
        self.assertEqual(summary.years_without_entries, [2031])
        self.assertEqual(MarketHoliday.objects.count(), 0)

    def test_the_default_years_are_the_current_and_the_next(self):
        data = listing(y2027=[HOLI], y2028=[{'date': '2028-03-10', 'name': 'Holi'}], y2029=[{'date': '2029-03-01', 'name': 'Holi'}])
        with patch('django.utils.timezone.localdate', return_value=date(2027, 12, 20)):
            market_holidays.sync(path=write(data))
        self.assertEqual(list(MarketHoliday.objects.values_list('date', flat=True)), [date(2027, 3, 22), date(2028, 3, 10)])


class CommandTests(TestCase):
    def run_command(self, *args, **kwargs):
        out = StringIO()
        call_command('sync_market_holidays', *args, stdout=out, **kwargs)
        return out.getvalue()

    def test_it_loads_the_list_that_ships_with_the_app(self):
        text = self.run_command(years=[2026])
        self.assertIn('Market holidays for 2026', text)
        self.assertTrue(MarketHoliday.objects.filter(date=date(2026, 3, 3)).exists())        # Holi

    def test_unconfirmed_entries_of_the_shipped_list_are_not_loaded_and_are_named(self):
        text = self.run_command(years=[2026])
        self.assertFalse(MarketHoliday.objects.filter(date=date(2026, 5, 28)).exists())
        self.assertIn('unconfirmed', text)
        self.assertIn('2026-05-28', text)

    def test_include_unconfirmed_loads_them(self):
        self.run_command(years=[2026], include_unconfirmed=True)
        self.assertTrue(MarketHoliday.objects.filter(date=date(2026, 5, 28)).exists())

    def test_a_dry_run_says_what_it_would_do_and_does_nothing(self):
        text = self.run_command(years=[2026], dry_run=True)
        self.assertIn('Would add: 2026-03-03', text)
        self.assertEqual(MarketHoliday.objects.count(), 0)

    def test_the_second_run_reports_what_is_already_in_place(self):
        self.run_command(years=[2026])
        self.assertIn('added 0', self.run_command(years=[2026]))

    def test_a_year_with_no_entries_is_called_out(self):
        self.assertIn('No entries for 2031', self.run_command(years=[2031]))

    def test_a_file_can_be_given(self):
        self.run_command(path=write(listing(y2027=[HOLI])), years=[2027])
        self.assertEqual(list(MarketHoliday.objects.values_list('date', flat=True)), [date(2027, 3, 22)])

    def test_a_bad_file_is_a_command_error_so_a_cron_job_fails_loudly(self):
        with self.assertRaises(CommandError):
            self.run_command(path='/nonexistent.json')

    def test_file_and_url_together_are_refused(self):
        with self.assertRaises(CommandError):
            self.run_command(path=write(listing()), url='https://example.com/h.json')

    @override_settings(MARKET_HOLIDAYS_URL='https://example.com/configured.json')
    def test_the_configured_url_is_used_when_none_is_given(self):
        response = MagicMock(text=json.dumps(listing(y2027=[HOLI])))
        with patch('requests.get', return_value=response) as get:
            self.run_command(years=[2027])
        self.assertEqual(get.call_args.args[0], 'https://example.com/configured.json')
        self.assertTrue(MarketHoliday.objects.filter(date=date(2027, 3, 22)).exists())

    @override_settings(MARKET_HOLIDAYS_URL='https://example.com/configured.json')
    def test_a_file_wins_over_the_configured_url(self):
        with patch('requests.get') as get:
            self.run_command(path=write(listing(y2027=[HOLI])), years=[2027])
        get.assert_not_called()

    def test_prune_through_the_command(self):
        MarketHoliday.objects.create(date=date(2027, 4, 5), name='Cancelled')
        self.run_command(path=write(listing(y2027=[HOLI])), years=[2027], prune=True)
        self.assertFalse(MarketHoliday.objects.filter(date=date(2027, 4, 5)).exists())


@override_settings(CRON_SECRET='cron-secret')
class CronEndpointTests(TestCase):
    url = None

    def setUp(self):
        self.url = reverse('cron-sync-market-holidays')

    def call(self, method='post', secret='cron-secret', query=''):
        headers = {'HTTP_X_CRON_SECRET': secret} if secret is not None else {}
        return getattr(self.client, method)(self.url + query, **headers)

    def test_it_needs_the_secret(self):
        for secret in (None, 'wrong'):
            self.assertEqual(self.call(secret=secret).status_code, 403)

    def test_it_starts_the_command_for_the_default_years(self):
        with patch('expenses.views.notifications._dispatch_cron_command') as dispatch:
            dispatch.return_value = JsonResponse({'success': True})
            self.assertEqual(self.call().status_code, 200)
        self.assertEqual(dispatch.call_args.args[0], 'sync_market_holidays')
        self.assertEqual(dispatch.call_args.kwargs, {'lock_timeout': 300, 'prune': False, 'include_unconfirmed': False})

    def test_years_and_flags_are_passed_on(self):
        with patch('expenses.views.notifications._dispatch_cron_command') as dispatch:
            dispatch.return_value = JsonResponse({'success': True})
            self.call(method='get', query='?year=2027&year=2028&prune=1&include_unconfirmed=true')
        self.assertEqual(dispatch.call_args.kwargs, {'lock_timeout': 300, 'prune': True, 'include_unconfirmed': True, 'years': [2027, 2028]})

    def test_a_year_that_is_not_a_number_is_refused(self):
        self.assertEqual(self.call(query='?year=next').status_code, 400)

    def test_other_methods_are_refused(self):
        self.assertEqual(self.call(method='delete').status_code, 405)

    def test_a_second_trigger_while_it_runs_is_skipped(self):
        from django.core.cache import cache
        cache.add('cron_lock_sync_market_holidays', 1, timeout=60)
        self.addCleanup(cache.delete, 'cron_lock_sync_market_holidays')
        self.assertEqual(self.call().status_code, 409)

"""The Dashboard (Simple) tab of the Profile settings: what it posts becomes a checked layout, the page reflects each choice, and the tab is
there only for someone on the Simple dashboard."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.http import QueryDict
from django.urls import reverse
from django.utils import timezone

from expenses import dashboard_simple, simple_layout
from expenses.models import Account, SavingsGoal, Transfer, UserProfile
from expenses.simple_layout import describe, describe_hero, from_form, resolve, to_saved
from expenses.tests.test_simple_dashboard import Base, today

STANDARD = ['stats', 'insight', 'coming_up', 'recent', 'net_worth', 'available_cash', 'goals', 'cards', 'shortcuts']


def post(*pairs):
    q = QueryDict(mutable=True)
    for key, value in pairs:
        q.appendlist(key, value)
    return q


def sent(*pairs):
    """The same, as the test client wants it: a repeated key keeps all its values."""
    return dict(post(*pairs).lists())


def everything_on(order=STANDARD, **more):
    pairs = [('order', i) for i in order] + [(f'on__{i}', 'on') for i in order]
    pairs += [(k, v) for k, v in more.items()]
    return pairs


class FromFormTests(Base):
    def test_the_order_and_the_switches(self):
        raw = from_form(post(('order', 'goals'), ('order', 'recent'), ('on__recent', 'on')))
        self.assertEqual([(b['id'], b['on']) for b in raw['blocks']], [('goals', False), ('recent', True)])

    def test_unknown_and_repeated_cards_are_dropped(self):
        raw = from_form(post(('order', 'ghost'), ('order', 'goals'), ('order', 'goals')))
        self.assertEqual([b['id'] for b in raw['blocks']], ['goals'])

    def test_a_choice_arrives_as_text_and_becomes_the_value(self):
        raw = from_form(post(('order', 'coming_up'), ('opt__coming_up__days', '14'), ('opt__coming_up__limit', '99'),
                             ('opt__coming_up__sort', 'amount')))
        opts = raw['blocks'][0]['opts']
        self.assertEqual((opts['days'], opts['sort']), (14, 'amount'))
        self.assertNotIn('limit', opts)               # 99 is not one of the choices: the default applies when it is read

    def test_a_switch_that_was_not_sent_is_off(self):
        raw = from_form(post(('order', 'recent'), ('opt__recent__limit', '6')))
        self.assertIs(raw['blocks'][0]['opts']['transfers'], False)
        raw = from_form(post(('order', 'recent'), ('opt__recent__transfers', 'on')))
        self.assertIs(raw['blocks'][0]['opts']['transfers'], True)

    def test_the_figures_keep_the_order_they_were_sent_in(self):
        raw = from_form(post(('order', 'stats'), ('opt__stats__tiles', 'saved'), ('opt__stats__tiles', 'income')))
        self.assertEqual(raw['blocks'][0]['opts']['tiles'], ['saved', 'income'])

    def test_the_parts_of_the_top_card_and_hide_empty(self):
        raw = from_form(post(('hero__bar', 'on'), ('hide_empty', 'on')))
        self.assertEqual(raw['hero'], {'bar': True, 'pace': False, 'chip': False, 'link': False})
        self.assertTrue(raw['hide_empty'])
        self.assertFalse(from_form(post())['hide_empty'])


class SavedFormTests(Base):
    def test_what_is_stored_is_complete_and_round_trips(self):
        raw = from_form(post(('order', 'goals'), ('on__goals', 'on'), ('opt__goals__limit', '5'), ('hide_empty', 'on')))
        saved = to_saved(raw)
        self.assertEqual([b['id'] for b in saved['blocks']], ['goals'] + [i for i in STANDARD if i != 'goals'])
        self.assertEqual(resolve(saved), resolve(raw))
        self.assertEqual(to_saved(saved), saved)

    def test_nothing_chosen_in_a_list_keeps_the_default_figures(self):
        saved = to_saved(from_form(post(('order', 'stats'), ('on__stats', 'on'))))
        self.assertEqual(saved['blocks'][0]['opts']['tiles'], ['income', 'spent', 'saved'])


class DescribeTests(Base):
    def test_every_card_is_described_in_the_persons_order_with_its_options(self):
        layout = resolve({'blocks': [{'id': 'goals'}, {'id': 'recent', 'on': False}]})
        cards = describe(layout)
        self.assertEqual([c['id'] for c in cards][:2], ['goals', 'recent'])
        self.assertEqual([c['on'] for c in cards][:2], [True, False])
        self.assertEqual({c['id'] for c in cards}, set(STANDARD))

    def test_a_choice_marks_the_one_that_is_set(self):
        layout = resolve({'blocks': [{'id': 'coming_up', 'opts': {'days': 30}}]})
        days = next(f for f in describe(layout)[0]['fields'] if f['key'] == 'opt__coming_up__days')
        self.assertEqual([(c['value'], c['selected']) for c in days['choices']], [(7, False), (14, False), (30, True)])

    def test_a_list_shows_the_chosen_first_in_order_then_the_rest(self):
        layout = resolve({'blocks': [{'id': 'stats', 'opts': {'tiles': ['saved', 'income']}}]})
        tiles = describe(layout)[0]['fields'][0]
        self.assertEqual([(i['value'], i['on']) for i in tiles['items']], [('saved', True), ('income', True), ('spent', False)])

    def test_the_top_card_has_its_four_parts(self):
        self.assertEqual([f['key'] for f in describe_hero(resolve({}))], ['hero__bar', 'hero__pace', 'hero__chip', 'hero__link'])

    def test_the_cards_with_no_options_have_no_fields(self):
        by_id = {c['id']: c for c in describe(resolve({}))}
        self.assertEqual(by_id['insight']['fields'], [])


class SaveViewTests(Base):
    url = reverse('simple-layout')

    def saved(self):
        return UserProfile.objects.get(user=self.user).simple_layout

    def test_saving_stores_the_layout_and_returns_to_the_tab(self):
        response = self.client.post(self.url, sent(*everything_on(['goals', 'recent', 'coming_up', 'net_worth', 'stats', 'available_cash', 'cards', 'insight', 'shortcuts'])))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('profile-settings') + '#home')
        self.assertEqual([b['id'] for b in self.saved()['blocks']][:3], ['goals', 'recent', 'coming_up'])

    def test_the_dashboard_then_follows_what_was_saved(self):
        self.client.post(self.url, sent(('order', 'goals'), ('on__goals', 'on'), ('order', 'recent')))
        html = self.page().content.decode()
        self.assertIn('id="simple-goals"', html)
        self.assertNotIn('id="simple-recent"', html)

    def test_back_to_the_standard_layout_clears_it(self):
        UserProfile.objects.filter(user=self.user).update(simple_layout={'blocks': [{'id': 'goals', 'on': False}]})
        self.client.post(self.url, sent(('reset', '1'), ('order', 'recent')))
        self.assertEqual(self.saved(), {})

    def test_a_get_is_refused_and_a_signed_out_visitor_is_sent_to_sign_in(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post(self.url, sent()).status_code, 302)
        self.assertEqual(self.saved(), {})

    def test_the_shared_demo_account_cannot_change_it(self):
        demo = User.objects.create_user('demo', 'demo@example.com', 'pw')
        UserProfile.objects.filter(user=demo).update(dashboard_view='SIMPLE', consent_granted=True, has_seen_tutorial=True)
        self.client.force_login(User.objects.get(pk=demo.pk))
        self.client.post(self.url, sent(('order', 'goals')))
        self.assertEqual(UserProfile.objects.get(user=demo).simple_layout, {})

    def test_someone_elses_layout_is_not_touched(self):
        other = User.objects.create_user('other3', 'o3@example.com', 'pw')
        self.client.post(self.url, sent(('order', 'goals')))
        self.assertEqual(UserProfile.objects.get(user=other).simple_layout, {})


class TabTests(Base):
    def profile_page(self):
        return self.client.get(reverse('profile-settings')).content.decode()

    def test_someone_on_simple_has_the_home_page_tab_with_every_control(self):
        html = self.profile_page()
        for needle in ('id="set-tab-home"', 'id="set-pane-home"', f'action="{reverse("simple-layout")}"', 'name="hide_empty"',
                       'name="hero__bar"', 'name="opt__coming_up__days"', 'name="opt__stats__tiles"', 'name="on__goals"',
                       'name="reset" value="1"', 'data-hp-grip', 'data-hp-toggle'):
            self.assertIn(needle, html, needle)
        self.assertEqual(html.count('name="order"'), 9)
        self.assertNotIn('data-hp-move', html)           # no arrow buttons: cards are dragged

    def test_someone_on_detailed_has_no_such_tab(self):
        UserProfile.objects.filter(user=self.user).update(dashboard_view='DETAILED')
        html = self.profile_page()
        self.assertNotIn('id="set-tab-home"', html)
        self.assertNotIn('id="set-pane-home"', html)

    def test_the_tab_shows_what_is_saved(self):
        UserProfile.objects.filter(user=self.user).update(simple_layout={
            'blocks': [{'id': 'goals', 'on': False}, {'id': 'coming_up', 'opts': {'days': 30}}], 'hide_empty': True})
        html = self.profile_page()
        self.assertLess(html.index('value="goals"'), html.index('value="coming_up"'))
        self.assertRegex(html, r'id="opt__coming_up__days__30" value="30" autocomplete="off" checked')
        self.assertNotRegex(html, r'name="on__goals"[^>]*checked')
        self.assertRegex(html, r'name="hide_empty" id="hp-hide-empty" checked')

    def test_the_dashboard_links_to_the_tab(self):
        self.assertIn(reverse('profile-settings') + '#home', self.page().content.decode())
        self.assertIn('id="simple-customise-link"', self.page().content.decode())

    def test_the_script_drags_cards_by_the_handle_and_opens_their_options(self):
        html = self.profile_page()
        for needle in ('pointerdown', 'pointermove', 'insertBefore', 'ArrowUp', 'data-hp-toggle', "location.hash === '#home'"):
            self.assertIn(needle, html, needle)


class EffectTests(Base):
    def lay(self, *entries, **extra):
        UserProfile.objects.filter(user=self.user).update(
            simple_layout=dict(blocks=[dict(id=e) if isinstance(e, str) else e for e in entries], **extra))

    def html(self):
        return self.page().content.decode()

    # the three figures
    def test_the_figures_follow_the_chosen_ones_and_their_order(self):
        self.lay(dict(id='stats', opts={'tiles': ['saved', 'income']}))
        html = self.html()
        block = html[html.index('class="sdx-stats"'):html.index('</div>', html.index('class="sdx-stats"'))]
        self.assertLess(block.index('>Saved<'), block.index('>Income<'))
        self.assertNotIn('>Spent<', block)
        self.assertIn('--sdx-tiles: 2', block)

    # the top card
    def test_each_part_of_the_top_card_can_be_hidden(self):
        self.budget(30000)
        self.spend(900)
        full = self.html()
        for marker in ('class="sdx-bar"', 'sdx-bar-pace', 'sdx-chip sdx-chip-', 'See the budget'):
            self.assertIn(marker, full, marker)
        for name, marker in (('bar', 'class="sdx-bar"'), ('pace', 'sdx-bar-pace'), ('chip', 'sdx-chip sdx-chip-'), ('link', 'See the budget')):
            self.lay(hero={name: False})
            self.assertNotIn(marker, self.html(), name)

    def test_hiding_the_bar_hides_its_pace_mark_too_and_keeps_the_figure(self):
        self.budget(30000)
        self.spend(900)
        self.lay(hero={'bar': False})
        html = self.html()
        self.assertNotIn('sdx-bar-pace', html)
        self.assertIn('Safe to spend today', html)

    # coming up
    def test_expected_income_can_be_left_out(self):
        self.schedule('Salary', 85000, 2, kind='INCOME')
        self.schedule('Rent', 25000, 3)
        today_ = today()
        up = dashboard_simple.coming_up(self.user, today_)
        self.assertEqual({i['description'] for i in up}, {'Salary', 'Rent'})
        self.assertEqual([i['description'] for i in dashboard_simple.coming_up(self.user, today_, income=False)], ['Rent'])

    def test_biggest_first(self):
        self.schedule('Small', 500, 1)
        self.schedule('Big', 50000, 5)
        self.assertEqual([i['description'] for i in dashboard_simple.coming_up(self.user, today())], ['Small', 'Big'])
        self.assertEqual([i['description'] for i in dashboard_simple.coming_up(self.user, today(), sort='amount')], ['Big', 'Small'])

    def test_a_longer_look_ahead_finds_later_entries(self):
        self.schedule('Insurance', 12000, 20)
        self.assertEqual(dashboard_simple.coming_up(self.user, today()), [])
        self.assertEqual(len(dashboard_simple.coming_up(self.user, today(), days=30)), 1)

    def test_nothing_scheduled_in_the_chosen_days_means_no_card(self):
        self.assertNotIn('id="simple-coming-up"', self.html())
        self.lay(dict(id='coming_up', opts={'days': 14}))
        self.assertNotIn('id="simple-coming-up"', self.html())
        self.schedule('Insurance', 12000, 10)
        self.assertIn('id="simple-coming-up"', self.html())      # inside 14 days, so the card appears

    # recent
    def test_transfers_can_be_left_out_of_recent(self):
        other = Account.objects.create(user=self.user, name='Wallet', account_type='SAVINGS_ACCOUNT', balance=D('0'), currency='₹')
        self.bank.balance = D('5000'); self.bank.save()
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=other, amount=D('300'), date=today(), description='Top up wallet')
        self.spend(50, 'Tea')
        self.assertIn('Top up wallet', [r['description'] for r in dashboard_simple.recent_transactions(self.user)])
        self.assertNotIn('Top up wallet', [r['description'] for r in dashboard_simple.recent_transactions(self.user, transfers=False)])

    # goals
    def goal(self, name, current, **extra):
        return SavingsGoal.objects.create(user=self.user, name=name, current_amount=D(current), target_amount=D('1000'), currency='₹', **extra)

    def test_goals_by_progress_or_newest(self):
        self.goal('Old but close', 900)
        newer = self.goal('New and far', 10)
        SavingsGoal.objects.filter(pk=newer.pk).update(created_at=timezone.now() + timedelta(days=1))
        self.assertEqual([g.name for g in dashboard_simple.top_goals(self.user)], ['Old but close', 'New and far'])
        self.assertEqual([g.name for g in dashboard_simple.top_goals(self.user, order='created')], ['New and far', 'Old but close'])

    def test_how_many_goals(self):
        for i in range(5):
            self.goal(f'Goal {i}', 100 * i)
        self.assertEqual(len(dashboard_simple.top_goals(self.user, 5)), 5)
        self.assertEqual(len(dashboard_simple.top_goals(self.user, 1)), 1)

    # net worth
    def test_the_trend_line_can_be_hidden(self):
        from django.core.cache import cache

        from expenses.views.dashboard_networth import networth_cache_key
        card = {'net_worth': D('1000'), 'net_worth_moved': D('50'), 'net_worth_moved_percent': D('5'), 'currency_symbol': '₹',
                'net_worth_trend': [1.0, 2.0, 3.0, 9.0], 'forecast_index_start': 3, 'language': 'en'}
        cache.set(networth_cache_key(self.user.pk), card, 60)
        url = reverse('dashboard-simple-networth')
        self.assertIn('<polyline', self.client.get(url).content.decode())
        self.lay(dict(id='net_worth', opts={'trend': False}))
        self.assertNotIn('<polyline', self.client.get(url).content.decode())

"""The phone's bottom bar names each page under its icon, and the More sheet is three named groups that fit on one screen."""
import re

from django.urls import reverse

from expenses.tests.test_analytics_page import PageCase


class MobileNavBase(PageCase):
    def html(self, name='settings-home'):
        response = self.client.get(reverse(name))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    @staticmethod
    def bar(html):
        start = html.index('<nav class="mobile-bottom-nav')
        return html[start:html.index('</nav>', start)]

    @staticmethod
    def sheet(html):
        start = html.index('id="moreMenuSheet"')
        return html[start:html.index('data-more-step="legal"', start)]


class BottomBarLabelTests(MobileNavBase):
    def test_each_page_is_named_under_its_icon(self):
        bar = self.bar(self.html())
        labels = re.findall(r'<span class="mobile-nav-label">([^<]+)</span>', bar)
        self.assertEqual(labels, ['Home', 'Transactions', 'Accounts', 'More'])

    def test_the_visible_name_is_the_accessible_name(self):
        bar = self.bar(self.html())
        items = re.findall(r'<(?:a|button)[^>]*class="mobile-nav-item[^"]*"[^>]*aria-label="([^"]+)"[^>]*>(.*?)</(?:a|button)>', bar, re.S)
        self.assertEqual(len(items), 4)
        for aria, inner in items:
            self.assertIn(f'>{aria}</span>', inner, aria)

    def test_the_add_button_is_unchanged(self):
        bar = self.bar(self.html())
        fab = bar[bar.index('id="global-fab"'):]
        self.assertNotIn('mobile-nav-label', fab)
        self.assertIn('aria-label="Add"', fab)

    def test_the_label_follows_the_page_you_are_on(self):
        bar = self.bar(self.html('all-transactions'))
        item = re.search(r'<a href="%s" class="mobile-nav-item ([^"]*)"' % re.escape(reverse('all-transactions')), bar)
        self.assertIn('active', item.group(1))

    def test_the_stylesheet_styles_the_label_and_is_cache_busted(self):
        from django.contrib.staticfiles import finders
        css = open(finders.find('style.css'), encoding='utf-8').read()
        self.assertIn('.mobile-nav-label', css)
        self.assertRegex(open('templates/base.html', encoding='utf-8').read(), r"style\.css' %\}\?v=\d")   # bump the number when the stylesheet changes


class MoreSheetTests(MobileNavBase):
    def test_it_is_three_named_groups_and_each_place_says_what_it_is_for(self):
        sheet = self.sheet(self.html())
        self.assertEqual(re.findall(r'<h6 class="more-group">([^<]+)</h6>', sheet), ['Day to day', 'Plan', 'What you own and owe'])
        tiles = re.findall(r'<span class="more-name">([^<]+)</span><small>([^<]+)</small>', sheet)
        self.assertEqual(len(tiles), sheet.count('class="more-tile"'))
        self.assertIn(('Goals', 'What you save for'), tiles)

    def test_the_name_the_plan_and_the_whole_email_are_at_the_top_and_open_the_profile(self):
        self.user.__class__.objects.filter(pk=self.user.pk).update(email='a.rather.long.address@example.com')
        sheet = self.sheet(self.html())
        me = sheet[sheet.index(f'href="{reverse("profile-settings")}" class="more-me"'):sheet.index('more-group')]
        self.assertIn('<small>a.rather.long.address@example.com</small>', me)
        self.assertIn('tmr-tier', me)

    def test_theme_and_alerts_are_in_the_top_row_and_four_things_at_the_bottom(self):
        sheet = self.sheet(self.html())
        top, foot = sheet[:sheet.index('more-me')], sheet[sheet.index('class="more-foot"'):]
        self.assertIn('theme-toggle-btn', top)
        self.assertIn(reverse('notification-list'), top)
        self.assertEqual(re.findall(r'aria-hidden="true"></i>([A-Z][a-z]+)<', foot), ['Settings', 'Help', 'Legal', 'Logout'])

    def test_the_new_words_are_translated(self):
        for language in ('hi', 'mr'):
            self.user.profile.__class__.objects.filter(user=self.user).update(language=language)
            sheet = self.sheet(self.html())
            for text in ('What you save for', 'Day to day', 'What you own and owe', 'Step by step'):
                self.assertNotIn(f'>{text}<', sheet, language)

    def test_the_bar_pages_are_not_repeated_in_the_sheet(self):
        sheet = self.sheet(self.html())
        for name in ('account-list', 'all-transactions', 'home'):
            self.assertNotIn(f'href="{reverse(name)}"', sheet, name)

    def test_nothing_that_was_reachable_is_gone(self):
        sheet = self.sheet(self.html())
        for name in ('expense-list', 'income-list', 'budget', 'recurring-list', 'calendar', 'analytics',
                     'holding-list', 'loan-list', 'goal-list', 'capital-event-list', 'tmr-flows',
                     'notification-list', 'settings-home'):
            self.assertIn(f'href="{reverse(name)}"', sheet, name)
        self.assertIn('data-more-open="legal"', sheet)
        self.assertIn('theme-toggle-btn', sheet)
        self.assertIn(reverse('account_logout'), sheet)

    def test_legal_is_a_second_step_of_the_same_sheet(self):
        html = self.html()
        self.assertNotIn('supportLegalSheet', html)
        legal = html[html.index('data-more-step="legal"'):]
        for name in ('about', 'contact', 'privacy-policy', 'terms-of-service', 'refund-policy', 'security'):
            self.assertIn(f'href="{reverse(name)}" class="more-tile"', legal, name)

    def test_goals_is_offered_on_every_plan_as_it_is_on_the_web(self):
        for tier in ('FREE', 'PLUS', 'PRO'):
            self.user.profile.__class__.objects.filter(user=self.user).update(tier=tier)
            sheet = self.sheet(self.html())
            self.assertIn(f'href="{reverse("goal-list")}"', sheet, tier)

    def test_a_plan_without_loans_is_not_shown_a_locked_loans_tile(self):
        self.user.profile.__class__.objects.filter(user=self.user).update(tier='FREE')
        sheet = self.sheet(self.html())
        self.assertNotIn(f'href="{reverse("loan-list")}"', sheet)
        self.assertNotIn('Loans', sheet)

    def test_the_tour_calls_the_first_screen_what_the_bar_calls_it(self):
        from django.contrib.staticfiles import finders
        js = open(finders.find('js/tutorial.js'), encoding='utf-8').read()
        self.assertIn('Home is your summary', js)
        self.assertNotIn('Dashboard is your summary', js)

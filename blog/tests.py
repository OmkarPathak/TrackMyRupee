import json
import re

from django.template import Context, Template
from django.test import TestCase
from django.urls import reverse

from .models import BlogPost


def plain(value, limit=158):
    return Template('{% load blog_extras %}{{ v|plain_text:limit }}').render(Context({'v': value, 'limit': limit}))


class SearchSnippetTests(TestCase):
    def post(self, **kw):
        values = dict(title='A Title', summary='A short summary.', content='Body text.')
        values.update(kw)
        return BlogPost.objects.create(**values)

    def head(self, post):
        return self.client.get(reverse('blog_detail', args=[post.slug])).content.decode()

    def test_markdown_marks_do_not_reach_the_description(self):
        post = self.post(summary='The difference between *feeling* financially okay and **knowing** you are. See [this](http://x.y).')
        head = self.head(post)
        self.assertIn('content="The difference between feeling financially okay and knowing you are. See this."', head)
        self.assertNotIn('*feeling*', head)

    def test_a_long_description_is_cut_at_a_word(self):
        out = plain('word ' * 80)
        self.assertLessEqual(len(out), 158)
        self.assertTrue(out.endswith('…'))
        self.assertNotIn(' …', out)
        self.assertEqual(plain('short one'), 'short one')

    def test_the_search_title_and_description_win_over_the_post_title_and_summary(self):
        post = self.post(seo_title='Search Title', seo_description='Search description.')
        head = self.head(post)
        self.assertIn('<title>Search Title | TrackMyRupee</title>', head)
        self.assertIn('<meta name="description" content="Search description.">', head)
        self.assertIn('<h1', head)
        self.assertIn('A Title', head)                       # (the page itself keeps its own heading)

    def test_without_them_the_post_title_and_summary_are_used(self):
        head = self.head(self.post())
        self.assertIn('<title>A Title | TrackMyRupee</title>', head)
        self.assertIn('<meta name="description" content="A short summary.">', head)

    def test_the_structured_data_stays_valid_json_with_quotes_in_the_text(self):
        post = self.post(title='He said "hi"', summary='It\'s a "quoted" summary.')
        block = re.search(r'<script type="application/ld\+json">(.*?)</script>', self.head(post), re.S).group(1)
        data = json.loads(block)
        self.assertEqual(data['headline'], 'He said "hi"')
        self.assertEqual(data['description'], 'It\'s a "quoted" summary.')

    def test_the_snippet_migration_sets_the_two_ranking_posts_once(self):
        from importlib import import_module

        from django.apps import apps
        migration = import_module('blog.migrations.0005_seo_snippets')
        compare = self.post(title='Compare', slug='trackmyrupee-vs-walnut-axio-vs-money-manager-which-is-best')
        edited = self.post(title='Net', slug='how-to-track-your-net-worth-in-india-without-a-ca', seo_title='Mine')
        migration.add_snippets(apps, None)
        compare.refresh_from_db()
        edited.refresh_from_db()
        self.assertIn('Walnut (Axio)', compare.seo_title)
        self.assertEqual(edited.seo_title, 'Mine')           # (an edited snippet is left alone)


class SlugVariantTests(TestCase):
    def setUp(self):
        self.post = BlogPost.objects.create(title='T', slug='how-to-track-your-net-worth-in-india-without-a-ca', summary='s', content='c')
        BlogPost.objects.create(title='U', slug='how-to-track-your-spending-every-day-of-the-month', summary='s', content='c')

    def test_a_cut_off_address_goes_to_the_post_once_and_for_good(self):
        r = self.client.get('/blog/how-to-track-your-net-worth-in-india/')
        self.assertEqual(r.status_code, 301)
        self.assertEqual(r['Location'], reverse('blog_detail', args=[self.post.slug]))

    def test_an_address_that_fits_two_posts_or_none_is_not_guessed(self):
        self.assertEqual(self.client.get('/blog/how-to-track-your-/').status_code, 404)      # (short: never guessed)
        self.assertEqual(self.client.get('/blog/how-to-track-your-money-in-india-now/').status_code, 404)
        BlogPost.objects.create(title='V', slug='how-to-track-your-net-worth-in-india-for-families', summary='s', content='c')
        self.assertEqual(self.client.get('/blog/how-to-track-your-net-worth-in-india/').status_code, 404)

    def test_the_real_address_is_served_as_it_is(self):
        self.assertEqual(self.client.get(reverse('blog_detail', args=[self.post.slug])).status_code, 200)

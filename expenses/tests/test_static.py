import base64
import json

import dns.flags
import dns.message
import dns.rdatatype
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse


@override_settings(RECAPTCHA_PUBLIC_KEY=None, RECAPTCHA_PRIVATE_KEY=None)
class StaticPageTest(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()

    def test_landing_page(self):
        url = reverse('landing')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('Link', response)
        self.assertIn('rel="service-doc"', response['Link'])

    def test_pricing_page(self):
        url = reverse('pricing')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_contact_form_submission(self):
        url = reverse('contact')
        data = {
            'name': 'Test',
            'email': 'test@example.com',
            'subject': 'Hello',
            'message': 'This is a test message with sufficient length.',
            'website': '' # Honeypot
        }
        # Assuming email backend is setup for testing else it might fail or send real email?
        # Usually tests use locmem backend.
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)

    def test_contact_form_hourly_rate_limit(self):
        url = reverse('contact')
        data = {
            'name': 'Rate Tester',
            'email': 'ratetest@example.com',
            'subject': 'Rate limit check',
            'message': 'This is a valid test message with sufficient length.',
            'website': ''
        }
        ip_header = {'HTTP_X_FORWARDED_FOR': '203.0.113.10'}

        # RATE_LIMIT_HOURLY is 3; first 3 requests succeed (redirect 302)
        for _ in range(3):
            res = self.client.post(url, data, **ip_header)
            self.assertEqual(res.status_code, 302)

        # 4th request from same IP within the hour is rejected
        res = self.client.post(url, data, **ip_header)
        self.assertEqual(res.status_code, 200)
        messages_list = list(res.context['messages'])
        self.assertTrue(any("Too many submissions" in str(m) for m in messages_list))

    def test_contact_form_spam_keyword_rejected(self):
        url = reverse('contact')
        data = {
            'name': 'Spammer',
            'email': 'spammer@example.com',
            'subject': 'Unsolicited offer',
            'message': 'Buy cheap viagra now with instant discount!',
            'website': ''
        }
        response = self.client.post(url, data, HTTP_X_FORWARDED_FOR='203.0.113.20')
        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context['messages'])
        self.assertTrue(any("potential spam" in str(m) for m in messages_list))

    def test_contact_form_disposable_email_rejected(self):
        url = reverse('contact')
        data = {
            'name': 'Disposable User',
            'email': 'throwaway@tempmail.com',
            'subject': 'Disposable email check',
            'message': 'This is a valid long enough message from disposable email.',
            'website': ''
        }
        response = self.client.post(url, data, HTTP_X_FORWARDED_FOR='203.0.113.30')
        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context['messages'])
        self.assertTrue(any("permanent email address" in str(m).lower() for m in messages_list))

    def test_demo_login(self):
        from django.contrib.auth.models import User
        # Create demo user
        User.objects.create_user(username='demo', password='password')
        url = reverse('demo_login')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        # Check logged in
        self.assertIn('_auth_user_id', self.client.session)

    def test_contact_page(self):
        url = reverse('contact')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_robots_txt(self):
         url = reverse('robots_txt')
         response = self.client.get(url)
         self.assertEqual(response.status_code, 200)
         self.assertTrue(response['Content-Type'].startswith('text/plain'))
         self.assertEqual(response['Access-Control-Allow-Origin'], '*')
         self.assertIn("Content-Signal: ai-train=no, search=yes, ai-input=yes", response.content.decode('utf-8'))

    def test_alternatives_hub_and_faq_schema(self):
        import json
        import re

        hub = self.client.get(reverse('alternatives'))
        self.assertEqual(hub.status_code, 200)
        for name in ('axio-alternative', 'walnut-alternative-no-sms', 'indmoney-alternative-privacy'):
            self.assertContains(hub, reverse(name))
            page = self.client.get(reverse(name))
            self.assertEqual(page.status_code, 200)
            blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', page.content.decode(), re.S)
            schema = json.loads(blocks[-1])
            self.assertEqual(schema['@type'], 'FAQPage')
            self.assertTrue(schema['mainEntity'])

    def test_llms_txt(self):
         response = self.client.get('/llms.txt')
         self.assertEqual(response.status_code, 200)
         self.assertTrue(response['Content-Type'].startswith('text/plain'))
         self.assertEqual(response['Access-Control-Allow-Origin'], '*')
         self.assertIn('# TrackMyRupee', response.content.decode('utf-8'))

    def test_doh_json_get(self):
        # 1. Test JSON GET queries for SVCB
        url = reverse('dns-query-short')
        response = self.client.get(url, {'name': '_a2a._agents.localhost', 'type': 'SVCB'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/dns-json')
        data = json.loads(response.content.decode('utf-8'))
        self.assertEqual(data['Status'], 0)
        self.assertTrue(data['AD'])
        self.assertEqual(len(data['Answer']), 1)
        self.assertEqual(data['Answer'][0]['type'], 64)
        self.assertIn('alpn=a2a', data['Answer'][0]['data'])
        self.assertIn('localhost.', data['Answer'][0]['data'])

    def test_doh_json_post(self):
        # 2. Test JSON POST queries for HTTPS
        url = reverse('dns-query-wellknown')
        post_data = {'name': '_index._agents.example.com', 'type': 'HTTPS'}
        response = self.client.post(
            url,
            json.dumps(post_data),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/dns-json')
        data = json.loads(response.content.decode('utf-8'))
        self.assertEqual(data['Status'], 0)
        self.assertEqual(len(data['Answer']), 1)
        self.assertEqual(data['Answer'][0]['type'], 65)
        self.assertIn('example.com.', data['Answer'][0]['data'])

    def test_doh_binary_get(self):
        # 3. Test Binary GET query using base64url encoding
        msg = dns.message.make_query('_api-catalog._agents.localhost', dns.rdatatype.SVCB)
        wire = msg.to_wire()
        dns_param = base64.urlsafe_b64encode(wire).decode('utf-8').rstrip('=')
        
        url = reverse('dns-query-short-slash')
        response = self.client.get(url, {'dns': dns_param})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/dns-message')
        
        res_msg = dns.message.from_wire(response.content)
        self.assertTrue(res_msg.flags & dns.flags.AD)
        self.assertEqual(len(res_msg.answer), 1)
        rrset = res_msg.answer[0]
        self.assertEqual(rrset.rdtype, dns.rdatatype.SVCB)
        self.assertIn('localhost.', rrset[0].to_text())

    def test_doh_binary_post(self):
        # 4. Test Binary POST query with raw dns message body
        msg = dns.message.make_query('_service-desc._agents.trackmyrupee.com', dns.rdatatype.HTTPS)
        wire = msg.to_wire()
        
        url = reverse('dns-query-wellknown-slash')
        response = self.client.post(
            url,
            wire,
            content_type='application/dns-message'
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/dns-message')
        
        res_msg = dns.message.from_wire(response.content)
        self.assertTrue(res_msg.flags & dns.flags.AD)
        self.assertEqual(len(res_msg.answer), 1)
        rrset = res_msg.answer[0]
        self.assertEqual(rrset.rdtype, dns.rdatatype.HTTPS)
        self.assertIn('trackmyrupee.com.', rrset[0].to_text())

    def test_markdown_negotiation(self):
        url = reverse('landing')
        
        # Request without text/markdown (default browser request)
        response_html = self.client.get(url)
        self.assertEqual(response_html.status_code, 200)
        self.assertTrue(response_html['Content-Type'].startswith('text/html'))
        self.assertIn('<html', response_html.content.decode('utf-8').lower())

        # Request with Accept: text/markdown
        response_md = self.client.get(url, HTTP_ACCEPT='text/markdown')
        self.assertEqual(response_md.status_code, 200)
        self.assertEqual(response_md['Content-Type'], 'text/markdown')
        self.assertIn('X-Markdown-Tokens', response_md)
        self.assertIn('Vary', response_md)
        self.assertIn('Accept', response_md['Vary'])
        
        md_body = response_md.content.decode('utf-8')
        # Should not contain HTML layout tags
        self.assertNotIn('<html', md_body.lower())
        self.assertNotIn('<body', md_body.lower())
        # Should contain page content in markdown structure (e.g. headers or links)
        self.assertTrue(len(md_body) > 0)
        token_count = int(response_md['X-Markdown-Tokens'])
        self.assertEqual(token_count, len(md_body) // 4)

    def test_axio_alternative_page(self):
        url = reverse('axio-alternative')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'alternative_landing.html')
        content = response.content.decode('utf-8')
        self.assertIn('Axio', content)
        self.assertIn('Expense tracker India without SMS permission', content)
        self.assertIn('Best secure manual budgeting app India', content)

    def test_walnut_alternative_page(self):
        url = reverse('walnut-alternative-no-sms')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'alternative_landing.html')
        content = response.content.decode('utf-8')
        self.assertIn('Walnut', content)
        self.assertIn('Expense tracker India without SMS permission', content)
        self.assertIn('Best secure manual budgeting app India', content)

    def test_indmoney_alternative_page(self):
        url = reverse('indmoney-alternative-privacy')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'alternative_landing.html')
        content = response.content.decode('utf-8')
        self.assertIn('INDmoney', content)
        self.assertIn('Best secure manual budgeting app India', content)
        self.assertIn('INDmoney alternative privacy', content)

    def test_alternative_pages_redirect_authenticated_user(self):
        from django.contrib.auth.models import User
        user = User.objects.create_user(username='testuser', password='password')
        profile = user.profile
        profile.consent_granted = True
        profile.has_seen_tutorial = True
        profile.save()
        
        self.client.login(username='testuser', password='password')
        
        for url_name in ['axio-alternative', 'walnut-alternative-no-sms', 'indmoney-alternative-privacy']:
            url = reverse(url_name)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertRedirects(response, reverse('home'))



 


class AlternativeSnippetTests(TestCase):
    """The titles of the comparison pages use the words people type, and fit a search result."""

    def title(self, name):
        import re
        html = self.client.get(reverse(name)).content.decode()
        return re.search(r'<title>(.*?)</title>', html, re.S).group(1).strip()

    def test_titles_use_the_searched_phrase_and_fit(self):
        for name, phrase in (('axio-alternative', 'Axio Alternative'), ('walnut-alternative-no-sms', 'Walnut App Alternative'),
                             ('indmoney-alternative-privacy', 'INDmoney Alternatives')):
            with self.subTest(page=name):
                title = self.title(name)
                self.assertTrue(title.startswith(phrase), title)
                self.assertLessEqual(len(title), 62, title)


class GuidePageTests(TestCase):
    NAMES = ('is-axio-safe', 'axio-vs-walnut', 'net-worth-tracker-india', 'family-net-worth-tracker')

    def get(self, name):
        return self.client.get(reverse(name))

    def test_each_page_renders_with_its_own_title_description_and_one_heading(self):
        import re
        seen = set()
        for name in self.NAMES:
            with self.subTest(page=name):
                response = self.get(name)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                title = re.search(r'<title>(.*?)</title>', html, re.S).group(1).strip()
                self.assertLessEqual(len(title), 66, title)
                self.assertNotIn(title, seen)
                seen.add(title)
                description = re.search(r'<meta name="description" content="([^"]*)"', html).group(1)
                self.assertTrue(70 <= len(description) <= 170, len(description))
                self.assertEqual(html.count('<h1'), 1)

    def test_the_questions_are_marked_up_for_search(self):
        import re
        for name in self.NAMES:
            with self.subTest(page=name):
                block = re.search(r'<script type="application/ld\+json">(\{.*?"FAQPage".*?\})</script>', self.get(name).content.decode(), re.S).group(1)
                data = json.loads(block)
                self.assertGreaterEqual(len(data['mainEntity']), 2)

    def test_the_pages_are_in_the_sitemap_and_the_hub_and_llms_txt(self):
        from finance_tracker.sitemaps import StaticViewSitemap
        items = StaticViewSitemap().items()
        llms = self.client.get('/llms.txt').content.decode()
        for name in self.NAMES:
            with self.subTest(page=name):
                self.assertIn(name, items)
                self.assertIn(reverse(name), llms)
        hub = self.client.get(reverse('alternatives')).content.decode()
        self.assertIn(reverse('is-axio-safe'), hub)
        self.assertIn(reverse('axio-vs-walnut'), hub)

    def test_every_internal_link_on_the_pages_resolves(self):
        import re
        for name in self.NAMES:
            html = self.get(name).content.decode()
            for href in set(re.findall(r'href="(/[^"#?]*)', html)):
                if href.startswith(('/static/', '/media/', '//')):
                    continue
                self.assertNotEqual(self.client.get(href).status_code, 404, (name, href))

    def test_a_signed_in_person_is_sent_home(self):
        from django.contrib.auth.models import User
        self.client.force_login(User.objects.create_user('someone', password='x'))
        self.assertEqual(self.get('net-worth-tracker-india').status_code, 302)

    def test_the_net_worth_pages_point_to_the_guide_post_when_it_exists(self):
        from blog.models import BlogPost
        post = BlogPost.objects.create(title='How to Track Net Worth', slug='how-to-track-your-net-worth-in-india-test', summary='s', content='c')
        self.assertIn(reverse('blog_detail', args=[post.slug]), self.get('net-worth-tracker-india').content.decode())


class CanonicalAddressTests(TestCase):
    def canonical(self, path, **extra):
        import re
        html = self.client.get(path, **extra).content.decode()
        found = re.findall(r'<link rel="canonical" href="([^"]*)"', html)
        self.assertEqual(len(found), 1, (path, found))
        return found[0]

    def test_a_page_has_one_canonical_on_the_site_host_over_https(self):
        for path in ('/alternatives/', '/alternatives/axio-alternative/', '/blog/', '/pricing/', '/net-worth-tracker-india/'):
            with self.subTest(path=path):
                self.assertEqual(self.canonical(path), f'https://trackmyrupee.com{path}')

    def test_another_way_in_does_not_change_it(self):
        self.assertEqual(self.canonical('/alternatives/?utm_source=x', HTTP_HOST='testserver'),
                         'https://trackmyrupee.com/alternatives/')

    def test_robots_points_to_the_one_sitemap(self):
        self.assertIn('Sitemap: https://trackmyrupee.com/sitemap.xml', self.client.get('/robots.txt').content.decode())

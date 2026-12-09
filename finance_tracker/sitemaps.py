from django.contrib import sitemaps
from django.urls import reverse


class StaticViewSitemap(sitemaps.Sitemap):
    priority = 0.5
    changefreq = 'monthly'
    protocol = 'https'

    def items(self):
        return [
            'landing', 'features', 'about', 'account_signup', 'account_login', 'contact',
            'privacy-policy', 'terms-of-service', 'refund-policy', 'security',
            'blog_list', 'loan-emi-calculator', 'alternatives', 'axio-alternative',
            'walnut-alternative-no-sms', 'indmoney-alternative-privacy', 'is-axio-safe', 'axio-vs-walnut',
            'net-worth-tracker-india', 'family-net-worth-tracker',
        ]

    def location(self, item):
        return reverse(item)

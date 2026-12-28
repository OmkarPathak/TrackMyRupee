"""
URL configuration for finance_tracker project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
import os

from django.conf import settings
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.http import HttpResponse
from django.urls import include, path
from django.views.decorators.http import require_GET
from django.views.generic import TemplateView
from django.views.i18n import JavaScriptCatalog
from django.views.generic.base import RedirectView
from expenses.views.announcement_media import announcement_image  # noqa: E402

from blog.sitemap import BlogSitemap
from finance_tracker.sitemaps import StaticViewSitemap

sitemaps = {
    'static': StaticViewSitemap,
    'blog': BlogSitemap,
}


@require_GET
def robots_txt(request):
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /admin/",
        "Disallow: /dashboard/",
        "Disallow: /expenses/",
        "Disallow: /settings/",
        "Disallow: /accounts/",
        "Content-Signal: ai-train=no, search=yes, ai-input=yes",
        "Allow: /blog/",
        "Allow: /pricing/",
        "Allow: /contact/",
        "Allow: /about/",
        "Allow: /features/",
        "Allow: /alternatives/",

        f"Sitemap: {settings.SITE_URL}/sitemap.xml",
    ]
    response = HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")
    response["Access-Control-Allow-Origin"] = "*"
    return response

@require_GET
def llms_txt(request):
    file_path = os.path.join(settings.BASE_DIR, 'llms.txt')
    if os.path.exists(file_path):
        try:
            with open(file_path, encoding='utf-8') as f:
                content = f.read()
            response = HttpResponse(content, content_type="text/plain; charset=utf-8")
            response["Access-Control-Allow-Origin"] = "*"
            return response
        except Exception:
            pass
    return HttpResponse("llms.txt not found", status=404)

SECURITY_TXT = "\n".join([
    "Contact: mailto:support@trackmyrupee.com",
    "Expires: 2027-09-30T00:00:00.000Z",
    "Preferred-Languages: en",
    "Canonical: https://trackmyrupee.com/.well-known/security.txt",
    "",
])


@require_GET
def security_txt(request):
    # RFC 9116: Expires should be less than a year away. Renew it before it passes; a test fails 30 days
    # beforehand as a reminder.
    return HttpResponse(SECURITY_TXT, content_type="text/plain; charset=utf-8")


def favicon(request):
    """The tab icon at the address browsers ask for by default (/favicon.ico), so even a page without icon links shows the current logo."""
    from django.http import FileResponse
    response = FileResponse(open(settings.BASE_DIR / 'static' / 'favicon.ico', 'rb'), content_type='image/x-icon')
    response['Cache-Control'] = 'public, max-age=86400'
    return response


from django.conf.urls.static import static
from django.urls import include, path, re_path
from django.views.generic import RedirectView, TemplateView
from django.views.decorators.cache import cache_control, never_cache

urlpatterns = [
    # Cached by the browser for a day; the page requests it as /jsi18n/?l=<language>, so a language switch is a new URL.
    path('jsi18n/', cache_control(public=True, max_age=86400)(JavaScriptCatalog.as_view(domain='djangojs')), name='tmr-javascript-catalog'),
    path('auth/login/', RedirectView.as_view(pattern_name='account_login', permanent=True)), # Redirect legacy login
    path('accounts/', include('allauth.urls')),
    path('sitemap.xml', sitemap, {'sitemaps': sitemaps}, name='django.contrib.sitemaps.views.sitemap'),
    path('robots.txt', robots_txt, name='robots_txt'),
    path('llms.txt', llms_txt),
    path('.well-known/security.txt', security_txt, name='security-txt'),
    path('favicon.ico', favicon, name='favicon'),
    re_path(r'^apple-touch-icon.*\.png$', RedirectView.as_view(url='/static/img/pwa-icon-512.png')),
    path('blog/', include('blog.urls')),
    path('', include('expenses.urls')),
    # PWA
    path('manifest.json', TemplateView.as_view(template_name='manifest.json', content_type='application/json'), name='manifest'),
    path('service-worker.js', never_cache(TemplateView.as_view(template_name='service-worker.js', content_type='application/javascript')), name='service-worker'),
    path('offline/', TemplateView.as_view(template_name='offline.html'), name='offline'),
    path('webpush/', include('webpush.urls')),
    path('media/announcements/<path:path>', announcement_image, name='announcement-image'),
    path('', include('connector.urls')),
]

if settings.ENABLE_ADMIN_URL:
    urlpatterns.append(path('tmr_admin/', admin.site.urls))

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

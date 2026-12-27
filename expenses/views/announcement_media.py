"""Announcement pictures, uploaded in the admin, served to everyone: the pop-up, the email and the push message all
link to them. Django serves uploads only with DEBUG on, so without this they were missing on the live site.

Only this one directory, and only pictures: anything else under MEDIA_ROOT stays private.
"""
from pathlib import Path

from django.conf import settings
from django.http import Http404
from django.views.decorators.http import require_safe
from django.views.static import serve

PICTURES = ('.png', '.jpg', '.jpeg', '.gif', '.webp')          # what Announcement.clean() allows


@require_safe
def announcement_image(request, path):
    if not path.lower().endswith(PICTURES):
        raise Http404
    response = serve(request, path, document_root=Path(settings.MEDIA_ROOT) / 'announcements')
    response['Cache-Control'] = 'public, max-age=86400'
    return response

from urllib.parse import urlsplit

from django import template
from django.urls import reverse

from ..views.utils import get_safe_redirect_url

register = template.Library()


@register.simple_tag(takes_context=True)
def cancel_url(context, view_name, *args):
    """Where a page's Cancel link goes: back where the person came from. That is ``next`` when the address names one,
    else the page that linked here, else ``view_name``. Only addresses on this site are used.

    Returns (url, carried) as a dict: a form refused by the server is its own referrer, so the page posts ``carried``
    back as ``cancel_to``. (Not ``next``: that would also change where saving goes.)"""
    fallback = reverse(view_name, args=args)
    request = context.get('request')
    if request is None:
        return {'url': fallback, 'carried': ''}
    for candidate in (request.GET.get('next'), request.POST.get('next'), request.POST.get('cancel_to'),
                      request.META.get('HTTP_REFERER')):
        url = get_safe_redirect_url(request, candidate, '')
        if url and urlsplit(url).path != request.path:       # (never back to the page being cancelled)
            return {'url': url, 'carried': url}
    return {'url': fallback, 'carried': ''}

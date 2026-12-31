"""The same form sent twice is saved once.

A double tap, an answer lost on a weak connection and sent again, "Resubmit the form?" after a reload: the second copy is the same,
letter for letter, down to the mark the page put in it (`_once`, see templates/base.html). It gets the answer the first one got, and
its view never runs. A form filled in again has another mark or other words, and is saved as usual.

Only an answer that sends the person on (a redirect, which is how a saved form answers) counts: a form that came back with a mistake
can be sent again. If the cache is down, forms work as if this were not here.
"""
import hashlib
import logging
import time

from django.core.cache import cache
from django.http import HttpResponseRedirect

logger = logging.getLogger(__name__)

REMEMBER = 10 * 60          # seconds
LONGEST_SAVE = 60           # a first copy that has not answered after this is taken for lost
WAIT = 12                   # how long the second copy waits for the first one's answer
WORKING = 'working'


def _key(request):
    parts = [str(request.user.pk), request.method, request.get_full_path()]
    for name in sorted(request.POST):
        if name != 'csrfmiddlewaretoken':
            parts += [name, *request.POST.getlist(name)]
    return 'once:' + hashlib.sha256('\x1f'.join(parts).encode()).hexdigest()


class OnceMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        key = getattr(request, '_once_key', None)
        if key:
            try:
                if response.status_code == 302:
                    cache.set(key, response['Location'], REMEMBER)
                else:
                    cache.delete(key)
            except Exception:
                logger.warning('once: the answer could not be kept', exc_info=True)
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        # (a file is not compared, so a form with one is left alone: the import page has its own guard)
        # is_authenticated is tested first on purpose: reading request.POST or request.FILES consumes a
        # multipart body, so for a visitor it would break a later request.body read (a 500 on the signed
        # token endpoints). A visitor never has a _once form, so there is nothing to miss by skipping early.
        if not request.user.is_authenticated or request.method != 'POST' or request.FILES or not request.POST.get('_once'):
            return None
        try:
            key = _key(request)
            if cache.add(key, WORKING, LONGEST_SAVE):
                request._once_key = key
                return None
            answer, until = cache.get(key), time.monotonic() + WAIT
            while answer == WORKING and time.monotonic() < until:
                time.sleep(0.1)
                answer = cache.get(key)
        except Exception:
            logger.warning('once: the cache could not be asked', exc_info=True)
            return None
        if answer and answer != WORKING:
            return HttpResponseRedirect(answer)
        if answer == WORKING:
            return HttpResponseRedirect(request.get_full_path())        # (still saving: show the page again rather than save twice)
        return None                                                     # (the first one came back with a mistake, or is gone)

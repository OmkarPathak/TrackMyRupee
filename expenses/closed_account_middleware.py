"""What a person sees when something would change a closed account (see account_closing.py), wherever it came from."""
from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from .account_closing import AccountClosed


class ClosedAccountMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if not isinstance(exception, AccountClosed):
            return None
        text = str(exception)
        wants_json = 'application/json' in request.headers.get('Accept', '') or request.content_type == 'application/json'
        if wants_json or (request.headers.get('X-Requested-With') == 'XMLHttpRequest' and not request.headers.get('HX-Request')):
            # (the names the app's own scripts read a refusal from)
            return JsonResponse({'ok': False, 'success': False, 'error': text, 'message': text}, status=409)
        messages.error(request, text)
        from .views.utils import get_safe_redirect_url
        back = get_safe_redirect_url(request, request.META.get('HTTP_REFERER', ''), reverse('account-detail', args=[exception.account.uuid]))
        if request.headers.get('HX-Request'):
            response = HttpResponse(status=200)
            response['HX-Redirect'] = back
            return response
        return redirect(back)

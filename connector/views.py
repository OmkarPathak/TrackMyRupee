from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from oauth2_provider.models import get_application_model
from oauth2_provider.views import AuthorizationView, RevokeTokenView, TokenView

from finance_tracker.client_ip import client_ip

from . import access, added
from .connections import connections, disconnect
from .limits import over_limit
from .models import AddedEntry
from .scopes import ADD, READS, SCOPES


def offered():
    """What may be asked for just now."""
    return list(SCOPES) if access.writes_enabled() else list(READS)


def only_when_enabled(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not access.enabled():
            raise Http404
        return view(request, *args, **kwargs)
    return wrapped


# ── What a client reads to find out how to sign in ───────────────────────────────────────────────

@only_when_enabled
@require_GET
def resource_metadata(request):
    return JsonResponse({
        'resource': access.resource_url(),
        'authorization_servers': [access.base_url()],
        'scopes_supported': offered(),
        'bearer_methods_supported': ['header'],
        'resource_name': 'TrackMyRupee',
    })


@only_when_enabled
@require_GET
def server_metadata(request):
    base = access.base_url()
    return JsonResponse({
        'issuer': base,
        'authorization_endpoint': base + '/oauth/authorize/',
        'token_endpoint': base + '/oauth/token/',
        'revocation_endpoint': base + '/oauth/revoke/',
        'response_types_supported': ['code'],
        'grant_types_supported': ['authorization_code', 'refresh_token'],
        'code_challenge_methods_supported': ['S256'],
        'token_endpoint_auth_methods_supported': ['none'],
        'revocation_endpoint_auth_methods_supported': ['none'],
        'client_id_metadata_document_supported': True,
        'authorization_response_iss_parameter_supported': True,
        'scopes_supported': offered(),
    })


# ── Consent ──────────────────────────────────────────────────────────────────────────────────────

class ConsentView(AuthorizationView):
    """The library's authorization view with our page, and our rules about who may say yes."""
    template_name = 'connector/consent.html'

    def get(self, request, *args, **kwargs):
        if request.GET.getlist('resource') != [access.resource_url()]:
            return self.refuse(_('This request was not made for TrackMyRupee. Copy your link again and retry.'))
        # Always ask: "approval_prompt=auto" in the address would otherwise skip this page on a second sign-in
        query = request.GET.copy()
        query['approval_prompt'] = 'force'
        query.pop('prompt', None)
        request.GET = query
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if not access.available_to(request.user):
            raise Http404
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        # The page was opened first, which is what registers the client; without that the library would crash
        if not get_application_model().objects.filter(client_id=form.cleaned_data.get('client_id')).exists():
            return self.refuse(_('This request was not made for TrackMyRupee. Copy your link again and retry.'))
        if form.cleaned_data.get('allow'):
            if not access.may_connect(self.request.user):
                return self.refuse(_('Connecting an AI assistant needs TrackMyRupee Pro.'), status=403)
            if form.cleaned_data.get('resource') != access.resource_url():
                return self.refuse(_('This request was not made for TrackMyRupee. Copy your link again and retry.'))
            requested = (form.cleaned_data.get('scope') or '').split()
            chosen = [s for s in self.request.POST.getlist('share') if s in requested and s in SCOPES
                      and (s != ADD or access.may_write(self.request.user))]
            if not chosen:
                return self.refuse(_('Choose at least one thing to share, or press Cancel.'))
            form.cleaned_data['scope'] = ' '.join(chosen)
            # The new answer replaces any earlier one, so Connected apps never shows less than the app can read
            disconnect(self.request.user, get_application_model().objects.get(client_id=form.cleaned_data['client_id']))
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['may_connect'] = access.may_connect(self.request.user)
        asked = context.get('scopes', [])
        context['shareable'] = [(name, READS[name]) for name in asked if name in READS]
        context['may_add'] = ADD in asked and access.may_write(self.request.user)
        return context

    def refuse(self, message, status=400):
        return render(self.request, 'connector/refused.html', {'message': message}, status=status)


_consent = ConsentView.as_view()


@only_when_enabled
def authorize(request):
    if request.user.is_authenticated and not access.on_allowlist(request.user):
        raise Http404
    # Shown on its own, without the app's menus: a stray tap on one would leave the request half done
    request.bare_page = True
    return _consent(request)


# ── Tokens ───────────────────────────────────────────────────────────────────────────────────────

def _limited(view, name, limit):
    """Refuse a flood. Claude's servers share a few addresses between all users, so the limit is generous."""
    @csrf_exempt                                    # no cookie is read: the request is signed by the code it carries
    @only_when_enabled
    def wrapped(request, *args, **kwargs):
        if over_limit(name, client_ip(request), limit):
            response = HttpResponse(status=429)
            response['Retry-After'] = '60'
            return response
        return view(request, *args, **kwargs)
    return wrapped


token = _limited(TokenView.as_view(), 'token', 300)
revoke = _limited(RevokeTokenView.as_view(), 'revoke', 60)


# ── Settings: connected apps ─────────────────────────────────────────────────────────────────────

@login_required
def connected_apps(request):
    if not access.available_to(request.user):
        raise Http404
    return render(request, 'connector/connected_apps.html', {
        'connections': connections(request.user),
        'may_connect': access.may_connect(request.user),
        'link': access.resource_url(),
        'may_write': access.may_write(request.user),
        'added': added.recent(request.user),
        'today': timezone.localdate(),
        'yesterday': timezone.localdate() - timedelta(days=1),
    })


@login_required
@require_POST
def disconnect_app(request, pk):
    # No plan or switch check: taking access away must always work
    app = get_object_or_404(get_application_model(), pk=pk)
    disconnect(request.user, app)
    messages.success(request, _('%(app)s is disconnected.') % {'app': app.name or _('The app')})
    return redirect('connected-apps')


@login_required
@require_POST
def undo_added(request, pk):
    # No plan or switch check: taking an entry back must always work
    record = get_object_or_404(AddedEntry, pk=pk, user=request.user)
    try:
        added.undo(record)
        messages.success(request, _('Undone. Your balances are as they were before it.'))
    except added.CannotUndo as problem:
        messages.error(request, str(problem))
    return redirect(reverse('connected-apps') + '#added' if access.available_to(request.user) else 'all-transactions')

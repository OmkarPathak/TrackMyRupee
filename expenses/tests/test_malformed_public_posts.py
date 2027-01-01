"""An unsigned-in request with a junk body to the public signed-token endpoints must be turned away cleanly,
never answered with a 500. These views read request.body as JSON; a form-encoded body consumes the request
stream, which used to make the later body read raise (OnceMiddleware read request.POST for every POST)."""
from django.test import TestCase, Client, override_settings


@override_settings(SECURE_SSL_REDIRECT=False)
class MalformedPublicPostTests(TestCase):
    # csrf_exempt, visitor-reachable, and each reads request.body as JSON
    PATHS = ('/api/day-check/answer/', '/api/alerts/answer/', '/api/resend-verification/')

    def _post(self, path, **kw):
        return Client(raise_request_exception=False).post(path, **kw).status_code

    def test_a_form_body_is_turned_away_not_a_500(self):
        for path in self.PATHS:
            # the Django test client's default is multipart/form-data, which consumes the stream
            self.assertLess(self._post(path, data={'x': '1'}), 500, path)

    def test_an_empty_or_junk_body_is_turned_away_not_a_500(self):
        for path in self.PATHS:
            self.assertLess(self._post(path, data=b'', content_type='application/json'), 500, path)
            self.assertLess(self._post(path, data=b'not json at all', content_type='text/plain'), 500, path)

    def test_a_signed_in_form_post_still_does_not_500(self):
        from django.contrib.auth.models import User
        User.objects.create_user('someone', email='someone@example.com', password='pw-12345-x')
        c = Client(raise_request_exception=False)
        c.login(username='someone', password='pw-12345-x')
        for path in self.PATHS:
            self.assertLess(c.post(path, data={'x': '1'}).status_code, 500, path)

"""The whole-life stories again, on a connection so bad that every save arrives twice.

The answer to the first copy never reaches the browser, which sends the same thing again (a phone does this by itself on a weak
signal, and so does somebody who taps twice). The stories check the books after every step, so anything saved twice fails here:
a new form needs no test of its own.
"""
from django.test import tag

from e2e.test_whole_life import WholeLifeTests
from e2e.test_whole_life_family import FamilyTests
from e2e.test_whole_life_records import RecordsTests

# Signing in and changing a password end the session the second copy was sent with. The rest is no record of the person's.
ONCE = ('/accounts/login', '/accounts/signup', '/accounts/logout', '/password', '/i18n/', '/parse', '/event', '/api/prompts')


class SentTwice:
    copies = 0

    def new_page(self, *args, **kwargs):
        page = super().new_page(*args, **kwargs)
        page.context.route(lambda url: url.startswith(self.live_server_url), self.send_twice)
        return page

    def send_twice(self, route):
        request = route.request
        if request.method == 'POST' and not any(part in request.url for part in ONCE) and 'multipart' not in request.headers.get('content-type', ''):
            SentTwice.copies += 1
            route.fetch(max_redirects=0)
        route.fallback()


@tag('again')
class WholeLifeTwiceTests(SentTwice, WholeLifeTests):
    pass


@tag('again')
class RecordsTwiceTests(SentTwice, RecordsTests):
    pass


@tag('again')
class FamilyTwiceTests(SentTwice, FamilyTests):
    pass


del WholeLifeTests, FamilyTests, RecordsTests       # (or they would run here again)

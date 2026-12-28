"""The helpers the browser tests lean on."""
from django.urls import reverse

from e2e.base import E2ETestCase, make_user


class WaitUntilTests(E2ETestCase):
    def test_a_request_sent_during_the_wait_gets_through(self):
        """With the outside network blocked, each request passes through this process: sleeping here held it back."""
        page = self.new_page(make_user('waiter'))
        self.open(page, reverse('expense-list'))
        answered = []
        page.on('response', lambda response: answered.append(response.url) if 'late=1' in response.url else None)
        page.evaluate("setTimeout(() => fetch(location.pathname + '?late=1'), 300)")
        self.wait_until(lambda: answered, 'the request never got through', seconds=5)

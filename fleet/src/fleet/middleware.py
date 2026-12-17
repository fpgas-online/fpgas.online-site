"""The holds on boards, worked out once a request (fleet.services.held_boards).

A page asks for them from several places: the list of offered Pis, the boards that are not ready, the rows of
/fleet/. Each answer reads the newest report of every Pi, and earlier ones of a Pi whose check left a board of a held
kind unread. Within one request the holds and the reports do not change in any way a page could show, so the first
answer serves the rest.
"""

import contextvars

# {key: answer} of the request being served, None outside one (a management command, a test without a client): every
# call then works it out afresh.
MEMO = contextvars.ContextVar("fleet_holds_memo", default=None)


class HoldsOncePerRequestMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = MEMO.set({})
        try:
            return self.get_response(request)
        finally:
            MEMO.reset(token)

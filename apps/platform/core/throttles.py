"""Rate limits on what a signed-in person changes (build E80).

E74 limited the endpoints anyone can call (``throttle_scope``). These limit the changes a
person makes once signed in, counted per account (per visitor address when signed out):
offers, messages, checkout, new bags for sale, photos and addresses. A view names its
scope in ``change_throttle_scope``; only POST, PUT, PATCH and DELETE are counted, so
reading a page or a conversation is never limited. The rates are generous: a person never
meets them, a script repeating a request does. Over the limit: 429 ``throttled`` with
``Retry-After``.
"""

from typing import Any

from rest_framework.permissions import SAFE_METHODS
from rest_framework.request import Request
from rest_framework.throttling import ScopedRateThrottle


class ChangeRateThrottle(ScopedRateThrottle):
    scope_attr = "change_throttle_scope"

    def allow_request(self, request: Request, view: Any) -> bool:
        if request.method in SAFE_METHODS:
            return True
        return super().allow_request(request, view)

    def get_cache_key(self, request: Request, view: Any) -> str | None:
        # Its own key prefix, so a view with both kinds of limit counts them apart.
        key = super().get_cache_key(request, view)
        return f"change_{key}" if key else None

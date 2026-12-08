"""Cache headers for public answers (build E37).

Public answers that are the same for everyone (the shop, its filters, the catalog
lists, a passport, the delivery choices) say how long a browser or a shared cache
may keep them, so the shop is fast and the free Render plan does less work.
Answers that depend on who asks (a drop's lots for a list member, a listing in a
drop's early hours, the legal texts with "accepted") say ``private, no-cache``:
a browser keeps them but asks again each time, and a shared cache never keeps them.

Only a successful ``GET`` or ``HEAD`` is ever marked public: errors, other methods
and anything setting a cookie are left as they are.

Times are short on purpose. A piece that sells should leave the shop within a
minute; ``stale-while-revalidate`` lets a cache answer at once with the copy it has
while it fetches a fresh one.
"""

from typing import Any

from django.utils.cache import patch_cache_control, patch_vary_headers
from rest_framework.request import Request
from rest_framework.response import Response

# Seconds. The shop changes when a piece sells or a drop opens.
SHOP = 30
# A passport changes rarely (a new seal or hand-over).
PASSPORT = 60
# Menus and settings change when staff edit them.
CATALOG = 300


def public_cache_control(max_age: int) -> str:
    return f"public, max-age={max_age}, stale-while-revalidate={max_age * 2}"


def _cacheable(request: Request, response: Response) -> bool:
    return (
        request.method in ("GET", "HEAD")
        and response.status_code == 200
        and not response.cookies
        and not response.has_header("Cache-Control")
    )


class PublicCache:
    """Mixed into a view whose answer is the same for everyone.

    The view must not read who is asking: give it ``authentication_classes = ()``.
    """

    cache_seconds: int = SHOP

    def finalize_response(
        self, request: Request, response: Response, *args: Any, **kwargs: Any
    ) -> Response:
        response = super().finalize_response(request, response, *args, **kwargs)  # type: ignore[misc]
        if _cacheable(request, response):
            response["Cache-Control"] = public_cache_control(self.cache_seconds)
        return response


class PrivateCache:
    """Mixed into a public view whose answer depends on who is asking."""

    def finalize_response(
        self, request: Request, response: Response, *args: Any, **kwargs: Any
    ) -> Response:
        response = super().finalize_response(request, response, *args, **kwargs)  # type: ignore[misc]
        if request.method in ("GET", "HEAD") and not response.has_header("Cache-Control"):
            patch_cache_control(response, private=True, no_cache=True)
            patch_vary_headers(response, ("Cookie",))
        return response

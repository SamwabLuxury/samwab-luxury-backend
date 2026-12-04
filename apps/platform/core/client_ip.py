"""The IP address of the caller, for the audit log, legal acceptances and allauth's
rate limits.

Like the request ID, it lives in a context variable, so a service can read it
with ``get_client_ip()`` without the request being passed down to it.

Who the caller is (build E33). On the live site a request passes through proxies:
the shop's Cloudflare Worker (samwabluxury.com forwards ``/api/`` and ``/_allauth/``)
and Render's own. ``REMOTE_ADDR`` alone is Render's proxy, the same for everyone. So:

1. ``TRUSTED_PROXY_COUNT`` (env ``DJANGO_TRUSTED_PROXY_COUNT``; 1 on the live site,
   for Render): take the address that many hops from the right of
   ``X-Forwarded-For``, which Render writes. Anyone can send the header, but only the
   hops our own proxies append are believed.
2. ``PROXY_SECRET`` (env ``DJANGO_PROXY_SECRET``): when the Cloudflare Worker sends
   the same secret in ``X-Samwab-Proxy-Secret``, believe the visitor address it sends
   in ``X-Samwab-Client-IP`` (Cloudflare's ``CF-Connecting-IP``). Without the secret
   that header is ignored.

The result replaces ``REMOTE_ADDR`` for the rest of the request (the proxy's address
is kept in ``SAMWAB_PROXY_ADDR``), so everything that reads it, allauth included,
sees the visitor. The secret header is removed before anything else can log it.
"""

import hmac
import ipaddress
from collections.abc import Callable
from contextvars import ContextVar

from django.conf import settings
from django.http import HttpRequest, HttpResponse

_client_ip: ContextVar[str | None] = ContextVar("client_ip", default=None)

SECRET_HEADER = "HTTP_X_SAMWAB_PROXY_SECRET"  # noqa: S105 (a header name, not a secret)
CLIENT_HEADER = "HTTP_X_SAMWAB_CLIENT_IP"


def get_client_ip() -> str | None:
    """The caller's IP address, or ``None`` outside a request or when it is not one address."""
    return _client_ip.get()


def _one_address(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def visitor_address(request: HttpRequest) -> str | None:
    """Who is calling, by the rules in the module notes."""
    meta = request.META
    found = _one_address(meta.get("REMOTE_ADDR", ""))
    hops = int(getattr(settings, "TRUSTED_PROXY_COUNT", 0) or 0)
    forwarded = meta.get("HTTP_X_FORWARDED_FOR", "")
    if hops > 0 and forwarded:
        parts = [part.strip() for part in forwarded.split(",")]
        if len(parts) >= hops:
            found = _one_address(parts[-hops]) or found
    secret = str(getattr(settings, "PROXY_SECRET", "") or "")
    sent = meta.get(SECRET_HEADER, "")
    if secret and sent and hmac.compare_digest(sent.encode(), secret.encode()):
        found = _one_address(meta.get(CLIENT_HEADER, "")) or found
    return found


class ClientIpMiddleware:
    """Work out the caller's IP address and remember it while the request is handled."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        found = visitor_address(request)
        request.META.pop(SECRET_HEADER, None)  # never kept, never logged
        if found and found != request.META.get("REMOTE_ADDR"):
            request.META["SAMWAB_PROXY_ADDR"] = request.META.get("REMOTE_ADDR", "")
            request.META["REMOTE_ADDR"] = found
        token = _client_ip.set(found)
        try:
            return self.get_response(request)
        finally:
            _client_ip.reset(token)

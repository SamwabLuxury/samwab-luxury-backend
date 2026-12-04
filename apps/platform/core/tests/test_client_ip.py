"""Tests for apps.platform.core.client_ip: the caller's IP address, kept for the audit log."""

from typing import Any

import pytest
from django.http import HttpRequest, HttpResponse
from django.test import Client, RequestFactory, override_settings

from apps.platform.core.client_ip import ClientIpMiddleware, get_client_ip


def run(remote_addr: str) -> str | None:
    seen: list[str | None] = []

    def view(request: HttpRequest) -> HttpResponse:
        seen.append(get_client_ip())
        return HttpResponse()

    ClientIpMiddleware(view)(RequestFactory().get("/", REMOTE_ADDR=remote_addr))
    return seen[0]


def test_outside_a_request_there_is_no_ip() -> None:
    assert get_client_ip() is None


@pytest.mark.parametrize("address", ["127.0.0.1", "203.0.113.9", "2001:db8::1"])
def test_the_address_of_the_caller_is_kept_during_the_request(address: str) -> None:
    assert run(address) == address


@pytest.mark.parametrize("address", ["", "not-an-ip", "10.0.0.1, 10.0.0.2"])
def test_anything_that_is_not_one_ip_address_is_ignored(address: str) -> None:
    assert run(address) is None


def test_the_ip_is_forgotten_when_the_request_ends() -> None:
    run("203.0.113.9")

    assert get_client_ip() is None


def test_a_forwarded_header_is_not_trusted() -> None:
    seen: list[str | None] = []

    def view(request: HttpRequest) -> HttpResponse:
        seen.append(get_client_ip())
        return HttpResponse()

    request = RequestFactory().get("/", REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="198.51.100.7")
    ClientIpMiddleware(view)(request)

    assert seen == ["10.0.0.1"]


# ---------- behind Cloudflare and Render (build E33) ----------

PROXY_SECRET = "made-up-proxy-secret-for-tests"  # noqa: S105 (made up)


def seen_with(**meta: Any) -> tuple[str | None, dict[str, Any]]:
    seen: list[str | None] = []
    metas: list[dict[str, Any]] = []

    def view(request: HttpRequest) -> HttpResponse:
        seen.append(get_client_ip())
        metas.append(dict(request.META))
        return HttpResponse()

    ClientIpMiddleware(view)(RequestFactory().get("/", **meta))
    return seen[0], metas[0]


@override_settings(TRUSTED_PROXY_COUNT=1)
def test_render_writes_the_caller_last_in_x_forwarded_for() -> None:
    ip, meta = seen_with(REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="1.2.3.4, 198.51.100.7")

    assert ip == "198.51.100.7"  # a made-up first hop is not believed
    assert meta["REMOTE_ADDR"] == "198.51.100.7"
    assert meta["SAMWAB_PROXY_ADDR"] == "10.0.0.1"


@override_settings(TRUSTED_PROXY_COUNT=1)
def test_too_few_hops_keeps_the_proxy_address() -> None:
    assert seen_with(REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="")[0] == "10.0.0.1"


@override_settings(TRUSTED_PROXY_COUNT=1, PROXY_SECRET=PROXY_SECRET)
def test_the_worker_with_the_secret_names_the_visitor() -> None:
    ip, meta = seen_with(
        REMOTE_ADDR="10.0.0.1",
        HTTP_X_FORWARDED_FOR="203.0.113.50",  # the Worker's own address
        HTTP_X_SAMWAB_PROXY_SECRET=PROXY_SECRET,
        HTTP_X_SAMWAB_CLIENT_IP="198.51.100.23",
    )

    assert ip == "198.51.100.23"
    assert "HTTP_X_SAMWAB_PROXY_SECRET" not in meta  # removed before anyone logs it


@pytest.mark.parametrize("sent", ["", "wrong-secret"])
@override_settings(TRUSTED_PROXY_COUNT=1, PROXY_SECRET=PROXY_SECRET)
def test_without_the_right_secret_the_header_is_ignored(sent: str) -> None:
    ip, _ = seen_with(
        REMOTE_ADDR="10.0.0.1",
        HTTP_X_FORWARDED_FOR="203.0.113.50",
        HTTP_X_SAMWAB_PROXY_SECRET=sent,
        HTTP_X_SAMWAB_CLIENT_IP="198.51.100.23",
    )

    assert ip == "203.0.113.50"


@override_settings(PROXY_SECRET="")
def test_no_secret_set_means_the_header_is_never_believed() -> None:
    ip, _ = seen_with(
        REMOTE_ADDR="10.0.0.1",
        HTTP_X_SAMWAB_PROXY_SECRET="",
        HTTP_X_SAMWAB_CLIENT_IP="198.51.100.23",
    )

    assert ip == "10.0.0.1"


@override_settings(TRUSTED_PROXY_COUNT=1, PROXY_SECRET=PROXY_SECRET)
def test_a_bad_address_from_the_worker_falls_back(db: Any) -> None:
    ip, _ = seen_with(
        REMOTE_ADDR="10.0.0.1",
        HTTP_X_FORWARDED_FOR="203.0.113.50",
        HTTP_X_SAMWAB_PROXY_SECRET=PROXY_SECRET,
        HTTP_X_SAMWAB_CLIENT_IP="nope",
    )

    assert ip == "203.0.113.50"


@pytest.mark.django_db
@override_settings(TRUSTED_PROXY_COUNT=1)
def test_allauth_rate_limits_see_each_visitor(client: Client, settings: Any) -> None:
    """allauth reads REMOTE_ADDR: two visitors behind the same proxy get separate limits."""
    from allauth.core.internal.httpkit import get_client_ip as allauth_ip

    seen: list[str | None] = []

    def view(request: HttpRequest) -> HttpResponse:
        seen.append(allauth_ip(request))
        return HttpResponse()

    for visitor in ("198.51.100.1", "198.51.100.2"):
        request = RequestFactory().get("/", REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR=visitor)
        ClientIpMiddleware(view)(request)

    assert seen == ["198.51.100.1", "198.51.100.2"]

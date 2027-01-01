"""Rate limits on the endpoints anyone can call (build E74, pre-launch check item 2):
mailing-list sign-up, confirm and leave; passport look-ups (Verify); waking the photo
service. Counted per visitor in the shared cache; over the limit is a 429 in plain words."""

from typing import Any

import pytest
from django.test import Client, override_settings
from rest_framework.throttling import ScopedRateThrottle

from configurations.settings import base

pytestmark = pytest.mark.django_db
JOIN = "/api/v1/mailing-list/"


@pytest.fixture
def tight(monkeypatch: Any) -> None:
    """Two calls a minute for every scope, so tests reach the limit quickly."""
    monkeypatch.setattr(
        ScopedRateThrottle,
        "THROTTLE_RATES",
        {"mailing_list": "2/min", "passport": "2/min", "wake": "2/min"},
    )


def join(client: Client, address: str = "10.0.0.1", email: str = "ada@example.com") -> Any:
    return client.post(JOIN, {"email": email}, content_type="application/json", REMOTE_ADDR=address)


def test_the_live_limits() -> None:
    rest = base.REST_FRAMEWORK
    assert rest["DEFAULT_THROTTLE_CLASSES"] == [
        "rest_framework.throttling.ScopedRateThrottle",
        "apps.platform.core.throttles.ChangeRateThrottle",  # build E80
    ]
    assert rest["DEFAULT_THROTTLE_RATES"] == {
        "mailing_list": "20/hour",
        "passport": "120/min",
        "wake": "30/min",
        "offers": "30/hour",
        "messages": "60/hour",
        "checkout": "20/hour",
        "sell_start": "20/day",
        "sell_photos": "300/hour",
        "addresses": "30/hour",
    }
    assert rest["NUM_PROXIES"] == 0  # ClientIpMiddleware already put the visitor in REMOTE_ADDR


@pytest.mark.usefixtures("tight")
def test_joining_too_often_is_a_429_in_plain_words(client: Client) -> None:
    assert join(client).status_code == 202
    assert join(client, email="bo@example.com").status_code == 202

    refused = join(client, email="cy@example.com")

    assert refused.status_code == 429
    assert refused["Content-Type"] == "application/problem+json"
    assert refused.json()["code"] == "throttled"
    assert "wait a moment" in refused.json()["detail"]
    assert int(refused["Retry-After"]) > 0


@pytest.mark.usefixtures("tight")
def test_each_visitor_has_their_own_count(client: Client) -> None:
    for _ in range(2):
        join(client, "10.0.0.1")

    assert join(client, "10.0.0.1").status_code == 429
    assert join(client, "10.0.0.2").status_code == 202


@pytest.mark.usefixtures("tight")
@override_settings(TRUSTED_PROXY_COUNT=0, PROXY_SECRET="proxy-secret-for-tests")  # noqa: S106
def test_behind_the_website_the_count_is_the_visitor_s_not_cloudflare_s(client: Client) -> None:
    def through_the_site(visitor: str) -> Any:
        return client.post(
            JOIN,
            {"email": "ada@example.com"},
            content_type="application/json",
            REMOTE_ADDR="172.68.0.9",  # a Cloudflare address, the same for everyone
            HTTP_X_SAMWAB_PROXY_SECRET="proxy-secret-for-tests",  # noqa: S106 (made up)
            HTTP_X_SAMWAB_CLIENT_IP=visitor,
        )

    for _ in range(2):
        through_the_site("203.0.113.5")

    assert through_the_site("203.0.113.5").status_code == 429
    assert through_the_site("198.51.100.7").status_code == 202


@pytest.mark.usefixtures("tight")
def test_confirm_and_leave_share_the_mailing_list_limit(client: Client) -> None:
    for path in ("confirm", "unsubscribe"):
        client.post(
            f"/api/v1/mailing-list/{path}/", {"token": "bad"}, content_type="application/json"
        )

    refused = client.post(
        "/api/v1/mailing-list/confirm/", {"token": "bad"}, content_type="application/json"
    )

    assert refused.status_code == 429


@pytest.mark.usefixtures("tight")
def test_one_click_unsubscribe_from_a_mail_provider_is_never_limited(client: Client) -> None:
    from django.urls import reverse

    from apps.users.mailing_list import services, tokens

    services.join("ada@example.com")
    url = reverse("mailing_list:one_click", args=[tokens.unsubscribe_token("ada@example.com")])
    for _ in range(4):
        assert client.post(url, REMOTE_ADDR="74.125.0.1").status_code == 200


@pytest.mark.usefixtures("tight")
def test_passport_look_ups_are_limited(client: Client) -> None:
    for _ in range(2):
        assert client.get("/api/v1/passports/NOSUCHCODE/").status_code == 404

    refused = client.get("/api/v1/passports/NOSUCHCODE/")

    assert refused.status_code == 429
    assert "public" not in refused.get("Cache-Control", "")  # a refusal is never cached


@pytest.mark.usefixtures("tight")
def test_waking_the_photo_service_is_limited(client: Client, monkeypatch: Any) -> None:
    from apps.intelligence.ml import client as ml_client

    monkeypatch.setattr(ml_client, "wake", lambda: None)
    for _ in range(2):
        assert client.post("/api/v1/sell/wake/").status_code == 204

    assert client.post("/api/v1/sell/wake/").status_code == 429


@pytest.mark.usefixtures("tight")
def test_the_shop_has_no_limit(client: Client) -> None:
    for _ in range(4):
        assert client.get("/api/v1/listings/").status_code == 200

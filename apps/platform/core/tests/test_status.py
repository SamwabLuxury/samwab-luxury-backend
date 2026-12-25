"""Build E69: what the website's status page shows, checked at most once a minute."""

from collections.abc import Iterator
from typing import Any

import pytest
from django.core.cache import caches
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext

from apps.money.payments.providers import fake_provider
from apps.money.payments.providers.stripe import StripeProvider
from apps.money.payments.tests.stripe_fakes import RecordingHTTPClient
from apps.platform.core import status

pytestmark = pytest.mark.django_db

URL = "/api/v1/status/"


@pytest.fixture(autouse=True)
def fresh() -> Iterator[None]:
    caches["local"].delete(status.CACHE_KEY)
    yield
    caches["local"].delete(status.CACHE_KEY)


def test_everything_working(client: Client) -> None:
    response = client.get(URL)
    assert response.status_code == 200
    body = response.json()
    assert body["database"] == "working"
    assert body["payments"] == "working"
    assert body["checked_at"]
    assert "no-cache" in response["Cache-Control"]  # each visitor gets the latest answer


def test_checked_at_most_once_a_minute(client: Client) -> None:
    first = client.get(URL).json()
    with CaptureQueriesContext(connection) as queries:
        again = client.get(URL).json()
    assert again == first
    assert len(queries) == 0  # the database isn't woken again


def test_payments_down(client: Client) -> None:
    fake_provider().down = True
    assert client.get(URL).json()["payments"] == "down"


@override_settings(PAYMENT_PROVIDER="stripe", STRIPE_SECRET_KEY="")
def test_payments_not_set_up(client: Client) -> None:
    assert client.get(URL).json()["payments"] == "not_set_up"


def test_database_down(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("no database")

    monkeypatch.setattr(connection, "cursor", refuse)
    assert status.current()["database"] == "down"


@pytest.mark.parametrize(
    ("answer", "reachable"),
    [
        (200, True),
        (403, True),  # a key without that permission: Stripe still heard us
        (401, False),  # the key is refused
        (500, False),  # Stripe's own failure
    ],
)
def test_stripe_reachability(answer: int, reachable: bool) -> None:
    body = {"object": "list", "data": []} if answer == 200 else {"error": {"type": "api_error"}}
    http = RecordingHTTPClient(body, status=answer)
    provider = StripeProvider(secret_key="sk_test_x", webhook_secret="", http_client=http)  # noqa: S106
    assert provider.is_reachable() is reachable
    assert len(http.calls) == 1  # never retried: the status page answers fast
    assert http.calls[0]["url"].endswith("/v1/payment_intents?limit=1")

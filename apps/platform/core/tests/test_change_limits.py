"""Build E80: rate limits on what a signed-in person changes (core/throttles.py)."""

from typing import Any

import pytest
from django.test import Client
from rest_framework.throttling import ScopedRateThrottle

from apps.platform.core.tests.test_access_everywhere import _walk
from apps.platform.core.throttles import ChangeRateThrottle
from apps.users.addresses.tests.helpers import make_user

pytestmark = pytest.mark.django_db
ADDRESSES = "/api/v1/me/addresses/"
BODY = {
    "recipient_name": "Ada Obi",
    "line1": "1 Main St",
    "city": "Chicago",
    "region": "IL",
    "postal_code": "60601",
    "country": "US",
}


@pytest.fixture
def tight(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        ScopedRateThrottle,
        "THROTTLE_RATES",
        {**ScopedRateThrottle.THROTTLE_RATES, "addresses": "2/min"},
    )


def add(client: Client) -> Any:
    return client.post(ADDRESSES, BODY, content_type="application/json")


@pytest.mark.usefixtures("tight")
def test_a_third_change_in_a_minute_is_refused(client: Client) -> None:
    client.force_login(make_user("ada@example.com"))
    assert [add(client).status_code for _ in range(2)] == [201, 201]
    refused = add(client)
    assert refused.status_code == 429
    assert refused.json()["code"] == "throttled"
    assert refused.headers["Retry-After"]


@pytest.mark.usefixtures("tight")
def test_reading_is_never_counted(client: Client) -> None:
    client.force_login(make_user("ada@example.com"))
    for _ in range(5):
        assert client.get(ADDRESSES).status_code == 200
    assert [add(client).status_code for _ in range(2)] == [201, 201]


@pytest.mark.usefixtures("tight")
def test_each_person_has_their_own_count(client: Client) -> None:
    client.force_login(make_user("ada@example.com"))
    add(client), add(client)
    assert add(client).status_code == 429
    client.force_login(make_user("eve@example.com"))
    assert add(client).status_code == 201


def test_the_limited_actions() -> None:
    scopes = {
        view.__name__: getattr(view, ChangeRateThrottle.scope_attr)
        for _, view in _walk()
        if getattr(view, ChangeRateThrottle.scope_attr, None)
    }
    assert scopes == {
        "MakeOfferView": "offers",
        "OfferSettingsView": "offers",
        "AcceptOfferView": "offers",
        "CounterOfferView": "offers",
        "DeclineOfferView": "offers",
        "WithdrawOfferView": "offers",
        "ConversationMessagesView": "messages",
        "OrderListView": "checkout",
        "SubmissionListView": "sell_start",
        "AddressListView": "addresses",
        "AddressDetailView": "addresses",
        "PhotoUploadView": "sell_photos",
    }

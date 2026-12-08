"""``GET /api/v1/delivery-choices/`` (build E37): what checkout accepts now, so the
web app never shows a choice checkout would refuse with 422."""

from typing import Any

import pytest
from django.test import Client, override_settings

from apps.shop.orders.tests.helpers import buyer

pytestmark = pytest.mark.django_db

URL = "/api/v1/delivery-choices/"
VAULT = {
    "line1": "100 N Michigan Ave",
    "line2": "Suite 400",
    "city": "Chicago",
    "region": "IL",
    "postal_code": "60601",
    "country": "US",
}


def answer(client: Client) -> Any:
    response = client.get(URL)
    assert response.status_code == 200
    return response.json()


def test_today_only_her_own_courier_is_offered(client: Client) -> None:
    body = answer(client)

    assert body == {
        "choices": [
            {
                "code": "buyer_courier",
                "name": "Send your own courier",
                "detail": "Once you've paid, book a courier to collect it from our Illinois "
                "vault. We check their name and ID before we hand it over.",
                "needs_address": True,
            }
        ],
        "collect_in_person_at": None,
    }


@override_settings(
    DELIVERY_CHOICES_OFFERED=["buyer_courier", "collect_in_person"], VAULT_ADDRESS=VAULT
)
def test_collecting_in_person_names_only_the_city(client: Client) -> None:
    body = answer(client)

    assert [choice["code"] for choice in body["choices"]] == ["buyer_courier", "collect_in_person"]
    collect = body["choices"][1]
    assert collect["name"] == "Collect in person" and collect["needs_address"] is False
    assert body["collect_in_person_at"] == {"city": "Chicago", "region": "IL"}
    # The street address is for her order, once paid; never for everyone.
    text = str(body)
    assert "Michigan" not in text and "60601" not in text and "Suite" not in text


@override_settings(DELIVERY_CHOICES_OFFERED=["keep_in_vault", "buyer_courier"])
def test_the_settings_order_is_kept(client: Client) -> None:
    body = answer(client)

    assert [choice["code"] for choice in body["choices"]] == ["keep_in_vault", "buyer_courier"]
    assert body["choices"][0]["needs_address"] is False
    assert body["collect_in_person_at"] is None


@override_settings(DELIVERY_CHOICES_OFFERED=["buyer_courier", "partner_delivery"])
def test_a_code_checkout_does_not_know_is_never_listed(client: Client) -> None:
    assert [c["code"] for c in answer(client)["choices"]] == ["buyer_courier"]


def test_it_is_the_same_signed_in(client: Client) -> None:
    signed_out = answer(client)
    client.force_login(buyer())

    assert answer(client) == signed_out


def test_it_only_reads(client: Client) -> None:
    for method in (client.post, client.put, client.patch, client.delete):
        assert method(URL).status_code == 405


@override_settings(DELIVERY_CHOICES_OFFERED=["buyer_courier", "collect_in_person"])
def test_every_listed_choice_is_one_checkout_accepts(client: Client) -> None:
    """The list and checkout read the same setting, so they cannot disagree."""
    from django.conf import settings

    listed = [choice["code"] for choice in answer(client)["choices"]]

    assert listed == list(settings.DELIVERY_CHOICES_OFFERED)


def test_it_is_in_the_api_description(client: Client) -> None:
    schema = client.get("/api/v1/schema/", HTTP_ACCEPT="application/json").json()

    operation = schema["paths"][URL]["get"]
    assert operation["operationId"] == "delivery_choices_list"
    assert set(schema["components"]["schemas"]["DeliveryChoice"]["properties"]) == {
        "code",
        "name",
        "detail",
        "needs_address",
    }

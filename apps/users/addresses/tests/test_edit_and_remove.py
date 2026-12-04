"""Changing and removing a saved address (build E33)."""

from typing import Any

import pytest
from django.test import Client

from apps.shop.orders.tests.helpers import address_of, buyer, place_order
from apps.users.addresses.models import Address
from apps.users.addresses.tests.helpers import make_address, make_user

pytestmark = pytest.mark.django_db

URL = "/api/v1/me/addresses/{}/"


def patch(client: Client, address: Address, body: dict[str, Any]) -> Any:
    return client.patch(URL.format(address.pk), body, content_type="application/json")


def test_she_changes_only_what_she_sends(client: Client) -> None:
    ada = make_user()
    home = make_address(ada, label="Home")
    client.force_login(ada)

    response = patch(client, home, {"line1": "14 Admiralty Way", "country": "ng"})

    assert response.status_code == 200
    assert response.json()["line1"] == "14 Admiralty Way"
    home.refresh_from_db()
    assert (home.line1, home.city, home.label, home.country) == (
        "14 Admiralty Way",
        "Lagos",
        "Home",
        "NG",
    )


def test_a_bad_value_is_refused_with_its_field(client: Client) -> None:
    ada = make_user()
    home = make_address(ada)
    client.force_login(ada)

    response = patch(client, home, {"country": "Nigeria"})

    assert response.status_code == 400  # a field error, as when adding one
    assert {e["field"] for e in response.json()["errors"]} == {"country"}


def test_making_one_the_default_moves_it(client: Client) -> None:
    ada = make_user()
    home = make_address(ada)
    office = make_address(ada, label="Office")
    client.force_login(ada)

    assert patch(client, office, {"is_default": True}).status_code == 200

    home.refresh_from_db()
    office.refresh_from_db()
    assert (home.is_default, office.is_default) == (False, True)


def test_the_default_cannot_simply_be_switched_off(client: Client) -> None:
    ada = make_user()
    home = make_address(ada)
    client.force_login(ada)

    response = patch(client, home, {"is_default": False})

    assert response.status_code == 422
    assert response.json()["code"] == "default_address_needed"


def test_removing_the_default_passes_it_to_her_newest_other(client: Client) -> None:
    ada = make_user()
    home = make_address(ada)
    make_address(ada, label="Office")
    newest = make_address(ada, label="Mum")
    client.force_login(ada)

    response = client.delete(URL.format(home.pk))

    assert response.status_code == 204
    assert not Address.objects.filter(pk=home.pk).exists()
    newest.refresh_from_db()
    assert newest.is_default
    assert Address.objects.filter(user=ada, is_default=True).count() == 1


def test_removing_her_only_address_leaves_none(client: Client) -> None:
    ada = make_user()
    home = make_address(ada)
    client.force_login(ada)

    assert client.delete(URL.format(home.pk)).status_code == 204
    assert not Address.objects.filter(user=ada).exists()


def test_someone_elses_address_is_not_found(client: Client) -> None:
    other = make_address(make_user("bea@example.com"))
    client.force_login(make_user())

    assert client.get(URL.format(other.pk)).status_code == 404
    assert patch(client, other, {"city": "Abuja"}).status_code == 404
    assert client.delete(URL.format(other.pk)).status_code == 404
    other.refresh_from_db()
    assert other.city == "Lagos"


def test_past_orders_keep_their_copy(client: Client) -> None:
    ada = buyer()
    home = address_of(ada)
    order, _ = place_order(ada, shipping_address=home)
    client.force_login(ada)

    patch(client, home, {"line1": "1 New Street"})
    client.delete(URL.format(home.pk))

    order.refresh_from_db()
    assert "12 Admiralty Way" in (order.shipping_address or "")


def test_sign_in_is_needed(client: Client) -> None:
    home = make_address(make_user())

    assert client.delete(URL.format(home.pk)).status_code in (401, 403)

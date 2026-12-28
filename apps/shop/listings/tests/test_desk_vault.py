"""Her pieces kept in the vault and not for sale, on the selling desk (build E76)."""

from typing import Any

import pytest
from django.test import Client, override_settings

from apps.inventory.pieces.models import Piece
from apps.shop.listings.models import Listing
from apps.shop.listings.tests.helpers import make_live_listing, ready_piece
from apps.shop.orders import services as orders
from apps.shop.orders.tests.helpers import address_of, stripe_says
from apps.users.accounts.models import User
from apps.users.addresses.tests.helpers import make_user

pytestmark = pytest.mark.django_db
URL = "/api/v1/sell/vault-pieces/"
DESK = "/api/v1/sell/desk/"


def hers(owner: User, shelf: str = "14-B") -> Piece:
    piece = ready_piece()
    Piece.objects.filter(pk=piece.pk).update(current_owner=owner, vault_shelf=shelf)
    piece.refresh_from_db()
    return piece


def test_her_pieces_in_the_vault_and_not_for_sale(client: Client) -> None:
    amara = make_user("amara@example.com")
    piece = hers(amara)
    client.force_login(amara)

    answer = client.get(URL).json()

    (row,) = answer["results"]
    assert row["piece"]["id"] == str(piece.pk)
    assert row["piece"]["title"] == piece.title
    assert row["where"] == "Vault 1 · shelf 14-B"
    assert client.get(DESK).json()["in_vault"] == 1


def test_a_piece_on_sale_is_on_the_desk_already(client: Client) -> None:
    amara = make_user("amara@example.com")
    listing = make_live_listing(hers(amara))
    Listing.objects.filter(pk=listing.pk).update(seller=amara)
    client.force_login(amara)

    assert client.get(URL).json()["results"] == []
    assert client.get(DESK).json()["in_vault"] == 0


def test_a_piece_with_her_seller_or_on_its_way_is_not_in_the_vault(client: Client) -> None:
    amara = make_user("amara@example.com")
    for status in ("with_owner", "in_transit"):
        Piece.objects.filter(pk=hers(amara).pk).update(custody_status=status)
    client.force_login(amara)

    assert client.get(URL).json()["results"] == []


@override_settings(DELIVERY_CHOICES_OFFERED=["buyer_courier", "keep_in_vault"])
def test_a_piece_she_just_bought_waits_for_her_courier_not_on_the_desk(client: Client) -> None:
    amara = make_user("amara@example.com")
    bought, _ = orders.create_order(
        amara,
        [make_live_listing(ready_piece())],
        delivery_choice="buyer_courier",
        shipping_address=address_of(amara),
    )
    stripe_says(bought, "succeeded")
    kept, _ = orders.create_order(
        amara, [make_live_listing(ready_piece())], delivery_choice="keep_in_vault"
    )
    stripe_says(kept, "succeeded")
    client.force_login(amara)

    rows = client.get(URL).json()["results"]

    assert [row["piece"]["id"] for row in rows] == [str(kept.items.get().piece_id)]


def test_never_anyone_elses(client: Client) -> None:
    hers(make_user("amara@example.com"))
    client.force_login(make_user("bo@example.com"))

    assert client.get(URL).json()["results"] == []


def test_members_only(client: Client) -> None:
    assert client.get(URL).status_code in (401, 403)


def test_in_a_fixed_number_of_queries(client: Client, django_assert_max_num_queries: Any) -> None:
    amara = make_user("amara@example.com")
    for shelf in ("1-A", "1-B", "1-C"):
        hers(amara, shelf)
    client.force_login(amara)

    with django_assert_max_num_queries(12):
        assert len(client.get(URL).json()["results"]) == 3

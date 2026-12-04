"""My pieces (build E33): what My Vault lists instead of made-up holdings."""

from datetime import timedelta
from typing import Any

import pytest
from django.test import Client, TestCase
from django.utils import timezone

from apps.money.payments.providers import fake_provider
from apps.shop.orders import courier, refunds
from apps.shop.orders.tests.helpers import buyer, live_listing, place_order, stripe_says
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import make_staff

pytestmark = pytest.mark.django_db

URL = "/api/v1/me/pieces/"


def bought(who: Any, bag: int = 1) -> Any:
    order, _ = place_order(who, bag=[live_listing() for _ in range(bag)])
    stripe_says(order, "succeeded")
    order.refresh_from_db()
    return order


def test_she_sees_what_she_bought_and_where_it_is(client: Client, settings: Any) -> None:
    settings.VAULT_NAME = "Vault 1"
    ada = buyer()
    order = bought(ada)
    piece = order.items.get().piece
    piece.vault_shelf = "14-B"
    piece.save(update_fields=["vault_shelf"])
    client.force_login(ada)

    rows = client.get(URL).json()["results"]

    assert len(rows) == 1
    row = rows[0]
    assert row["order_number"] == order.order_number
    assert row["piece"]["title"] == piece.title
    assert row["price"] == {"amount": 1_250_000, "currency": "USD"}
    assert row["where"] == "in_vault"
    assert row["where_label"] == "In Vault 1 · shelf 14-B, kept for you"
    assert row["next_step"] == "book_courier"


def test_after_booking_and_the_hand_over(client: Client) -> None:
    ada = buyer()
    order = bought(ada)
    courier.book(order, by=ada, carrier="DHL", collection_at=timezone.now() + timedelta(days=1))
    client.force_login(ada)
    assert client.get(URL).json()["results"][0]["next_step"] == "courier_booked"

    courier.hand_over(
        order,
        by=make_staff("in@samwab.com"),
        agent_name="Tunde",
        seal_number="S1",
        tracking_number="JD1",
    )

    row = client.get(URL).json()["results"][0]
    assert (row["where"], row["where_label"], row["next_step"]) == (
        "with_courier",
        "With your courier",
        "none",
    )


def test_unpaid_and_refunded_pieces_are_not_hers(client: Client) -> None:
    ada = buyer()
    place_order(ada)  # never paid
    order = bought(ada, bag=2)
    gone, kept = order.items.order_by("position")
    with TestCase.captureOnCommitCallbacks(execute=True):
        refunds.refund_order(
            order,
            by=make_staff("fin@samwab.com", roles.FINANCE),
            scope="pieces",
            item_ids=[str(gone.pk)],
            reason="damaged",
        )
    client.force_login(ada)

    rows = client.get(URL).json()["results"]

    assert [row["listing_id"] for row in rows] == [str(kept.listing_id)]


def test_a_failed_refund_leaves_the_piece_hers(client: Client) -> None:
    ada = buyer()
    order = bought(ada)
    fake_provider().refund_status_next = "failed"
    refunds.refund_order(
        order, by=make_staff("fin@samwab.com", roles.FINANCE), scope="whole", reason="damaged"
    )
    client.force_login(ada)

    assert len(client.get(URL).json()["results"]) == 1


def test_nobody_sees_anyone_elses(client: Client) -> None:
    bought(buyer())
    client.force_login(buyer("bea@example.com"))

    assert client.get(URL).json()["results"] == []


def test_sign_in_is_needed(client: Client) -> None:
    assert client.get(URL).status_code in (401, 403)

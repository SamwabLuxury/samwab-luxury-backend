"""Handing an order to the buyer's courier in the admin (build E31).

Intake staff open Orders, tick the order and choose "Hand to the courier…"; a page
shows the buyer's booking and asks for the agent's name, the seal number, the
tracking number (if the buyer gave none), a note and a link to the hand-over video.
"""

from datetime import timedelta
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.shop.orders import courier
from apps.shop.orders.models import Order, Shipment
from apps.shop.orders.tests.helpers import buyer, place_order, stripe_says
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db

LIST = "/admin/orders/order/"
ACTION = "hand_over"


def paid_and_booked(email: str = "ada@example.com", **fields: Any) -> Order:
    order, _ = place_order(buyer(email))
    stripe_says(order, "succeeded")
    order.refresh_from_db()
    values = {
        "carrier": "DHL Express",
        "tracking_number": "1234567890",
        "collection_at": timezone.now() + timedelta(days=1),
        "agent_name": "Tunde Bakare",
        **fields,
    }
    courier.book(order, by=order.buyer, **values)
    return order


def intake(client: Client) -> Any:
    person = make_staff("intake@samwab.com", "intake_staff")
    admin_login(client, person)
    return person


def choose(client: Client, *orders: Order) -> Any:
    return client.post(LIST, {"action": ACTION, "_selected_action": [str(o.pk) for o in orders]})


def submit(client: Client, order: Order, **fields: str) -> Any:
    form = {
        "action": ACTION,
        "_selected_action": [str(order.pk)],
        "run": "yes",
        "agent_name": "Tunde Bakare",
        "seal_number": "S-0042",
        "tracking_number": "",
        "note": "",
        "video_url": "",
        **fields,
    }
    return client.post(LIST, form, follow=True)


def test_intake_staff_see_the_orders_and_the_action(client: Client) -> None:
    paid_and_booked()
    intake(client)

    page = client.get(LIST).content.decode()

    assert "Hand to the courier" in page


def test_the_page_shows_the_buyers_booking(client: Client) -> None:
    order = paid_and_booked()
    intake(client)

    page = choose(client, order).content.decode()

    assert order.order_number in page
    assert "DHL Express" in page
    assert "1234567890" in page
    assert "Tunde Bakare" in page
    assert 'name="seal_number"' in page


def test_submitting_hands_the_order_over(client: Client) -> None:
    order = paid_and_booked()
    intake(client)

    page = submit(client, order, note="Sealed in front of the agent.").content.decode()

    order.refresh_from_db()
    assert order.status == "shipped"
    assert f"{order.order_number}: handed to DHL Express" in page
    assert Shipment.objects.get(order=order).handover_note == "Sealed in front of the agent."


def test_a_refusal_is_shown_in_plain_words_and_nothing_changes(client: Client) -> None:
    order = paid_and_booked()
    intake(client)

    page = submit(client, order, agent_name="Someone Else").content.decode()

    order.refresh_from_db()
    assert order.status == "paid"
    assert "doesn’t match" in page or "doesn&#x27;t match" in page or "doesn't match" in page


def test_a_bad_video_link_is_refused(client: Client) -> None:
    order = paid_and_booked()
    intake(client)

    page = submit(client, order, video_url="not a link").content.decode()

    order.refresh_from_db()
    assert order.status == "paid"
    assert "full web address" in page


def test_one_order_at_a_time(client: Client) -> None:
    first = paid_and_booked("ada@example.com")
    second = paid_and_booked("bea@example.com")
    intake(client)

    page = client.post(
        LIST, {"action": ACTION, "_selected_action": [str(first.pk), str(second.pk)]}, follow=True
    ).content.decode()

    assert "one order at a time" in page
    first.refresh_from_db()
    assert first.status == "paid"


def test_staff_without_the_hand_over_permission_do_not_get_the_action(client: Client) -> None:
    order = paid_and_booked()
    admin_login(client, make_staff("support@samwab.com", "support"))

    page = client.get(LIST).content.decode()
    choose(client, order)

    assert "Hand to the courier" not in page
    order.refresh_from_db()
    assert order.status == "paid"


def test_the_order_page_shows_the_courier(client: Client) -> None:
    order = paid_and_booked()
    courier.hand_over(
        order, by=make_staff("x@samwab.com"), agent_name="Tunde Bakare", seal_number="S-9"
    )
    intake(client)

    page = client.get(f"{LIST}{order.pk}/change/").content.decode()

    assert "Courier" in page
    assert "DHL Express" in page
    assert "S-9" in page


def test_the_home_page_counts_orders_waiting_for_their_courier(client: Client) -> None:
    paid_and_booked()
    intake(client)

    page = client.get("/admin/").content.decode()

    assert "Orders waiting for their courier" in page

"""The Order confirmed page as on Figma (build E29).

Figma's Order confirmed page and receipt show "DELIVERING TO" with the address and the
sales tax line with its place and rate ("Sales tax · New York", "8.875%"). The order
answer gives the buyer both: ``delivering_to`` (the address as it was when she
ordered, without the phone) and ``tax_details`` (null when no tax was charged).
"""

from decimal import Decimal
from typing import Any

import pytest
from django.db import connection
from django.test import Client, override_settings

from apps.money.payments.providers import fake_provider
from apps.shop.orders.models import Order
from apps.shop.orders.tests.helpers import ORDERS, buyer, live_listing, only_item, place_order
from apps.users.addresses.tests.helpers import make_address

pytestmark = pytest.mark.django_db

TAX_ON = override_settings(SALES_TAX_ENABLED=True)


def chicago(who: Any, **fields: Any) -> Any:
    return make_address(
        who,
        recipient_name="Amara Bello",
        line1="233 S Wacker Dr",
        line2="Floor 12",
        city="Chicago",
        region="IL",
        postal_code="60606",
        country="US",
        phone="+13125550123",
        **fields,
    )


def as_buyer(client: Client, order: Order) -> dict[str, Any]:
    client.force_login(order.buyer)
    response = client.get(f"{ORDERS}{order.pk}/")
    assert response.status_code == 200, response.content
    return dict(response.json())


# ---------- Delivering to ----------


def test_the_buyer_sees_where_the_order_is_delivered(client: Client) -> None:
    ada = buyer()
    order, _ = place_order(ada, shipping_address=chicago(ada))

    assert as_buyer(client, order)["delivering_to"] == {
        "recipient_name": "Amara Bello",
        "line1": "233 S Wacker Dr",
        "line2": "Floor 12",
        "city": "Chicago",
        "region": "IL",
        "postal_code": "60606",
        "country": "US",
    }


def test_the_phone_number_is_not_in_the_answer(client: Client) -> None:
    ada = buyer()
    order, _ = place_order(ada, shipping_address=chicago(ada))

    assert "phone" not in as_buyer(client, order)["delivering_to"]
    assert "+13125550123" not in str(as_buyer(client, order))


def test_it_is_the_address_as_it_was_when_she_ordered(client: Client) -> None:
    ada = buyer()
    address = chicago(ada)
    order, _ = place_order(ada, shipping_address=address)
    address.line1 = "1 New Street"
    address.save()

    assert as_buyer(client, order)["delivering_to"]["line1"] == "233 S Wacker Dr"


def test_empty_parts_are_empty_text(client: Client) -> None:
    ada = buyer()
    order, _ = place_order(ada, shipping_address=make_address(ada))  # Lagos, no line 2

    assert as_buyer(client, order)["delivering_to"]["line2"] == ""


def test_the_copy_is_still_stored_encrypted() -> None:
    ada = buyer()
    order, _ = place_order(ada, shipping_address=chicago(ada))

    with connection.cursor() as cursor:
        cursor.execute("SELECT shipping_address_enc FROM orders WHERE id = %s", [order.pk.hex])
        row = cursor.fetchone()
        if row is None:  # PostgreSQL keeps UUIDs with dashes
            cursor.execute("SELECT shipping_address_enc FROM orders WHERE id = %s", [str(order.pk)])
            row = cursor.fetchone()
    assert row is not None
    assert "Wacker" not in row[0]
    assert row[0].startswith("gAAAAA")  # a Fernet token


def test_an_order_placed_before_this_build_answers_null(client: Client) -> None:
    """Older orders kept the address as plain lines that cannot be split back into
    fields reliably, so they say nothing rather than guess."""
    ada = buyer()
    order, _ = place_order(ada, shipping_address=make_address(ada))
    Order.objects.filter(pk=order.pk).update(
        shipping_address="Adaeze Obi\n12 Admiralty Way\nLagos\nLagos\n106104\nNG"
    )

    assert as_buyer(client, order)["delivering_to"] is None


def test_an_order_with_no_address_answers_null(client: Client) -> None:
    ada = buyer()
    order, _ = place_order(ada, shipping_address=make_address(ada))
    Order.objects.filter(pk=order.pk).update(shipping_address=None)

    assert as_buyer(client, order)["delivering_to"] is None


def test_a_seller_never_sees_the_buyers_address(client: Client) -> None:
    ada = buyer()
    order, _ = place_order(ada, shipping_address=chicago(ada))
    client.force_login(only_item(order).seller)

    [row] = client.get(ORDERS, {"role": "seller"}).json()["results"]

    assert "delivering_to" not in row
    assert "Wacker" not in str(row)


# ---------- The sales tax line ----------


@pytest.fixture
def illinois_rate() -> None:
    """Act as Stripe Tax with an Illinois registration: 10.25% in Chicago."""
    fake_provider().tax_bps = {"US-IL": 1025}


@TAX_ON
def test_the_tax_line_says_where_and_at_what_rate(client: Client, illinois_rate: None) -> None:
    ada = buyer()
    order, _ = place_order(ada, live_listing(ask_minor=1_450_000), shipping_address=chicago(ada))

    assert as_buyer(client, order)["tax_details"] == {
        "region": "US-IL",
        "place": "Illinois",
        "rate": "10.25",
    }


@TAX_ON
def test_the_place_and_rate_are_kept_on_the_order(illinois_rate: None) -> None:
    ada = buyer()
    order, _ = place_order(ada, live_listing(ask_minor=1_450_000), shipping_address=chicago(ada))

    order.refresh_from_db()
    assert order.tax_region == "US-IL"
    assert order.tax_rate == Decimal("10.25")


@TAX_ON
def test_the_checkout_answer_already_carries_the_tax_line(
    client: Client, illinois_rate: None
) -> None:
    ada = buyer()
    client.force_login(ada)
    from apps.shop.orders.tests.helpers import post_order

    response = post_order(
        client,
        {
            "listing_ids": [str(live_listing(ask_minor=1_450_000).pk)],
            "payment_option": "pay_in_full",
            "delivery_choice": "buyer_courier",
            "shipping_address_id": str(chicago(ada).pk),
        },
    )

    assert response.status_code == 201, response.content
    order = response.json()["order"]
    assert order["tax_details"]["place"] == "Illinois"
    assert order["delivering_to"]["city"] == "Chicago"


@TAX_ON
def test_no_tax_charged_means_no_tax_line(client: Client, illinois_rate: None) -> None:
    ada = buyer()
    new_york = make_address(ada, city="New York", region="NY", postal_code="10001", country="US")
    order, _ = place_order(ada, shipping_address=new_york)  # not registered there: 0

    assert order.tax_minor == 0
    assert as_buyer(client, order)["tax_details"] is None
    order.refresh_from_db()
    assert order.tax_region == ""
    assert order.tax_rate is None


def test_with_sales_tax_switched_off_there_is_no_tax_line(client: Client) -> None:
    ada = buyer()
    order, _ = place_order(ada, shipping_address=chicago(ada))

    assert as_buyer(client, order)["tax_details"] is None


@TAX_ON
def test_a_seller_does_not_see_the_tax_line(client: Client, illinois_rate: None) -> None:
    ada = buyer()
    order, _ = place_order(ada, shipping_address=chicago(ada))
    client.force_login(only_item(order).seller)

    [row] = client.get(ORDERS, {"role": "seller"}).json()["results"]

    assert "tax_details" not in row


# ---------- The admin order page ----------


@TAX_ON
def test_staff_see_where_and_at_what_rate_tax_was_charged(
    client: Client, illinois_rate: None
) -> None:
    from apps.shop.listings.tests.helpers import make_admin
    from apps.users.accounts.tests.helpers import admin_login

    ada = buyer()
    order, _ = place_order(ada, live_listing(ask_minor=1_450_000), shipping_address=chicago(ada))
    admin_login(client, make_admin())

    page = client.get(f"/admin/orders/order/{order.pk}/change/").content.decode()

    assert "Sales tax charged in" in page
    assert "Illinois (US-IL), 10.25%" in page


def test_the_admin_page_shows_a_dash_when_no_tax_was_charged(client: Client) -> None:
    from apps.shop.listings.tests.helpers import make_admin
    from apps.users.accounts.tests.helpers import admin_login

    ada = buyer()
    order, _ = place_order(ada, shipping_address=chicago(ada))
    admin_login(client, make_admin())

    page = client.get(f"/admin/orders/order/{order.pk}/change/").content.decode()

    assert "Sales tax charged in" in page
    assert "%" not in page.split("Sales tax charged in", 1)[1][:400]

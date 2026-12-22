"""Build E27: the whole bag is one order and one payment, as on the Figma checkout.

"YOUR ORDER · 2 PIECES", one sales tax line, "Due now $25,150", one Stripe payment;
the order confirmed page and email list every piece and say how it was paid
("Paid today · Visa").
"""

from typing import Any

import pytest
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.test import Client, override_settings

from apps.money.payments.models import Payment
from apps.money.payments.providers import fake_provider
from apps.shop.listings import services as listings
from apps.shop.listings.models import Listing
from apps.shop.listings.tests.helpers import make_admin, make_live_listing, ready_piece
from apps.shop.orders import services
from apps.shop.orders.exceptions import BagNotValidError, ListingUnavailableError
from apps.shop.orders.models import Order, OrderItem
from apps.shop.orders.tests.helpers import (
    ORDERS,
    address_of,
    buyer,
    live_listing,
    place_order,
    post_order,
    stripe_says,
)
from apps.users.accounts.tests.helpers import admin_login
from apps.users.addresses.tests.helpers import make_address, make_user

pytestmark = pytest.mark.django_db

KELLY = "Kelly 28, Gold Togo"
ROLEX = "Datejust 36, Jubilee"


def kelly() -> Listing:
    return live_listing(ask_minor=1_420_000)


def datejust() -> Listing:
    return make_live_listing(ready_piece(title=ROLEX), ask_minor=890_000)


def checkout(client: Client, bag: list[Listing], key: str = "bag-1", **fields: Any) -> Any:
    who = buyer()
    address = who.addresses.first() or make_address(who)
    return post_order(
        client,
        {
            "listing_ids": [str(listing.pk) for listing in bag],
            "payment_option": "pay_in_full",
            "delivery_choice": "buyer_courier",
            "shipping_address_id": str(address.pk),
            **fields,
        },
        key=key,
    )


@pytest.fixture
def ada(client: Client) -> Client:
    client.force_login(buyer())
    return client


# ---------- one order, one payment ----------


def test_two_pieces_are_one_order_with_one_payment_for_both(ada: Client) -> None:
    bag = [kelly(), datejust()]

    response = checkout(ada, bag)

    assert response.status_code == 201, response.content
    order, payment = response.json()["order"], response.json()["payment"]
    assert order["piece_count"] == 2
    assert [item["piece"]["title"] for item in order["items"]] == [KELLY, ROLEX]
    assert [item["position"] for item in order["items"]] == [1, 2]
    assert [item["price"]["amount"] for item in order["items"]] == [1_420_000, 890_000]
    assert order["subtotal"] == {"amount": 2_310_000, "currency": "USD"}
    assert order["total"] == order["amount_due"] == {"amount": 2_310_000, "currency": "USD"}
    assert payment["amount"] == {"amount": 2_310_000, "currency": "USD"}
    assert Order.objects.count() == 1
    assert Payment.objects.count() == 1
    assert OrderItem.objects.count() == 2


def test_the_bag_keeps_the_buyers_order_of_pieces(ada: Client) -> None:
    first, second = kelly(), datejust()

    order = checkout(ada, [second, first]).json()["order"]

    assert [item["piece"]["title"] for item in order["items"]] == [ROLEX, KELLY]


def test_every_piece_in_the_bag_is_held_while_she_pays(ada: Client, client: Client) -> None:
    bag = [kelly(), datejust()]
    checkout(ada, bag)

    for listing in bag:
        shown = Client().get(f"/api/v1/listings/{listing.pk}/").json()
        assert shown["reserved_until"]  # browse shows it held by a checkout


def test_sales_tax_is_one_line_for_the_whole_bag() -> None:
    fake_provider().tax_bps = {"US-NY": 888}
    ada = buyer()
    new_york = make_address(
        ada,
        line1="88 Hudson Street",
        city="New York",
        region="NY",
        postal_code="10013",
        country="US",
    )

    with override_settings(SALES_TAX_ENABLED=True, SALES_TAX_CODE="txcd_99999999"):
        order, _ = place_order(ada, bag=[kelly(), datejust()], shipping_address=new_york)

    assert order.subtotal_minor == 2_310_000
    assert order.tax_minor == 205_128  # 8.88% of $23,100, worked out once
    assert order.total_minor == 2_515_128
    [calculation] = fake_provider().calculations.values()
    assert calculation["amount"].amount_minor == 2_310_000
    assert order.payments.get().amount_minor == 2_515_128


# ---------- a piece that cannot be bought ----------


def test_one_sold_piece_refuses_the_bag_and_names_it(ada: Client) -> None:
    sold, free = datejust(), kelly()
    place_order(buyer("chidi@example.com"), sold)

    response = checkout(ada, [free, sold])

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "listing_unavailable"
    assert ROLEX in body["detail"]
    assert "Remove it from your bag" in body["detail"]
    assert Order.objects.filter(buyer__email="ada@example.com").count() == 0
    assert Payment.objects.count() == 1  # only Chidi's
    # Nothing was held: someone else can buy the free piece straight away.
    other, _ = place_order(buyer("bola@example.com"), free)
    assert other.items.get().listing == free


def test_a_piece_twice_is_refused(ada: Client) -> None:
    listing = kelly()

    response = checkout(ada, [listing, listing])

    assert response.status_code == 400
    assert not Order.objects.exists()


def test_an_empty_bag_or_more_than_ten_pieces_is_refused(ada: Client) -> None:
    assert checkout(ada, [], key="none").status_code == 400
    eleven = [live_listing() for _ in range(11)]
    assert checkout(ada, eleven, key="eleven").status_code == 400
    assert not Order.objects.exists()


def test_the_service_checks_the_bag_too() -> None:
    listing = kelly()

    for bag in ([], [listing, listing], [listing] * 11):
        with pytest.raises(BagNotValidError):
            place_order(buyer(), bag=bag)

    assert not Order.objects.exists()
    assert "no more than 10 pieces" in BagNotValidError.message


def test_ten_pieces_is_fine() -> None:
    order, _ = place_order(buyer(), bag=[live_listing() for _ in range(10)])

    assert order.items.count() == 10


def test_the_database_lets_one_open_order_hold_a_piece() -> None:
    listing = kelly()
    order, _ = place_order(buyer(), listing)
    second, _ = place_order(buyer("chidi@example.com"), kelly())
    item = second.items.get()

    item.listing = listing
    with pytest.raises(IntegrityError), transaction.atomic():
        item.save()
    assert order.items.get().holds_listing


# ---------- paying ----------


def test_one_payment_sells_every_piece_and_says_how_it_was_paid(ada: Client) -> None:
    bag = [kelly(), datejust()]
    order_id = checkout(ada, bag).json()["order"]["id"]
    order = Order.objects.get(pk=order_id)

    stripe_says(order, "succeeded")

    shown = ada.get(f"{ORDERS}{order_id}/").json()
    assert shown["status"] == "paid"
    assert shown["paid_with"] == "Visa"
    assert shown["amount_due"]["amount"] == 0
    assert {listing.status for listing in Listing.objects.filter(pk__in=[b.pk for b in bag])} == {
        "sold"
    }


def test_the_confirmation_email_lists_every_piece_once(
    django_capture_on_commit_callbacks: Any,
) -> None:
    order, _ = place_order(buyer(), bag=[kelly(), datejust()])

    with django_capture_on_commit_callbacks(execute=True):
        stripe_says(order, "succeeded", paid_with="Apple Pay")

    [message] = mail.outbox
    assert KELLY in message.body and ROLEX in message.body
    assert "$14,200" in message.body and "$8,900" in message.body
    assert "Paid today · Apple Pay: $23,100" in message.body
    assert "Your pieces are waiting in the vault" in message.body  # wording since E32b
    assert isinstance(message, EmailMultiAlternatives)
    html = str(message.alternatives[0][0])
    assert KELLY in html and ROLEX in html and "Paid today · Apple Pay" in html


def test_a_one_piece_order_still_reads_naturally(django_capture_on_commit_callbacks: Any) -> None:
    order, _ = place_order(buyer(), kelly())

    with django_capture_on_commit_callbacks(execute=True):
        stripe_says(order, "succeeded")

    assert "Your piece is waiting in the vault" in mail.outbox[0].body  # wording since E32b
    assert "Paid today · Visa" in mail.outbox[0].body


def test_if_one_piece_was_withdrawn_before_the_money_came_all_is_refunded() -> None:
    first, second = kelly(), datejust()
    order, _ = place_order(buyer(), bag=[first, second])
    # The hold ran out and staff withdrew one piece; then the payment arrived anyway.
    Order.objects.filter(pk=order.pk).update(hold_until=order.created_at)
    services.expire_stale_orders()
    listings.withdraw_listing(second, by=make_admin())
    Order.objects.filter(pk=order.pk).update(status="pending_payment")
    OrderItem.objects.filter(order=order).update(holds_listing=True)

    stripe_says(order, "succeeded")

    order.refresh_from_db()
    assert order.status == "refunded"
    first.refresh_from_db()
    assert first.status == "live"  # never sold on its own
    assert order.payments.get().refunds.count() == 1
    assert not mail.outbox


# ---------- leaving checkout ----------


def test_cancelling_frees_every_piece(ada: Client) -> None:
    bag = [kelly(), datejust()]
    order_id = checkout(ada, bag).json()["order"]["id"]

    assert ada.post(f"{ORDERS}{order_id}/cancel/").status_code == 200

    assert not OrderItem.objects.filter(holds_listing=True).exists()
    again, _ = place_order(buyer("chidi@example.com"), bag=bag)
    assert again.items.count() == 2


def test_an_expired_bag_lets_the_next_buyer_have_any_of_its_pieces() -> None:
    first, second = kelly(), datejust()
    order, _ = place_order(buyer(), bag=[first, second])
    Order.objects.filter(pk=order.pk).update(hold_until=order.created_at)

    other, _ = place_order(buyer("chidi@example.com"), second)

    order.refresh_from_db()
    assert order.status == "cancelled"
    assert other.items.get().listing == second


def test_staff_cannot_withdraw_a_piece_held_in_a_bag() -> None:
    first, second = kelly(), datejust()
    place_order(buyer(), bag=[first, second])

    with pytest.raises(Exception, match="paying for this piece") as caught:
        listings.withdraw_listing(second, by=make_admin())

    assert getattr(caught.value, "code", "") == "listing_held"


# ---------- who sees what ----------


def test_a_seller_sees_only_her_own_pieces_of_a_shared_order(client: Client) -> None:
    order, _ = place_order(buyer(), bag=[kelly(), datejust()])
    consignor = make_user("consignor@example.com")
    OrderItem.objects.filter(order=order, position=2).update(seller=consignor)
    client.force_login(consignor)

    [row] = client.get(ORDERS, {"role": "seller"}).json()["results"]

    assert row["piece_count"] == 1
    [item] = row["items"]
    assert item["piece"]["title"] == ROLEX
    assert item["seller_share"] == {"amount": 890_000, "currency": "USD"}
    assert "total" not in row and "acquisition_source" not in row
    assert client.get(f"{ORDERS}{order.pk}/").json()["piece_count"] == 1


def test_the_buyer_does_not_see_the_sellers_share(ada: Client) -> None:
    order = checkout(ada, [kelly()]).json()["order"]

    assert "seller_share" not in order["items"][0]
    assert "commission" not in order["items"][0]


def test_how_did_you_hear_about_us_takes_the_screens_answers(ada: Client) -> None:
    for key, answer in enumerate(("tiktok", "ebay", "whatnot", "friend")):
        response = checkout(ada, [kelly()], key=f"heard-{key}", acquisition_source=answer)
        assert response.status_code == 201, response.content
        assert response.json()["order"]["acquisition_source"] == answer

    refused = checkout(ada, [kelly()], key="heard-x", acquisition_source="social")
    assert refused.status_code == 400


def test_the_admin_order_page_lists_the_pieces(client: Client) -> None:
    order, _ = place_order(buyer(), bag=[kelly(), datejust()], shipping_address=None)
    admin_login(client, make_admin())
    superuser_client = client

    listed = superuser_client.get("/admin/orders/order/").content.decode()
    page = superuser_client.get(f"/admin/orders/order/{order.pk}/change/").content.decode()

    assert f"{KELLY}, {ROLEX}" in listed
    assert KELLY in page and ROLEX in page and "$14,200" in page


def test_a_listing_error_for_one_piece_is_plain_words() -> None:
    sold = datejust()
    place_order(buyer("chidi@example.com"), sold)

    with pytest.raises(ListingUnavailableError) as refused:
        place_order(buyer(), bag=[kelly(), sold])

    # E68: held by another buyer's checkout (unpaid), so it may come back.
    assert str(refused.value) == (
        f"Someone is paying for {ROLEX} right now. If they don't finish within 10 minutes, "
        "it goes back on sale and you can buy it. Remove it from your bag to pay for the rest now."
    )


def test_a_sold_piece_says_so() -> None:
    from apps.shop.listings.enums import ListingStatus
    from apps.shop.listings.models import Listing

    sold = datejust()
    Listing.objects.filter(pk=sold.pk).update(status=ListingStatus.SOLD)

    with pytest.raises(ListingUnavailableError) as refused:
        place_order(buyer(), bag=[kelly(), Listing.objects.get(pk=sold.pk)])

    assert str(refused.value).startswith(f"Sorry, {ROLEX} isn't available any more.")


def test_address_helper_still_works_for_one_piece() -> None:
    ada = buyer()
    order, _ = place_order(ada, kelly(), shipping_address=address_of(ada))

    assert order.shipping_address


def test_one_order_is_paid_in_one_currency() -> None:
    dollars, naira = kelly(), datejust()
    Listing.objects.filter(pk=naira.pk).update(currency="NGN")

    with pytest.raises(BagNotValidError):
        place_order(buyer(), bag=[dollars, naira])

    assert not Order.objects.exists()

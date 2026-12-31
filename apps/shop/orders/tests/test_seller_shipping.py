"""A seller's sold bag, sent by the seller (build E75): checkout, the deadline, "Ship it",
the emails, the automatic refund when it isn't sent, and what the buyer sees."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from django.core import mail
from django.test import Client, override_settings
from django.utils import timezone

from apps.inventory.pieces.models import Piece
from apps.money.payments.providers import fake_provider
from apps.shop.listings.models import Listing
from apps.shop.listings.tests.helpers import make_live_listing, ready_piece
from apps.shop.orders import seller_shipping, services
from apps.shop.orders.enums import OrderStatus, RefundReason
from apps.shop.orders.exceptions import (
    CarrierInvalidError,
    DeliveryChoiceNotAvailableError,
    NothingToSendError,
    NotYoursToSendError,
    SellerPieceOnItsOwnError,
    TrackingNumberInvalidError,
)
from apps.shop.orders.models import Order
from apps.shop.orders.tests.helpers import address_of, buyer, live_listing, stripe_says
from apps.users.accounts.models import User
from apps.users.addresses.tests.helpers import make_user

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("_open")]
SALES = "/api/v1/sell/sales/"


@pytest.fixture
def _open(settings: Any) -> None:
    settings.SELLER_HELD_SALES_OPEN = True
    settings.DELIVERY_CHOICES_OFFERED = [*settings.DELIVERY_CHOICES_OFFERED, "seller_ships"]


def sellers_bag(seller: User | None = None) -> Listing:
    """A bag still at its seller's home, live in the shop (what going live makes)."""
    seller = seller or make_user("seller@example.com")
    listing = make_live_listing(ready_piece())
    Piece.objects.filter(pk=listing.piece_id).update(
        current_owner=seller, custody_status="with_owner", source="consigned"
    )
    Listing.objects.filter(pk=listing.pk).update(seller=seller, fulfilment="from_home")
    return Listing.objects.select_related("piece").get(pk=listing.pk)


def bought(listing: Listing | None = None, who: User | None = None) -> Order:
    """A paid order for a seller's bag, with the seller's emails sent."""
    listing = listing or sellers_bag()
    who = who or buyer()
    order, _ = services.create_order(
        who, [listing], delivery_choice="seller_ships", shipping_address=address_of(who)
    )
    stripe_says(order, "succeeded")
    order.refresh_from_db()
    return order


def seller_of(order: Order) -> User:
    return order.items.get().seller


# ---------- Checkout ----------


def test_a_seller_s_bag_is_bought_alone_and_sent_by_her() -> None:
    order = bought()

    assert order.status == OrderStatus.PAID
    assert order.delivery_choice == "seller_ships"
    assert order.ship_by is not None


def test_it_cannot_share_a_checkout_with_vault_pieces() -> None:
    with pytest.raises(SellerPieceOnItsOwnError) as raised:
        services.create_order(
            buyer(),
            [sellers_bag(), live_listing()],
            delivery_choice="seller_ships",
            shipping_address=address_of(buyer()),
        )
    assert "paid for on its own" in str(raised.value.message)
    assert not Order.objects.exists()


@pytest.mark.parametrize("choice", ["buyer_courier", "collect_in_person"])
def test_it_must_be_sent_by_the_seller(settings: Any, choice: str) -> None:
    settings.DELIVERY_CHOICES_OFFERED = ["buyer_courier", "collect_in_person", "seller_ships"]
    with pytest.raises(DeliveryChoiceNotAvailableError):
        services.create_order(
            buyer(), [sellers_bag()], delivery_choice=choice, shipping_address=address_of(buyer())
        )


def test_vault_pieces_are_never_sent_by_a_seller() -> None:
    with pytest.raises(DeliveryChoiceNotAvailableError):
        services.create_order(
            buyer(),
            [live_listing()],
            delivery_choice="seller_ships",
            shipping_address=address_of(buyer()),
        )


def test_checkout_needs_the_address_it_goes_to(client: Client) -> None:
    client.force_login(buyer())
    response = client.post(
        "/api/v1/orders/",
        {
            "listing_ids": [str(sellers_bag().pk)],
            "payment_option": "pay_in_full",
            "delivery_choice": "seller_ships",
        },
        content_type="application/json",
        headers={"Idempotency-Key": "k"},
    )
    assert response.status_code == 400
    assert "address the seller sends it to" in json.dumps(response.json())


@override_settings(SELLER_HELD_SALES_OPEN=False)
def test_while_the_switch_is_off_nobody_can_buy_one() -> None:
    from apps.shop.orders.exceptions import SellerShippingNotReadyError

    with pytest.raises(SellerShippingNotReadyError):
        services.create_order(
            buyer(),
            [sellers_bag()],
            delivery_choice="seller_ships",
            shipping_address=address_of(buyer()),
        )


def test_the_delivery_choice_reads_plainly(client: Client) -> None:
    from apps.shop.orders import delivery_choices

    offered = {c["code"]: c for c in delivery_choices.offered()["choices"]}
    assert offered["seller_ships"]["name"] == "Sent to you by the seller"
    assert offered["seller_ships"]["needs_address"] is True


# ---------- The deadline ----------


@pytest.mark.parametrize(
    ("sold", "deadline"),
    [
        ("2026-12-28T15:00:00+00:00", "2026-12-31T23:59:59-06:00"),  # Monday → Thursday
        ("2026-12-31T18:00:00+00:00", "2027-01-05T23:59:59-06:00"),  # Thursday → Tuesday
        ("2027-01-02T12:00:00+00:00", "2027-01-06T23:59:59-06:00"),  # Saturday → Wednesday
        ("2026-12-29T05:30:00+00:00", "2026-12-31T23:59:59-06:00"),  # still Monday in Chicago
    ],
)
def test_three_working_days_end_at_midnight_in_chicago(sold: str, deadline: str) -> None:
    assert seller_shipping.ship_by_from(datetime.fromisoformat(sold)) == datetime.fromisoformat(
        deadline
    )


@override_settings(SELLER_SHIP_WORKING_DAYS=5)
def test_the_number_of_days_is_a_setting() -> None:
    monday = datetime(2026, 12, 28, 15, tzinfo=UTC)
    assert seller_shipping.ship_by_from(monday).date().isoformat() == "2027-01-04"


# ---------- The seller hears at once ----------


def test_the_seller_is_told_at_once_without_the_buyer_s_address(
    django_capture_on_commit_callbacks: Any,
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        order = bought()

    to_seller = [m for m in mail.outbox if m.to == ["seller@example.com"]]
    assert len(to_seller) == 1
    email = to_seller[0]
    assert email.subject.startswith("You've sold your ")
    assert f"/sell/sales/{order.pk}" in email.body
    assert "Declare the bag's full value" in email.body
    assert "11:59 pm Chicago time" in email.body
    address = address_of(order.buyer)
    assert address.line1 not in email.body
    order.refresh_from_db()
    assert order.seller_told_at is not None


def test_a_failed_send_is_tried_again_by_the_jobs(
    monkeypatch: Any, django_capture_on_commit_callbacks: Any
) -> None:
    from apps.shop.orders import seller_emails

    def broken(*args: Any, **kwargs: Any) -> None:
        raise OSError("mail down")

    monkeypatch.setattr(seller_emails, "_send", broken)
    with django_capture_on_commit_callbacks(execute=True):
        order = bought()
    order.refresh_from_db()
    assert order.seller_told_at is None

    monkeypatch.undo()
    assert seller_emails.send_waiting_sold()["sent"] == 1
    assert seller_emails.send_waiting_sold()["sent"] == 0


# ---------- Ship it ----------


def test_she_sees_where_to_send_it(client: Client) -> None:
    order = bought()
    client.force_login(seller_of(order))

    sales = client.get(SALES).json()

    assert [sale["id"] for sale in sales] == [str(order.pk)]
    sale = sales[0]
    assert sale["state"] == "to_send"
    assert sale["ship_to"]["line1"] == address_of(order.buyer).line1
    assert "phone" not in sale["ship_to"]
    assert sale["you_receive"]["amount"] == order.items.get().seller_share_minor
    assert sale["shipment"] is None


def test_nobody_else_sees_the_sale(client: Client) -> None:
    order = bought()
    client.force_login(order.buyer)
    assert client.get(SALES).json() == []
    assert client.get(f"{SALES}{order.pk}/").status_code == 404
    client.force_login(make_user("stranger@example.com"))
    assert (
        client.post(
            f"{SALES}{order.pk}/sent/",
            {"carrier": "ups", "tracking_number": "1Z999AA10123456784"},
            content_type="application/json",
        ).status_code
        == 404
    )


def test_sending_it_tells_the_buyer_with_tracking(
    client: Client, django_capture_on_commit_callbacks: Any
) -> None:
    order = bought()
    client.force_login(seller_of(order))

    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            f"{SALES}{order.pk}/sent/",
            {"carrier": "ups", "tracking_number": "1z 999-aa1 0123456784"},
            content_type="application/json",
        )

    assert response.status_code == 200
    sale = response.json()
    assert sale["state"] == "sent"
    assert sale["shipment"]["carrier"] == "UPS"
    assert sale["shipment"]["tracking_number"] == "1Z999AA10123456784"
    assert (
        sale["shipment"]["tracking_url"] == "https://www.ups.com/track?tracknum=1Z999AA10123456784"
    )
    order.refresh_from_db()
    assert order.status == OrderStatus.SHIPPED
    assert order.items.get().piece.custody_status == "in_transit"
    to_buyer = [m for m in mail.outbox if m.to == [order.buyer.email]]
    shipped = [m for m in to_buyer if "is on its way" in m.subject]
    assert len(shipped) == 1
    assert "The seller, from their home" in str(shipped[0].alternatives[0][0])  # type: ignore[attr-defined]
    assert "seal" not in shipped[0].body.lower()


def test_another_courier_takes_its_name() -> None:
    order = bought()
    sent = seller_shipping.mark_sent(
        order, by=seller_of(order), carrier="other", carrier_name="DHL", tracking_number="JD014600"
    )
    shipment = seller_shipping.sent_shipment(sent)
    assert shipment is not None
    assert (shipment.carrier, seller_shipping.tracking_url(shipment)) == ("DHL", "")


@pytest.mark.parametrize(
    ("carrier", "name", "number", "error"),
    [
        ("pigeon", "", "1Z999AA10123456784", CarrierInvalidError),
        ("other", "", "1Z999AA10123456784", CarrierInvalidError),
        ("ups", "", "12", TrackingNumberInvalidError),
        ("ups", "", "abc$%^123456", TrackingNumberInvalidError),
    ],
)
def test_the_courier_and_number_are_checked(
    carrier: str, name: str, number: str, error: type[Exception]
) -> None:
    order = bought()
    with pytest.raises(error):
        seller_shipping.mark_sent(
            order, by=seller_of(order), carrier=carrier, carrier_name=name, tracking_number=number
        )


def test_it_can_only_be_sent_once() -> None:
    order = bought()
    seller_shipping.mark_sent(
        order, by=seller_of(order), carrier="usps", tracking_number="9400111899223197428490"
    )
    with pytest.raises(NothingToSendError):
        seller_shipping.mark_sent(
            order, by=seller_of(order), carrier="usps", tracking_number="9400111899223197428490"
        )


def test_only_her_seller_can_send_it() -> None:
    order = bought()
    with pytest.raises(NotYoursToSendError):
        seller_shipping.mark_sent(
            order, by=order.buyer, carrier="usps", tracking_number="9400111899223197428490"
        )


def test_the_buyer_sees_the_parcel_and_says_it_arrived(client: Client) -> None:
    order = bought()
    seller_shipping.mark_sent(
        order, by=seller_of(order), carrier="fedex", tracking_number="123456789012"
    )
    client.force_login(order.buyer)

    seen = client.get(f"/api/v1/orders/{order.pk}/").json()
    assert seen["ship_by"] is not None
    assert seen["seller_shipment"]["carrier"] == "FedEx"
    assert seen["seller_shipment"]["tracking_url"].endswith("123456789012")
    arrived = client.post(f"/api/v1/orders/{order.pk}/confirm-delivery/")

    assert arrived.status_code == 200
    assert arrived.json()["status"] == "delivered"
    order.refresh_from_db()
    assert order.items.get().piece.custody_status == "with_buyer"
    client.force_login(seller_of(order))
    sale = client.get(f"{SALES}{order.pk}/").json()
    assert sale["state"] == "delivered"
    assert sale["ship_to"] is None  # she no longer sees where the buyer lives


# ---------- Not sent in time ----------


def test_a_reminder_goes_a_day_before_once(django_capture_on_commit_callbacks: Any) -> None:
    order = bought()
    Order.objects.filter(pk=order.pk).update(ship_by=timezone.now() + timedelta(hours=10))
    mail.outbox.clear()

    assert seller_shipping.send_reminders()["sent"] == 1
    assert seller_shipping.send_reminders()["sent"] == 0
    (email,) = mail.outbox
    assert email.subject.startswith(f"Reminder: send sale {order.order_number}")


def test_not_sent_in_time_the_buyer_is_refunded(django_capture_on_commit_callbacks: Any) -> None:
    order = bought()
    Order.objects.filter(pk=order.pk).update(ship_by=timezone.now() - timedelta(minutes=1))
    mail.outbox.clear()

    with django_capture_on_commit_callbacks(execute=True):
        result = seller_shipping.refund_unsent()

    assert result["refunded"] == 1
    order.refresh_from_db()
    made = order.refunds.get()
    assert (made.reason, made.created_by, made.amount_minor) == (
        RefundReason.SELLER_DID_NOT_SHIP,
        None,
        order.total_minor,
    )
    assert order.status == OrderStatus.REFUNDED  # the fake provider confirms at once
    assert Listing.objects.get(pk=order.items.get().listing_id).status == "sold"  # not relisted
    subjects = {m.to[0]: m.subject for m in mail.outbox}
    assert subjects["seller@example.com"] == f"Sale {order.order_number} was cancelled"
    assert order.buyer.email in subjects  # the "refund sent" email
    assert seller_shipping.refund_unsent()["refunded"] == 0


def test_a_sent_bag_is_never_refunded_by_the_deadline() -> None:
    order = bought()
    seller_shipping.mark_sent(
        order, by=seller_of(order), carrier="ups", tracking_number="1Z999AA10123456784"
    )
    Order.objects.filter(pk=order.pk).update(ship_by=timezone.now() - timedelta(days=1))

    assert seller_shipping.refund_unsent()["refunded"] == 0


def test_if_stripe_is_down_the_refund_waits_for_the_next_run() -> None:
    order = bought()
    Order.objects.filter(pk=order.pk).update(ship_by=timezone.now() - timedelta(minutes=1))
    fake_provider().fail_next = True

    assert seller_shipping.refund_unsent() == {"refunded": 0, "failed": 1, "left": 0}
    assert seller_shipping.refund_unsent()["refunded"] == 1


def test_the_jobs_are_registered() -> None:
    from apps.platform.core import jobs

    names = [job.name for job in jobs.registered()]
    assert names.index("refund_unsent_seller_sales") < names.index("send_waiting_seller_emails")

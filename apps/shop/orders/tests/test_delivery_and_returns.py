"""Delivery, the 12-hour return window, returns and collecting in person (build E34).

The owners, 5 Dec 2026 (D90): the 12 hours start when the pieces are delivered;
delivered is her tap ("it arrived") or staff from the courier's tracking; during the
12 hours she may ask for a return (Figma "10 · Returns"); collecting in person is at
the Illinois vault, with photo ID; prices stay in USD.
"""

import itertools
from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.test import Client, TestCase
from django.utils import timezone

from apps.inventory.pieces.enums import CustodyStatus
from apps.platform.audit.models import AuditEvent
from apps.platform.core import jobs
from apps.platform.core.exceptions import AppError
from apps.shop.orders import courier, delivery, refunds, returns
from apps.shop.orders.enums import OrderStatus, ReturnStatus
from apps.shop.orders.exceptions import (
    AlreadyDeliveredError,
    CollectorMismatchError,
    CollectorNameRequiredError,
    CourierNotNeededYetError,
    DeliveryTimeInvalidError,
    IdNotCheckedError,
    NotCollectingInPersonError,
    NotDeliveredYetError,
    NotOnItsWayError,
    ReturnAlreadyAskedError,
    ReturnChecksError,
    ReturnNoteRequiredError,
    ReturnNotWaitingError,
    ReturnWindowClosedError,
)
from apps.shop.orders.models import Order, OrderReturn, Shipment
from apps.shop.orders.tests.helpers import ORDERS, buyer, live_listing, place_order, stripe_says
from apps.users.accounts import roles
from apps.users.accounts.models import User
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db

ALL_CHECKS = {"not_worn": True, "tag_attached": True, "all_included": True}
VAULT = {
    "line1": "100 N Michigan Ave",
    "line2": "Suite 400",
    "city": "Chicago",
    "region": "IL",
    "postal_code": "60601",
    "country": "US",
}


@pytest.fixture(autouse=True)
def _vault(settings: Any) -> None:
    settings.VAULT_ADDRESS = dict(VAULT)
    settings.VAULT_HOURS = "Mon to Fri, 10:00 to 17:00"
    settings.DELIVERY_CHOICES_OFFERED = ["buyer_courier", "collect_in_person"]
    settings.FRONTEND_URL = "https://samwabluxury.com"


_made = itertools.count(1)


def _staff(email: str, role: str) -> Any:
    found = User.objects.filter(email=email).first()
    return found or make_staff(email, role)


def intake() -> Any:
    return _staff("intake@samwab.com", roles.INTAKE_STAFF)


def support() -> Any:
    return _staff("help@samwab.com", roles.SUPPORT)


def someone() -> User:
    """A new buyer each time, so one test can hold several orders."""
    return buyer(f"buyer{next(_made)}@example.com")


def paid(choice: str = "buyer_courier", bag: int = 1) -> Order:
    order, _ = place_order(
        someone(), bag=[live_listing() for _ in range(bag)], delivery_choice=choice
    )
    stripe_says(order, "succeeded")
    order.refresh_from_db()
    assert order.status == OrderStatus.PAID
    mail.outbox.clear()
    return order


def shipped() -> Order:
    order = paid()
    courier.book(
        order,
        by=order.buyer,
        carrier="DHL Express",
        tracking_number="123",
        collection_at=timezone.now() + timedelta(days=1),
        agent_name="Tunde Bakare",
    )
    with TestCase.captureOnCommitCallbacks(execute=True):
        courier.hand_over(order, by=intake(), agent_name="Tunde Bakare", seal_number="S-1")
    order.refresh_from_db()
    assert order.status == OrderStatus.SHIPPED
    mail.outbox.clear()
    return order


def delivered() -> Order:
    order = shipped()
    return delivery.confirm_delivery(order, by=order.buyer)


def ask(order: Order, **fields: Any) -> OrderReturn:
    fields.setdefault("reason", "changed_mind")
    fields.setdefault("answers", ALL_CHECKS)
    with TestCase.captureOnCommitCallbacks(execute=True):
        return returns.ask(order, by=order.buyer, **fields)


def custody(order: Order) -> list[str]:
    return [item.piece.custody_status for item in order.items.select_related("piece")]


def window(order: Order) -> timedelta:
    """How long she has to ask for a return, from delivery."""
    assert order.delivered_at is not None
    assert order.return_window_ends_at is not None
    return order.return_window_ends_at - order.delivered_at


def outbound(order: Order) -> Shipment:
    found = courier.outbound(order)
    assert found is not None
    return found


def fresh(order: Order) -> Order:
    return Order.objects.get(pk=order.pk)


# ---------- delivery: her tap or staff ----------


def test_her_tap_delivers_it_and_starts_12_hours() -> None:
    order = shipped()
    before = timezone.now()

    done = delivery.confirm_delivery(order, by=order.buyer)

    assert done.status == OrderStatus.DELIVERED
    assert done.delivered_at is not None
    assert before <= done.delivered_at <= timezone.now()
    assert window(done) == timedelta(hours=12)
    assert custody(done) == [CustodyStatus.WITH_BUYER]
    assert outbound(done).status == "delivered"
    event = AuditEvent.objects.get(action="orders.order.delivery_recorded")
    assert event.changes["how"] == "buyer"


def test_she_cannot_say_it_arrived_before_it_left() -> None:
    order = paid()
    with pytest.raises(NotOnItsWayError):
        delivery.confirm_delivery(order, by=order.buyer)


def test_she_cannot_say_it_arrived_twice() -> None:
    order = delivered()
    with pytest.raises(AlreadyDeliveredError):
        delivery.confirm_delivery(order, by=order.buyer)


def test_staff_mark_it_delivered_at_the_courier_time() -> None:
    order = shipped()
    Shipment.objects.filter(pk=outbound(order).pk).update(
        shipped_at=timezone.now() - timedelta(hours=2)
    )
    when = timezone.now() - timedelta(minutes=30)

    done = delivery.mark_delivered(order, by=intake(), at=when)

    assert done.delivered_at == when
    assert done.return_window_ends_at == when + timedelta(hours=12)
    assert AuditEvent.objects.get(action="orders.order.delivery_recorded").changes["how"] == (
        "staff"
    )


@pytest.mark.parametrize("offset", [timedelta(hours=1), -timedelta(days=30)])
def test_staff_cannot_give_a_time_in_the_future_or_before_the_hand_over(
    offset: timedelta,
) -> None:
    order = shipped()
    with pytest.raises(DeliveryTimeInvalidError):
        delivery.mark_delivered(order, by=intake(), at=timezone.now() + offset)


def test_staff_cannot_mark_a_delivered_order_again() -> None:
    order = delivered()
    with pytest.raises(AlreadyDeliveredError):
        delivery.mark_delivered(order, by=intake())


# ---------- the window closes: the sale is final ----------


def test_the_job_makes_the_sale_final_after_12_hours() -> None:
    order = delivered()
    Order.objects.filter(pk=order.pk).update(
        return_window_ends_at=timezone.now() - timedelta(seconds=1)
    )
    waiting = delivered()  # still inside its 12 hours

    counts = delivery.complete_finished()

    assert counts == {"completed": 1, "left": 0}
    assert fresh(order).status == OrderStatus.COMPLETED
    assert fresh(order).completed_at is not None
    assert fresh(waiting).status == OrderStatus.DELIVERED


def test_the_job_is_registered_after_the_refund_emails() -> None:
    names = [job.name for job in jobs.registered()]
    start = names.index("send_waiting_refund_emails")
    assert names[start + 1 : start + 3] == [
        "complete_after_return_window",
        "send_waiting_return_emails",
    ]


def test_a_return_after_12_hours_is_refused() -> None:
    order = delivered()
    Order.objects.filter(pk=order.pk).update(return_window_ends_at=timezone.now())
    with pytest.raises(ReturnWindowClosedError):
        ask(fresh(order))


def test_a_return_before_delivery_is_refused() -> None:
    with pytest.raises(NotDeliveredYetError):
        ask(shipped())


# ---------- returns: change of mind ----------


def test_a_change_of_mind_return_starts_at_once_and_emails_where_to_send_it() -> None:
    order = delivered()

    made = ask(order)

    assert made.status == ReturnStatus.STARTED
    assert made.reference == f"R-{order.order_number}"
    assert fresh(order).status == OrderStatus.RETURN_REQUESTED
    [email] = mail.outbox
    assert email.to == [order.buyer.email]
    assert email.subject == "Your return has started"
    assert "100 N Michigan Ave" in email.body
    assert "Chicago, IL 60601" in email.body
    assert made.reference in email.body
    assert "To be confirmed" in email.body


@pytest.mark.parametrize("missing", ["not_worn", "tag_attached", "all_included"])
def test_change_of_mind_needs_all_three_checks(missing: str) -> None:
    order = delivered()
    with pytest.raises(ReturnChecksError):
        ask(order, answers={**ALL_CHECKS, missing: False})
    assert fresh(order).status == OrderStatus.DELIVERED


def test_only_one_return_per_order() -> None:
    order = delivered()
    ask(order)
    with pytest.raises(ReturnAlreadyAskedError):
        ask(fresh(order))


def test_a_return_request_stops_the_job_making_it_final() -> None:
    order = delivered()
    ask(order)
    Order.objects.filter(pk=order.pk).update(return_window_ends_at=timezone.now())

    assert delivery.complete_finished() == {"completed": 0, "left": 0}
    assert fresh(order).status == OrderStatus.RETURN_REQUESTED


# ---------- returns: not as described ----------


def test_not_as_described_needs_her_words() -> None:
    with pytest.raises(ReturnNoteRequiredError):
        ask(delivered(), reason="not_as_described", note="  ")


def test_a_claim_waits_for_a_person_and_says_so() -> None:
    order = delivered()

    made = ask(order, reason="not_as_described", note="The strap is a different colour.")

    assert made.status == ReturnStatus.CLAIM_SENT
    assert mail.outbox[0].subject == "We have your claim"


def test_support_accept_a_claim_and_she_is_told_where_to_send_it() -> None:
    made = ask(delivered(), reason="not_as_described", note="The strap differs.")
    mail.outbox.clear()

    with TestCase.captureOnCommitCallbacks(execute=True):
        returns.decide(made, by=support(), accept=True)

    made.refresh_from_db()
    assert made.status == ReturnStatus.STARTED
    assert made.claim_accepted is True
    assert mail.outbox[0].subject == "Your return has started"
    assert "100 N Michigan Ave" in mail.outbox[0].body


def test_support_decline_a_claim_with_a_reason_and_the_sale_stands() -> None:
    made = ask(delivered(), reason="not_as_described", note="The strap differs.")
    mail.outbox.clear()

    with pytest.raises(ReturnNoteRequiredError):
        returns.decide(made, by=support(), accept=False)
    with TestCase.captureOnCommitCallbacks(execute=True):
        returns.decide(made, by=support(), accept=False, message="It matches the photos.")

    made.refresh_from_db()
    assert made.status == ReturnStatus.DECLINED
    assert made.order.status == OrderStatus.COMPLETED
    assert mail.outbox[0].subject == "About your claim"
    assert "It matches the photos." in mail.outbox[0].body


def test_a_claim_is_decided_once() -> None:
    made = ask(delivered(), reason="not_as_described", note="The strap differs.")
    returns.decide(made, by=support(), accept=True)
    with pytest.raises(ReturnNotWaitingError):
        returns.decide(made, by=support(), accept=False, message="No.")


# ---------- back at the vault, then the refund ----------


def test_staff_check_it_in_and_finance_can_refund_and_relist() -> None:
    order = delivered()
    made = ask(order)

    returns.checked(made, by=intake(), note="Perfect, tag on.")

    order = fresh(order)
    assert order.status == OrderStatus.RETURNED
    assert custody(order) == [CustodyStatus.IN_VAULT]
    made.refresh_from_db()
    assert made.status == ReturnStatus.CHECKED
    item = order.items.get()
    assert refunds.can_relist(order, item)
    finance = _staff("fin@samwab.com", roles.FINANCE)
    with TestCase.captureOnCommitCallbacks(execute=True):
        refunds.refund_order(
            order, by=finance, scope="whole", reason="changed_mind", relist_ids=[str(item.pk)]
        )
    assert fresh(order).refunds.get().scope == "whole"


def test_a_claim_not_yet_accepted_cannot_be_checked_in() -> None:
    made = ask(delivered(), reason="not_as_described", note="The strap differs.")
    with pytest.raises(ReturnNotWaitingError):
        returns.checked(made, by=intake())


# ---------- collecting in person at the vault ----------


def test_checkout_for_collecting_needs_no_address_and_is_taxed_at_the_vault(
    client: Client, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.SALES_TAX_ENABLED = True
    from apps.shop.orders import services

    asked: list[Any] = []
    real = services.payments.quote_tax  # type: ignore[attr-defined]

    def quote(*args: Any, **kwargs: Any) -> Any:
        asked.append(kwargs["address"])
        return real(*args, **kwargs)

    monkeypatch.setattr(services.payments, "quote_tax", quote)  # type: ignore[attr-defined]
    who = buyer()
    client.force_login(who)
    listing = live_listing()

    response = client.post(
        ORDERS,
        {
            "listing_ids": [str(listing.pk)],
            "delivery_choice": "collect_in_person",
            "payment_option": "pay_in_full",
        },
        content_type="application/json",
        headers={"Idempotency-Key": "k-collect"},
    )

    assert response.status_code == 201, response.content
    seen = response.json()["order"]
    order = Order.objects.get(pk=seen["id"])
    assert order.delivery_choice == "collect_in_person"
    assert seen["collection"]["address"] is None  # not until she pays
    assert seen["collection"]["status"] == "not_booked"
    [where] = asked
    assert (where.city, where.state, where.postal_code) == ("Chicago", "IL", "60601")


def test_collecting_is_not_offered_without_the_vault_address(settings: Any) -> None:
    settings.DELIVERY_CHOICES_OFFERED = ["buyer_courier"]
    with pytest.raises(AppError) as refused:
        place_order(someone(), delivery_choice="collect_in_person")
    assert refused.value.code == "delivery_choice_not_available"


def test_she_books_a_time_and_staff_hand_it_over_after_checking_id(client: Client) -> None:
    order = paid("collect_in_person")
    client.force_login(order.buyer)
    when = (timezone.now() + timedelta(days=1)).isoformat()

    booked = client.put(
        f"{ORDERS}{order.pk}/collection/",
        {"collection_at": when, "collector_name": "Ada Obi"},
        content_type="application/json",
    )

    assert booked.status_code == 200, booked.content
    seen = booked.json()["collection"]
    assert seen["status"] == "booked"
    assert seen["collector_name"] == "Ada Obi"
    assert seen["address"] == ["100 N Michigan Ave", "Suite 400", "Chicago, IL 60601"]
    assert seen["hours"] == "Mon to Fri, 10:00 to 17:00"
    assert booked.json()["courier"] is None

    with pytest.raises(IdNotCheckedError):
        delivery.hand_over_in_person(order, by=intake(), collector_name="Ada Obi", id_checked=False)
    with pytest.raises(CollectorMismatchError):
        delivery.hand_over_in_person(order, by=intake(), collector_name="Bea Ola", id_checked=True)
    done = delivery.hand_over_in_person(
        order, by=intake(), collector_name=" ada  obi ", id_checked=True
    )

    assert done.status == OrderStatus.DELIVERED
    assert window(done) == timedelta(hours=12)
    assert custody(done) == [CustodyStatus.WITH_BUYER]
    after = client.get(f"{ORDERS}{order.pk}/").json()["collection"]
    assert after["status"] == "collected"
    assert after["collected_at"] is not None


def test_a_collection_needs_a_name_and_a_time_ahead() -> None:
    order = paid("collect_in_person")
    with pytest.raises(CollectorNameRequiredError):
        delivery.book_collection(
            order,
            by=order.buyer,
            collection_at=timezone.now() + timedelta(days=1),
            collector_name="  ",
        )
    with pytest.raises(AppError) as past:
        delivery.book_collection(
            order,
            by=order.buyer,
            collection_at=timezone.now() - timedelta(hours=1),
            collector_name="Ada Obi",
        )
    assert past.value.code == "collection_time_past"


def test_a_courier_order_cannot_be_collected_and_the_other_way_round() -> None:
    courier_order = paid()
    with pytest.raises(NotCollectingInPersonError):
        delivery.hand_over_in_person(
            courier_order, by=intake(), collector_name="Ada", id_checked=True
        )
    collecting = paid("collect_in_person")
    with pytest.raises(CourierNotNeededYetError):
        courier.hand_over(collecting, by=intake(), agent_name="Tunde", seal_number="S-1")


# ---------- the API ----------


def test_the_api_she_says_it_arrived_then_asks_to_return_it(client: Client) -> None:
    order = shipped()
    client.force_login(order.buyer)

    arrived = client.post(f"{ORDERS}{order.pk}/confirm-delivery/")

    assert arrived.status_code == 200, arrived.content
    body = arrived.json()
    assert body["status"] == "delivered"
    assert body["delivered_at"] and body["return_window_ends_at"]
    assert [step["status"] for step in body["timeline"]][-1] == "delivered"

    mail.outbox.clear()
    with TestCase.captureOnCommitCallbacks(execute=True):
        asked = client.post(
            f"{ORDERS}{order.pk}/returns/",
            {"reason": "changed_mind", **ALL_CHECKS},
            content_type="application/json",
        )

    assert asked.status_code == 201, asked.content
    back = asked.json()["return_request"]
    assert back["status"] == "started"
    assert back["reference"] == f"R-{order.order_number}"
    assert back["send_to"][0] == "100 N Michigan Ave"
    assert back["reason_label"]
    assert asked.json()["status"] == "return_requested"
    assert len(mail.outbox) == 1


def test_the_api_errors_say_what_went_wrong(client: Client) -> None:
    order = delivered()
    client.force_login(order.buyer)

    missing = client.post(
        f"{ORDERS}{order.pk}/returns/",
        {"reason": "changed_mind"},
        content_type="application/json",
    )
    unknown = client.post(
        f"{ORDERS}{order.pk}/returns/", {"reason": "bored"}, content_type="application/json"
    )

    assert (missing.status_code, missing.json()["code"]) == (422, "return_checks_required")
    assert unknown.status_code == 400


def test_someone_else_cannot_confirm_or_return_her_order(client: Client) -> None:
    order = shipped()
    client.force_login(buyer("eve@example.com"))

    assert client.post(f"{ORDERS}{order.pk}/confirm-delivery/").status_code == 404
    assert (
        client.post(
            f"{ORDERS}{order.pk}/returns/",
            {"reason": "changed_mind"},
            content_type="application/json",
        ).status_code
        == 404
    )


def test_a_seller_does_not_see_her_return_or_collection(client: Client) -> None:
    order = delivered()
    ask(order)
    item = order.items.select_related("seller").get()
    if item.seller is None:
        pytest.skip("house stock has no seller")
    client.force_login(item.seller)
    body = client.get(f"{ORDERS}{order.pk}/").json()
    assert "return_request" not in body
    assert "collection" not in body


# ---------- the admin ----------


def test_intake_mark_delivered_from_the_admin(client: Client) -> None:
    order = shipped()
    admin_login(client, intake())

    response = client.post(
        "/admin/orders/order/",
        {"action": "mark_delivered", "_selected_action": [str(order.pk)], "run": "yes"},
        follow=True,
    )

    assert response.status_code == 200
    assert fresh(order).status == OrderStatus.DELIVERED


def test_intake_hand_over_in_person_from_the_admin(client: Client) -> None:
    order = paid("collect_in_person")
    delivery.book_collection(
        order,
        by=order.buyer,
        collection_at=timezone.now() + timedelta(hours=2),
        collector_name="Ada Obi",
    )
    admin_login(client, intake())
    url = "/admin/orders/order/"
    picked = {"action": "hand_over_in_person", "_selected_action": [str(order.pk)]}

    page = client.post(url, picked)
    refused = client.post(url, {**picked, "run": "yes", "collector_name": "Ada Obi"})
    done = client.post(
        url,
        {**picked, "run": "yes", "collector_name": "Ada Obi", "id_checked": "yes"},
        follow=True,
    )

    assert b"photo ID" in page.content
    assert b"photo ID" in refused.content
    assert fresh(order).status == OrderStatus.DELIVERED
    assert done.status_code == 200


def test_support_decide_and_intake_check_in_from_the_admin(client: Client) -> None:
    order = delivered()
    ask(order, reason="not_as_described", note="The strap differs.")
    url = "/admin/orders/order/"

    admin_login(client, support())
    with TestCase.captureOnCommitCallbacks(execute=True):
        client.post(
            url,
            {
                "action": "decide_return",
                "_selected_action": [str(order.pk)],
                "run": "yes",
                "decision": "accept",
            },
        )
    assert OrderReturn.objects.get(order=order).status == ReturnStatus.STARTED

    client.logout()
    admin_login(client, intake())
    refused = client.post(
        url, {"action": "return_checked", "_selected_action": [str(order.pk)], "run": "yes"}
    )
    assert b"on camera" in refused.content
    client.post(
        url,
        {
            "action": "return_checked",
            "_selected_action": [str(order.pk)],
            "run": "yes",
            "on_camera": "yes",
        },
    )
    assert fresh(order).status == OrderStatus.RETURNED


def test_support_cannot_mark_delivered_or_check_in(client: Client) -> None:
    order = shipped()
    admin_login(client, support())

    client.post(
        "/admin/orders/order/",
        {"action": "mark_delivered", "_selected_action": [str(order.pk)], "run": "yes"},
    )

    assert fresh(order).status == OrderStatus.SHIPPED


# ---------- a mail outage, and My Vault ----------


def test_a_mail_outage_never_undoes_a_return_and_the_job_sends_it_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order = delivered()
    with monkeypatch.context() as patch:

        def broken(message: Any) -> None:
            raise ConnectionError("Resend is down")

        patch.setattr("apps.shop.orders.emails.deliver", broken)
        made = ask(order)

    made.refresh_from_db()
    assert made.status == ReturnStatus.STARTED
    assert made.notice_sent_at is None
    assert mail.outbox == []

    from apps.shop.orders import emails

    assert emails.send_waiting_return_notices() == (1, 0)
    made.refresh_from_db()
    assert made.notice_sent_at is not None
    assert mail.outbox[0].subject == "Your return has started"


def test_my_vault_asks_her_to_book_a_collection_then_shows_it_booked(client: Client) -> None:
    order = paid("collect_in_person")
    client.force_login(order.buyer)

    first = client.get("/api/v1/me/pieces/").json()["results"][0]["next_step"]
    delivery.book_collection(
        order,
        by=order.buyer,
        collection_at=timezone.now() + timedelta(days=1),
        collector_name="Ada Obi",
    )
    then = client.get("/api/v1/me/pieces/").json()["results"][0]["next_step"]

    assert (first, then) == ("book_collection", "collection_booked")


def test_a_piece_on_its_way_back_still_shows_in_my_vault(client: Client) -> None:
    order = delivered()
    ask(order)
    client.force_login(order.buyer)

    rows = client.get("/api/v1/me/pieces/").json()["results"]

    assert len(rows) == 1

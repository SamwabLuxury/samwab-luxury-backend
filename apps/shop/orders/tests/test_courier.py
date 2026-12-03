"""After payment: the buyer's courier booking and the hand-over at the vault (build E31).

The owners' rule (D24, D51): the buyer books, pays and insures her own courier, which
collects at the vault; Samwab checks the agent against her booking, seals and films
the hand-over and records the tracking number. The contract's calls:
``PUT /api/v1/orders/{id}/courier/`` (the buyer's booking) and the staff hand-over
(here an admin action) that moves the order to ``shipped``.
"""

from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import Client
from django.utils import timezone

from apps.inventory.pieces.enums import CustodyStatus
from apps.platform.audit.models import AuditEvent
from apps.platform.core.exceptions import AppError
from apps.shop.orders import courier, emails
from apps.shop.orders.models import Order, Shipment
from apps.shop.orders.tests.helpers import ORDERS, buyer, live_listing, place_order, stripe_says
from apps.users.accounts.tests.helpers import make_staff

pytestmark = pytest.mark.django_db

TOMORROW = timezone.now() + timedelta(days=1)


@pytest.fixture
def commits(django_capture_on_commit_callbacks: Any) -> Any:
    return django_capture_on_commit_callbacks


def paid_order(who: Any = None, **fields: Any) -> Order:
    order, _ = place_order(who or buyer(), **fields)
    stripe_says(order, "succeeded")
    order.refresh_from_db()
    return order


def booking(**fields: Any) -> dict[str, Any]:
    return {
        "carrier": "DHL Express",
        "tracking_number": "1234567890",
        "collection_at": (timezone.now() + timedelta(days=1)).isoformat(),
        "agent_name": "Tunde Bakare",
        **fields,
    }


def book(client: Client, order: Order, **fields: Any) -> Any:
    client.force_login(order.buyer)
    return client.put(
        f"{ORDERS}{order.pk}/courier/", data=booking(**fields), content_type="application/json"
    )


def staff() -> Any:
    return make_staff("intake@samwab.com", "intake_staff")


def booked(order: Order, **fields: Any) -> Shipment:
    values = {
        "carrier": "DHL Express",
        "tracking_number": "1234567890",
        "collection_at": TOMORROW,
        "agent_name": "Tunde Bakare",
        **fields,
    }
    return courier.book(order, by=order.buyer, **values)


# ---------- The buyer's booking ----------


def test_the_buyer_books_her_courier(client: Client) -> None:
    order = paid_order()

    response = book(client, order)

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "paid"
    assert body["courier"] == {
        "carrier": "DHL Express",
        "tracking_number": "1234567890",
        "collection_at": body["courier"]["collection_at"],
        "agent_name": "Tunde Bakare",
        "status": "booked",
        "handed_over_at": None,
        "seal_number": None,
    }
    shipment = Shipment.objects.get(order=order)
    assert (shipment.direction, shipment.arranged_by, shipment.provider) == (
        "vault_to_buyer",
        "buyer",
        "manual",
    )
    assert shipment.status == "awaiting_collection"


def test_tracking_number_and_agent_are_optional(client: Client) -> None:
    order = paid_order()

    response = book(client, order, tracking_number="", agent_name="")

    assert response.status_code == 200, response.content
    assert response.json()["courier"]["tracking_number"] is None
    assert response.json()["courier"]["agent_name"] is None


def test_booking_again_changes_the_booking(client: Client) -> None:
    order = paid_order()
    book(client, order)

    response = book(client, order, carrier="FedEx", tracking_number="777")

    assert response.json()["courier"]["carrier"] == "FedEx"
    assert Shipment.objects.filter(order=order).count() == 1
    assert Shipment.objects.get(order=order).tracking_number == "777"


def test_the_same_booking_twice_is_harmless(client: Client) -> None:
    order = paid_order()
    first = book(client, order).json()

    second = book(client, order, collection_at=first["courier"]["collection_at"]).json()

    assert second["courier"] == first["courier"]


def test_booking_is_audited(client: Client) -> None:
    order = paid_order()
    book(client, order)
    book(client, order, carrier="FedEx")

    actions = list(
        AuditEvent.objects.filter(object_type="orders.shipment")
        .order_by("occurred_at", "id")
        .values_list("action", flat=True)
    )
    assert actions == ["orders.shipment.created", "orders.shipment.changed"]


def test_a_collection_time_in_the_past_is_refused(client: Client) -> None:
    order = paid_order()

    response = book(client, order, collection_at=(timezone.now() - timedelta(hours=1)).isoformat())

    assert response.status_code == 422
    assert response.json()["code"] == "collection_time_past"
    assert not Shipment.objects.filter(order=order).exists()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("carrier", ""),
        ("carrier", "x" * 41),
        ("tracking_number", "x" * 61),
        ("agent_name", "x" * 161),
    ],
)
def test_bad_booking_details_are_refused(client: Client, field: str, value: str) -> None:
    order = paid_order()

    response = book(client, order, **{field: value})

    assert response.status_code == 400
    assert response.json()["errors"][0]["field"] == field


def test_carrier_and_collection_time_are_required(client: Client) -> None:
    order = paid_order()
    client.force_login(order.buyer)

    response = client.put(f"{ORDERS}{order.pk}/courier/", data={}, content_type="application/json")

    assert response.status_code == 400
    assert {error["field"] for error in response.json()["errors"]} == {"carrier", "collection_at"}


def test_an_unpaid_order_takes_no_booking(client: Client) -> None:
    order, _ = place_order()

    response = book(client, order)

    assert response.status_code == 409
    assert response.json()["code"] == "courier_not_needed_yet"


def test_once_handed_over_the_booking_cannot_change(client: Client) -> None:
    order = paid_order()
    booked(order)
    courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-1")

    response = book(client, order, carrier="FedEx")

    assert response.status_code == 409
    assert response.json()["code"] == "already_handed_over"


def test_only_the_buyer_can_book(client: Client) -> None:
    order = paid_order()
    client.force_login(buyer("eve@example.com"))

    response = client.put(
        f"{ORDERS}{order.pk}/courier/", data=booking(), content_type="application/json"
    )

    assert response.status_code == 404


def test_the_seller_cannot_book(client: Client) -> None:
    order = paid_order()
    client.force_login(order.items.get().seller)

    response = client.put(
        f"{ORDERS}{order.pk}/courier/", data=booking(), content_type="application/json"
    )

    assert response.status_code == 404


def test_booking_needs_a_login(client: Client) -> None:
    order = paid_order()

    response = client.put(
        f"{ORDERS}{order.pk}/courier/", data=booking(), content_type="application/json"
    )

    assert response.status_code == 401


def test_an_unknown_order_is_not_found(client: Client) -> None:
    client.force_login(buyer())

    response = client.put(
        f"{ORDERS}01938000-0000-7000-8000-000000000000/courier/",
        data=booking(),
        content_type="application/json",
    )

    assert response.status_code == 404


def test_an_order_without_a_booking_says_null(client: Client) -> None:
    order = paid_order()
    client.force_login(order.buyer)

    assert client.get(f"{ORDERS}{order.pk}/").json()["courier"] is None


def test_the_seller_does_not_see_the_courier(client: Client) -> None:
    order = paid_order()
    booked(order)
    client.force_login(order.items.get().seller)

    [row] = client.get(ORDERS, {"role": "seller"}).json()["results"]

    assert "courier" not in row


# ---------- The hand-over at the vault ----------


def test_the_hand_over_ships_the_order() -> None:
    order = paid_order()
    booked(order)

    courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-0042")

    order.refresh_from_db()
    shipment = Shipment.objects.get(order=order)
    assert order.status == "shipped"
    assert shipment.status == "in_transit"
    assert shipment.collected_by_name == "Tunde Bakare"
    assert shipment.seal_number == "S-0042"
    assert shipment.collected_at is not None
    assert shipment.shipped_at == shipment.collected_at


def test_every_piece_leaves_the_vault() -> None:
    order = paid_order(bag=[live_listing(), live_listing()])
    booked(order)

    courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-1")

    statuses = {item.piece.custody_status for item in order.items.select_related("piece")}
    assert statuses == {CustodyStatus.IN_TRANSIT}


def test_the_hand_over_is_audited() -> None:
    order = paid_order()
    booked(order)
    person = staff()

    courier.hand_over(order, by=person, agent_name="Tunde Bakare", seal_number="S-1")

    shipped = AuditEvent.objects.get(action="orders.order.shipped")
    assert shipped.actor == person
    assert shipped.changes["status"] == {"from": "paid", "to": "shipped"}
    assert AuditEvent.objects.filter(action="orders.shipment.handed_over", actor=person).exists()
    assert AuditEvent.objects.filter(action="pieces.piece.custody_moved", actor=person).exists()


def test_the_agent_name_is_checked_against_the_booking() -> None:
    order = paid_order()
    booked(order, agent_name="Tunde Bakare")

    with pytest.raises(AppError) as refused:
        courier.hand_over(order, by=staff(), agent_name="Someone Else", seal_number="S-1")

    assert refused.value.code == "courier_agent_mismatch"
    order.refresh_from_db()
    assert order.status == "paid"


def test_the_agent_check_ignores_case_and_spaces() -> None:
    order = paid_order()
    booked(order, agent_name="Tunde  Bakare")

    courier.hand_over(order, by=staff(), agent_name=" tunde bakare ", seal_number="S-1")

    order.refresh_from_db()
    assert order.status == "shipped"


def test_with_no_agent_booked_any_named_agent_is_recorded() -> None:
    order = paid_order()
    booked(order, agent_name="")

    courier.hand_over(order, by=staff(), agent_name="Ade Kola", seal_number="S-1")

    assert Shipment.objects.get(order=order).collected_by_name == "Ade Kola"


def test_staff_can_add_the_tracking_number_at_the_hand_over() -> None:
    order = paid_order()
    booked(order, tracking_number="")

    courier.hand_over(
        order, by=staff(), agent_name="Tunde Bakare", seal_number="S-1", tracking_number="ZX9"
    )

    assert Shipment.objects.get(order=order).tracking_number == "ZX9"


def test_a_tracking_number_is_needed_by_the_hand_over() -> None:
    order = paid_order()
    booked(order, tracking_number="")

    with pytest.raises(AppError) as refused:
        courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-1")

    assert refused.value.code == "tracking_number_required"


def test_the_note_and_video_link_are_kept() -> None:
    order = paid_order()
    booked(order)

    courier.hand_over(
        order,
        by=staff(),
        agent_name="Tunde Bakare",
        seal_number="S-1",
        note="Box sealed in front of the agent.",
        video_url="https://drive.example.com/handover.mp4",
    )

    shipment = Shipment.objects.get(order=order)
    assert shipment.handover_note == "Box sealed in front of the agent."
    assert shipment.handover_video_url == "https://drive.example.com/handover.mp4"


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"agent_name": "", "seal_number": "S-1"}, "agent_name_required"),
        ({"agent_name": "Tunde Bakare", "seal_number": ""}, "seal_number_required"),
        ({"agent_name": "Tunde Bakare", "seal_number": "x" * 31}, "seal_number_too_long"),
    ],
)
def test_the_agent_and_seal_are_required(fields: dict[str, str], code: str) -> None:
    order = paid_order()
    booked(order)

    with pytest.raises(AppError) as refused:
        courier.hand_over(order, by=staff(), **fields)

    assert refused.value.code == code


def test_no_hand_over_without_a_booking() -> None:
    order = paid_order()

    with pytest.raises(AppError) as refused:
        courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-1")

    assert refused.value.code == "no_courier_booked"


def test_no_hand_over_twice() -> None:
    order = paid_order()
    booked(order)
    person = staff()
    courier.hand_over(order, by=person, agent_name="Tunde Bakare", seal_number="S-1")

    with pytest.raises(AppError) as refused:
        courier.hand_over(order, by=person, agent_name="Tunde Bakare", seal_number="S-1")

    assert refused.value.code == "already_handed_over"


def test_no_hand_over_of_an_unpaid_order() -> None:
    order, _ = place_order()

    with pytest.raises(AppError) as refused:
        courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-1")

    assert refused.value.code == "courier_not_needed_yet"


def test_a_piece_not_in_the_vault_stops_the_whole_hand_over() -> None:
    order = paid_order(bag=[live_listing(), live_listing()])
    booked(order)
    first = order.items.order_by("position").first()
    assert first is not None
    type(first.piece).objects.filter(pk=first.piece_id).update(custody_status="at_intake")

    with pytest.raises(AppError) as refused:
        courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-1")

    assert refused.value.code == "piece_not_in_vault"
    assert first.piece.title in refused.value.message
    order.refresh_from_db()
    assert order.status == "paid"
    statuses = {item.piece.custody_status for item in order.items.select_related("piece")}
    assert CustodyStatus.IN_TRANSIT not in statuses


# ---------- What the buyer sees after the hand-over ----------


def test_the_order_answer_shows_the_hand_over(client: Client) -> None:
    order = paid_order()
    booked(order)
    courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-0042")
    client.force_login(order.buyer)

    body = client.get(f"{ORDERS}{order.pk}/").json()

    assert body["status"] == "shipped"
    assert body["courier"]["status"] == "handed_over"
    assert body["courier"]["seal_number"] == "S-0042"
    assert body["courier"]["handed_over_at"] is not None
    assert [step["status"] for step in body["timeline"]] == ["pending_payment", "paid", "shipped"]


def test_the_buyer_gets_an_on_its_way_email(commits: Any) -> None:
    order = paid_order()
    booked(order)
    mail.outbox.clear()

    with commits(execute=True):
        courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-0042")

    [message] = mail.outbox
    assert message.to == [order.buyer.email]
    assert order.order_number in message.subject
    assert "on its way" in message.subject.lower()
    assert "DHL Express" in message.body
    assert "1234567890" in message.body
    assert "S-0042" in message.body
    assert isinstance(message, EmailMultiAlternatives)
    [(html, kind)] = message.alternatives
    assert kind == "text/html"
    assert "1234567890" in str(html)


def test_the_email_goes_once(commits: Any) -> None:
    order = paid_order()
    booked(order)
    mail.outbox.clear()
    with commits(execute=True):
        courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-1")

    shipment = Shipment.objects.get(order=order)
    assert emails.send_shipped_notice(shipment.pk) is False
    assert len(mail.outbox) == 1


def test_a_failed_email_waits_for_the_jobs(commits: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    order = paid_order()
    booked(order)
    mail.outbox.clear()

    def broken(message: Any) -> None:
        raise ConnectionError("Resend is down")

    with monkeypatch.context() as patch:
        patch.setattr("apps.shop.orders.emails.deliver", broken)
        with commits(execute=True):
            courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-1")

    order.refresh_from_db()
    assert order.status == "shipped"  # a mail outage never undoes the hand-over
    assert emails.send_waiting_shipped_notices() == (1, 0)
    assert len(mail.outbox) == 1


def test_waiting_shipped_emails_stop_at_the_stopping_time(
    commits: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    order = paid_order()
    booked(order)

    with monkeypatch.context() as patch:
        patch.setattr("apps.shop.orders.emails.deliver", lambda message: 1 / 0)
        with commits(execute=True):
            courier.hand_over(order, by=staff(), agent_name="Tunde Bakare", seal_number="S-1")

    assert emails.send_waiting_shipped_notices(until=0.0) == (0, 1)

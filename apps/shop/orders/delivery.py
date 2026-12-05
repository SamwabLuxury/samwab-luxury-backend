"""Delivery and the 12-hour return window (build E34; the owners, 5 Dec 2026).

The window starts when the pieces reach her, recorded one of three ways:

- she presses "It arrived" on her order page (``confirm_delivery``);
- staff mark it from the courier's tracking, with the delivery time
  (``mark_delivered``, admin "Mark delivered…");
- she collects it at the vault in person: delivered at the hand-over
  (``hand_over_in_person``, admin "Hand over in person…").

Twelve hours later, with no return asked, the order is ``completed``: the sale is final
(``complete_finished``, a 5-minute job). Collecting in person: she books when she
will come and who will collect (``book_collection``); staff check that person's photo
ID against the booking.
"""

import time
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from apps.inventory.pieces import services as pieces
from apps.inventory.pieces.enums import CustodyStatus
from apps.platform.audit import services as audit
from apps.platform.core import policy
from apps.shop.orders.enums import (
    DeliveryChoice,
    OrderStatus,
    ShipmentDirection,
    ShipmentStatus,
)
from apps.shop.orders.exceptions import (
    AlreadyDeliveredError,
    CollectionTimePastError,
    CollectorMismatchError,
    CollectorNameRequiredError,
    DeliveryTimeInvalidError,
    IdNotCheckedError,
    NotCollectingInPersonError,
    NotOnItsWayError,
    PieceNotInVaultError,
)
from apps.shop.orders.models import Order, Shipment
from apps.shop.orders.services import _locked, _move
from apps.users.accounts.models import User

IN_PERSON = "In person"


def _outbound(order: Order) -> Shipment | None:
    return order.shipments.filter(direction=ShipmentDirection.VAULT_TO_BUYER).first()


def _delivered(order: Order, *, at: datetime, by: User, how: str) -> Order:
    """Mark ``order`` delivered at ``at``: the window starts, pieces are hers."""
    order.delivered_at = at
    order.return_window_ends_at = at + policy.RETURN_WINDOW
    order.save(update_fields=["delivered_at", "return_window_ends_at", "updated_at"])
    shipment = _outbound(order)
    if shipment is not None and shipment.status != ShipmentStatus.DELIVERED:
        shipment.status = ShipmentStatus.DELIVERED
        shipment.save(update_fields=["status", "updated_at"])
    for item in order.items.select_related("piece"):
        if item.piece.custody_status in (CustodyStatus.IN_TRANSIT, CustodyStatus.IN_VAULT):
            pieces.move_custody(item.piece, to=CustodyStatus.WITH_BUYER, by=by)
    moved = _move(order, OrderStatus.DELIVERED, verb="delivered", by=by)
    audit.record("delivery_recorded", moved, by=by, changes={"at": at.isoformat(), "how": how})
    return moved


@transaction.atomic
def confirm_delivery(order: Order, *, by: User) -> Order:
    """She says it arrived (``POST /api/v1/orders/{id}/confirm-delivery/``)."""
    order = _locked(order)
    if order.status in (OrderStatus.DELIVERED, OrderStatus.RETURN_REQUESTED, OrderStatus.COMPLETED):
        raise AlreadyDeliveredError()
    if order.status != OrderStatus.SHIPPED:
        raise NotOnItsWayError()
    return _delivered(order, at=timezone.now(), by=by, how="buyer")


@transaction.atomic
def mark_delivered(order: Order, *, by: User, at: datetime | None = None) -> Order:
    """Staff record delivery from the courier's tracking. ``at`` (default now) must be
    after the hand-over and not in the future; a late entry may close the window at once."""
    order = _locked(order)
    if order.status != OrderStatus.SHIPPED:
        if order.delivered_at:
            raise AlreadyDeliveredError()
        raise NotOnItsWayError()
    when = at or timezone.now()
    shipment = _outbound(order)
    handed = shipment.shipped_at if shipment and shipment.shipped_at else order.paid_at
    if when > timezone.now() or (handed and when < handed):
        raise DeliveryTimeInvalidError()
    return _delivered(order, at=when, by=by, how="staff")


@transaction.atomic
def book_collection(
    order: Order, *, by: User, collection_at: datetime, collector_name: str
) -> Shipment:
    """She books when she will come to the vault, and who will collect (build E34)."""
    order = _locked(order)
    if order.delivery_choice != DeliveryChoice.COLLECT_IN_PERSON:
        raise NotCollectingInPersonError()
    if order.status != OrderStatus.PAID:
        if order.delivered_at:
            raise AlreadyDeliveredError()
        raise NotCollectingInPersonError("This order can be booked once it is paid.")
    if collection_at <= timezone.now():
        raise CollectionTimePastError()
    name = " ".join(collector_name.split())
    if not name:
        raise CollectorNameRequiredError()
    shipment = _outbound(order)
    before = audit.snapshot(shipment) if shipment else None
    if shipment is None:
        shipment = Shipment(order=order, direction=ShipmentDirection.VAULT_TO_BUYER)
    shipment.carrier = IN_PERSON
    shipment.booked_collection_at = collection_at
    shipment.booked_agent_name = name
    shipment.currency = order.currency
    shipment.full_clean()
    shipment.save()
    audit.record_saved(shipment, before=before, by=by)
    return shipment


@transaction.atomic
def hand_over_in_person(
    order: Order, *, by: User, collector_name: str, id_checked: bool, note: str = ""
) -> Order:
    """Staff give the pieces to the person she booked, after checking their photo ID.
    The order is delivered now and the 12 hours start."""
    order = _locked(order)
    if order.delivery_choice != DeliveryChoice.COLLECT_IN_PERSON:
        raise NotCollectingInPersonError()
    if order.status != OrderStatus.PAID:
        if order.delivered_at:
            raise AlreadyDeliveredError()
        raise NotCollectingInPersonError("This order isn't paid yet.")
    name = " ".join(collector_name.split())
    if not name:
        raise CollectorNameRequiredError()
    if not id_checked:
        raise IdNotCheckedError()
    shipment = _outbound(order)
    booked = " ".join((shipment.booked_agent_name if shipment else "").split())
    if booked and booked.casefold() != name.casefold():
        raise CollectorMismatchError()
    items = list(order.items.select_related("piece").order_by("position"))
    for item in items:
        if item.piece.custody_status != CustodyStatus.IN_VAULT:
            raise PieceNotInVaultError(
                f"{item.piece.title} is not in the vault, so it can't be handed over yet."
            )
    now = timezone.now()
    if shipment is None:
        shipment = Shipment(
            order=order,
            direction=ShipmentDirection.VAULT_TO_BUYER,
            carrier=IN_PERSON,
            booked_collection_at=now,
            booked_agent_name=name,
            currency=order.currency,
        )
    shipment.collected_by_name = name
    shipment.handover_note = note.strip()
    shipment.collected_at = shipment.shipped_at = now
    shipment.save()
    return _delivered(order, at=now, by=by, how="in_person")


def complete_finished(until: float | None = None) -> dict[str, int]:
    """Make final every delivered order whose 12 hours passed with no return asked
    (a job, every 5 minutes)."""
    done = 0
    due = Order.objects.filter(
        status=OrderStatus.DELIVERED, return_window_ends_at__lte=timezone.now()
    ).order_by("return_window_ends_at")
    for pk in list(due.values_list("pk", flat=True)[:200]):
        if until is not None and time.monotonic() >= until:
            break
        with transaction.atomic():
            order = _locked(Order(pk=pk))
            if order.status != OrderStatus.DELIVERED:
                continue
            order.completed_at = timezone.now()
            order.save(update_fields=["completed_at", "updated_at"])
            _move(order, OrderStatus.COMPLETED, verb="completed", by=None)
        done += 1
    left = Order.objects.filter(
        status=OrderStatus.DELIVERED, return_window_ends_at__lte=timezone.now()
    ).count()
    return {"completed": done, "left": left}

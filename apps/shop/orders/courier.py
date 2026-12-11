"""After payment: the buyer's courier booking and the hand-over at the vault (build E31).

The owners' rule (D24, D51): the buyer books, pays and insures her own courier, which
collects at the vault. She tells us who is coming (``book``); staff check the agent
against her booking, seal the parcel, film the hand-over and record the tracking
number (``hand_over``), and the order is ``shipped``. Every piece leaves the vault in
the same transaction, so the order, the shipment and the pieces never disagree.
"""

from datetime import datetime
from functools import partial

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import transaction
from django.utils import timezone

from apps.inventory.pieces import services as pieces
from apps.inventory.pieces.enums import CustodyStatus
from apps.platform.audit import services as audit
from apps.shop.orders import emails, services, vault_hours
from apps.shop.orders.enums import DeliveryChoice, OrderStatus, ShipmentDirection, ShipmentStatus
from apps.shop.orders.exceptions import (
    AgentNameRequiredError,
    AlreadyHandedOverError,
    CollectionOutsideHoursError,
    CollectionTimePastError,
    CourierAgentMismatchError,
    CourierNotNeededYetError,
    NoCourierBookedError,
    PieceNotInVaultError,
    SealNumberRequiredError,
    SealNumberTooLongError,
    TrackingNumberRequiredError,
    VideoLinkInvalidError,
)
from apps.shop.orders.models import Order, Shipment
from apps.users.accounts.models import User

SEAL_NUMBER_LENGTH = 30


def outbound(order: Order) -> Shipment | None:
    """The order's shipment to the buyer's courier, if she has booked one."""
    return order.shipments.filter(direction=ShipmentDirection.VAULT_TO_BUYER).first()


@transaction.atomic
def book(
    order: Order,
    *,
    by: User,
    carrier: str,
    collection_at: datetime,
    tracking_number: str = "",
    agent_name: str = "",
) -> Shipment:
    """Record (or change) the buyer's courier booking. Allowed while the order is paid
    and not yet handed over; the collection time must be ahead."""
    order = _locked(order)
    shipment = outbound(order)
    if order.status == OrderStatus.SHIPPED:
        raise AlreadyHandedOverError()
    if order.status != OrderStatus.PAID or order.delivery_choice != DeliveryChoice.BUYER_COURIER:
        raise CourierNotNeededYetError()
    if collection_at <= timezone.now():
        raise CollectionTimePastError()
    if not vault_hours.is_open_at(collection_at):
        raise CollectionOutsideHoursError(vault_hours.outside_hours_message(collection_at))
    before = audit.snapshot(shipment) if shipment else None
    if shipment is None:
        shipment = Shipment(order=order, direction=ShipmentDirection.VAULT_TO_BUYER)
    shipment.carrier = carrier.strip()
    shipment.tracking_number = tracking_number.strip()
    shipment.booked_collection_at = collection_at
    shipment.booked_agent_name = agent_name.strip()
    shipment.currency = order.currency
    shipment.full_clean()
    shipment.save()
    audit.record_saved(shipment, before=before, by=by)
    saved = shipment.pk
    transaction.on_commit(lambda: emails.send_courier_booked(saved))  # E46: "a copy"
    return shipment


@transaction.atomic
def hand_over(
    order: Order,
    *,
    by: User,
    agent_name: str,
    seal_number: str,
    tracking_number: str = "",
    note: str = "",
    video_url: str = "",
) -> Order:
    """Staff hand the order to the buyer's courier: checks the agent against her
    booking, records the seal, moves every piece out of the vault, and the order to
    ``shipped``. The "on its way" email goes after the commit."""
    order = _locked(order)
    shipment = outbound(order)
    if order.status == OrderStatus.SHIPPED:
        raise AlreadyHandedOverError()
    if order.status != OrderStatus.PAID:
        raise CourierNotNeededYetError()
    if order.delivery_choice == DeliveryChoice.COLLECT_IN_PERSON:  # build E34
        raise CourierNotNeededYetError(
            "She is collecting in person: use \u201cHand over in person\u2026\u201d."
        )
    if shipment is None:
        raise NoCourierBookedError()
    agent, seal = " ".join(agent_name.split()), seal_number.strip()
    tracking = tracking_number.strip() or shipment.tracking_number
    _check(shipment, agent=agent, seal=seal, tracking=tracking, video_url=video_url.strip())
    items = list(order.items.select_related("piece").order_by("position"))
    for item in items:
        if item.piece.custody_status != CustodyStatus.IN_VAULT:
            raise PieceNotInVaultError(
                f"{item.piece.title} is not in the vault, so this order can't be handed over yet."
            )
    for item in items:
        pieces.move_custody(item.piece, to=CustodyStatus.IN_TRANSIT, by=by)
    now = timezone.now()
    before = audit.snapshot(shipment)
    shipment.collected_by_name = agent
    shipment.seal_number = seal
    shipment.tracking_number = tracking
    shipment.handover_note = note.strip()
    shipment.handover_video_url = video_url.strip()
    shipment.collected_at = shipment.shipped_at = now
    shipment.status = ShipmentStatus.IN_TRANSIT
    shipment.save()
    audit.record(
        "handed_over", shipment, by=by, changes=audit.difference(before, audit.snapshot(shipment))
    )
    services.mark_shipped(order, by=by)
    transaction.on_commit(partial(emails.send_shipped_notice, shipment.pk))
    return order


def _check(shipment: Shipment, *, agent: str, seal: str, tracking: str, video_url: str) -> None:
    if not agent:
        raise AgentNameRequiredError()
    if not seal:
        raise SealNumberRequiredError()
    if len(seal) > SEAL_NUMBER_LENGTH:
        raise SealNumberTooLongError()
    if not tracking:
        raise TrackingNumberRequiredError()
    booked = " ".join(shipment.booked_agent_name.split())
    if booked and booked.casefold() != agent.casefold():
        raise CourierAgentMismatchError()
    if video_url:
        try:
            URLValidator(schemes=["https", "http"])(video_url)
        except ValidationError:
            raise VideoLinkInvalidError() from None


def _locked(order: Order) -> Order:
    return Order.objects.select_for_update(of=("self",)).get(pk=order.pk)

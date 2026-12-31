"""A seller's sold bag goes from her home to the buyer (build E75; ML handoff step 7,
"Ship it"; screens-for-design "Shipping").

The rules, from the ML engineer's written spec (the Figma has no screens for this yet):

- A bag still with its seller (listing ``from_home``) is bought on its own: one piece per
  order, delivery ``seller_ships`` to the buyer's address. It never shares a checkout with
  vault pieces, which leave from Illinois a different way (``check_bag``).
- When the payment arrives the order gets ``ship_by``: the end (23:59, Chicago time) of
  the ``SELLER_SHIP_WORKING_DAYS``-th working day (Monday to Friday) after the sale. US
  holidays are not counted yet. The seller is emailed at once ("You've sold it: send it
  by …"), and again a day before the deadline if it hasn't gone.
- She books an independent courier herself (UPS, FedEx, USPS or another), pays for it,
  declares the bag's full value, and enters the courier and tracking number
  (``mark_sent``). The order is ``shipped``, the bag ``in_transit``, and the buyer gets
  the "on its way" email with the tracking number.
- Not sent by ``ship_by``: the order is refunded in full and the buyer told
  (``refund_unsent``, a job). The bag isn't put back on sale. Charging her the failed-sale
  fee waits for the Stripe sandbox (her card is already saved, E58).
- Delivered as for every order: the buyer presses "It arrived" (or staff mark it from the
  tracking), then the 12-hour return window, then the sale is final (``delivery.py``).
  The buyer's arrival check (fingerprint, LegitApp) and paying the seller come later.

Only the seller sees the buyer's name and address, and only while the bag still has to
reach her (paid or shipped).
"""

import logging
import re
import time
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.inventory.pieces import services as pieces
from apps.inventory.pieces.enums import CustodyStatus
from apps.platform.audit import services as audit
from apps.shop.listings.enums import Fulfilment
from apps.shop.listings.models import Listing
from apps.shop.orders import address_copy
from apps.shop.orders.enums import (
    DeliveryChoice,
    OrderStatus,
    RefundReason,
    RefundScope,
    ShipmentDirection,
    ShipmentStatus,
)
from apps.shop.orders.exceptions import (
    CarrierInvalidError,
    DeliveryChoiceNotAvailableError,
    NothingToSendError,
    NotYoursToSendError,
    SellerPieceOnItsOwnError,
    TrackingNumberInvalidError,
)
from apps.shop.orders.models import Order, Shipment
from apps.users.accounts.models import User

logger = logging.getLogger(__name__)

# The couriers the "Ship it" screen links to (US); "other" takes a typed name.
CARRIERS: dict[str, tuple[str, str]] = {
    "ups": ("UPS", "https://www.ups.com/track?tracknum={number}"),
    "fedex": ("FedEx", "https://www.fedex.com/fedextrack/?trknbr={number}"),
    "usps": ("USPS", "https://tools.usps.com/go/TrackConfirmAction?tLabels={number}"),
}
TRACKING = re.compile(r"^[A-Z0-9]{6,40}$")
REMIND_BEFORE = timedelta(hours=24)
# While the bag still has to reach her: the seller may see where it goes.
TO_SEND_OR_ON_ITS_WAY = (OrderStatus.PAID, OrderStatus.SHIPPED)


# ---------- Checkout ----------


def check_bag(listings: list[Listing], delivery_choice: str) -> None:
    """A seller's bag is bought on its own and sent by her; nothing else is."""
    from_home = [listing for listing in listings if listing.fulfilment == Fulfilment.FROM_HOME]
    if from_home and len(listings) > 1:
        raise SellerPieceOnItsOwnError(
            f"{from_home[0].piece.title} comes straight from its seller, so it's paid for on "
            "its own. Keep only it in your bag to pay, then buy the rest separately."
        )
    if from_home and delivery_choice != DeliveryChoice.SELLER_SHIPS:
        raise DeliveryChoiceNotAvailableError(
            f"{from_home[0].piece.title} is sent to you by its seller: choose delivery to "
            "your address."
        )
    if not from_home and delivery_choice == DeliveryChoice.SELLER_SHIPS:
        raise DeliveryChoiceNotAvailableError(
            "Pieces in our vault can't be sent by a seller. Choose another way to receive them."
        )


# ---------- The deadline ----------


def ship_by_from(sold_at: datetime) -> datetime:
    """The end of the n-th working day (Monday to Friday, Chicago) after ``sold_at``."""
    zone = ZoneInfo(settings.VAULT_TIMEZONE)
    day: date = timezone.localtime(sold_at, zone).date()
    left = settings.SELLER_SHIP_WORKING_DAYS
    while left:
        day += timedelta(days=1)
        if day.weekday() < 5:
            left -= 1
    return datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=zone)


def on_paid(order: Order) -> None:
    """Called inside the payment's transaction: set the deadline and tell the seller."""
    if order.delivery_choice != DeliveryChoice.SELLER_SHIPS:
        return
    order.ship_by = ship_by_from(order.paid_at or timezone.now())
    order.save(update_fields=["ship_by", "updated_at"])
    from apps.shop.orders import seller_emails

    transaction.on_commit(partial(seller_emails.send_sold, order.pk))


# ---------- Her sales ----------


def her_sales(seller: User) -> QuerySet[Order]:
    """Every paid order of a bag she sends herself, newest first."""
    return (
        Order.objects.filter(
            delivery_choice=DeliveryChoice.SELLER_SHIPS,
            items__seller=seller,
            paid_at__isnull=False,
        )
        .select_related("buyer")
        .prefetch_related("items__piece", "shipments")
        .distinct()
        .order_by("-paid_at")
    )


def her_sale(seller: User, order_id: Any) -> Order:
    found = her_sales(seller).filter(pk=order_id).first()
    if found is None:
        raise NotYoursToSendError()
    return found


def sent_shipment(order: Order) -> Shipment | None:
    for shipment in order.shipments.all():
        if shipment.direction == ShipmentDirection.OWNER_TO_BUYER:
            return shipment
    return None


def tracking_url(shipment: Shipment) -> str:
    """The courier's tracking page for a known courier, else ""."""
    for name, url in CARRIERS.values():
        if shipment.carrier == name and shipment.tracking_number:
            return url.format(number=shipment.tracking_number)
    return ""


def ship_to(order: Order) -> dict[str, str] | None:
    """The buyer's name and address, only while the bag still has to reach her."""
    if order.status not in TO_SEND_OR_ON_ITS_WAY:
        return None
    parts = address_copy.read(order.shipping_address)
    if parts is None:
        return None
    return {key: parts[key] for key in address_copy.PARTS if key != "phone"}


def state(order: Order) -> str:
    """What the sale needs, in one word: ``to_send``, ``sent``, ``delivered``, ``done``,
    ``cancelled`` (refunded or otherwise closed before it went)."""
    if order.status == OrderStatus.PAID:
        return "to_send"
    if order.status == OrderStatus.SHIPPED:
        return "sent"
    if order.status in (OrderStatus.DELIVERED, OrderStatus.RETURN_REQUESTED):
        return "delivered"
    if order.status == OrderStatus.COMPLETED:
        return "done"
    return "cancelled"


# ---------- Sending it ----------


def _carrier(code: str, other_name: str) -> str:
    code = code.strip().lower()
    if code in CARRIERS:
        return CARRIERS[code][0]
    name = " ".join(other_name.split())
    if code == "other" and 2 <= len(name) <= 40:
        return name
    raise CarrierInvalidError()


@transaction.atomic
def mark_sent(
    order: Order, *, by: User, carrier: str, tracking_number: str, carrier_name: str = ""
) -> Order:
    """She has handed the bag to her courier: record it and tell the buyer."""
    from apps.shop.orders.services import _locked, _move

    current = _locked(order)
    item = current.items.select_related("piece").filter(seller=by).first()
    if item is None or current.delivery_choice != DeliveryChoice.SELLER_SHIPS:
        raise NotYoursToSendError()
    if current.status != OrderStatus.PAID:
        raise NothingToSendError()
    name = _carrier(carrier, carrier_name)
    number = re.sub(r"[\s-]", "", tracking_number).upper()
    if not TRACKING.match(number):
        raise TrackingNumberInvalidError()
    now = timezone.now()
    shipment = Shipment.objects.create(
        order=current,
        direction=ShipmentDirection.OWNER_TO_BUYER,
        arranged_by="seller",
        carrier=name,
        tracking_number=number,
        booked_collection_at=now,
        currency=current.currency,
        status=ShipmentStatus.IN_TRANSIT,
        collected_at=now,
        shipped_at=now,
    )
    audit.record_saved(shipment, before=None, by=by)
    if item.piece.custody_status == CustodyStatus.WITH_OWNER:
        pieces.move_custody(item.piece, to=CustodyStatus.IN_TRANSIT, by=by)
    moved = _move(current, OrderStatus.SHIPPED, verb="shipped", by=by)
    from apps.shop.orders import emails

    transaction.on_commit(partial(emails.send_shipped_notice, shipment.pk))
    return moved


# ---------- Jobs ----------


def unsent_due() -> QuerySet[Order]:
    return Order.objects.filter(
        delivery_choice=DeliveryChoice.SELLER_SHIPS,
        status=OrderStatus.PAID,
        ship_by__lte=timezone.now(),
    ).order_by("ship_by")


def refund_unsent(until: float | None = None) -> dict[str, int]:
    """Refund every seller's sale not sent by its deadline (a job). The buyer gets the
    "refund sent" email; the seller is told her sale was cancelled."""
    from apps.shop.orders import refunds, seller_emails

    done = failed = 0
    for pk in list(unsent_due().values_list("pk", flat=True)[:50]):
        if until is not None and time.monotonic() >= until:
            break
        order = Order.objects.get(pk=pk)
        try:
            refunds.refund_order(
                order,
                by=None,
                scope=RefundScope.WHOLE,
                reason=RefundReason.SELLER_DID_NOT_SHIP,
                note="Not sent within the working days allowed (automatic).",
            )
        except Exception:
            # Logged as an error, so the error alert tells someone; tried again next run.
            logger.exception("order %s: could not refund the unsent sale", order.order_number)
            failed += 1
            continue
        transaction.on_commit(partial(seller_emails.send_cancelled, order.pk))
        done += 1
    return {"refunded": done, "failed": failed, "left": unsent_due().count() - failed}


def remind_due() -> QuerySet[Order]:
    now = timezone.now()
    return Order.objects.filter(
        delivery_choice=DeliveryChoice.SELLER_SHIPS,
        status=OrderStatus.PAID,
        ship_reminder_sent_at__isnull=True,
        ship_by__gt=now,
        ship_by__lte=now + REMIND_BEFORE,
    ).order_by("ship_by")


def send_reminders(until: float | None = None) -> dict[str, int]:
    """'Send it by tomorrow' to every seller whose deadline is within a day (a job)."""
    from apps.shop.orders import seller_emails

    sent = 0
    for pk in list(remind_due().values_list("pk", flat=True)[:100]):
        if until is not None and time.monotonic() >= until:
            break
        sent += seller_emails.send_reminder(pk)
    return {"sent": sent, "left": remind_due().count()}

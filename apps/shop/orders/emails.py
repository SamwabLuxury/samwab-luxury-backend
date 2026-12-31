"""Order emails: the confirmation (build E21), "on its way" (build E31) and "refund
sent" (build E33, Figma Email 06).

Sent once per order, after the payment that makes it ``paid`` is saved
(``transaction.on_commit``), so an email never goes out for a change that was rolled
back. ``confirmation_sent_at`` is claimed before sending and released if the send
fails, so a repeated Stripe notice cannot send it twice, and a mail outage leaves the
order ready for ``python manage.py send_order_confirmations``. A failed send is
logged; it never touches the payment.
"""

import logging
import time
from typing import Any

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

from apps.platform.core import emails as core_emails
from apps.shop.orders.enums import OrderStatus, ShipmentDirection
from apps.shop.orders.models import Order, OrderRefund, OrderReturn, Shipment
from apps.shop.orders.tax_places import place_name

logger = logging.getLogger(__name__)


def deliver(message: EmailMultiAlternatives) -> None:
    """Hand the message to the mailer (Resend on the live site). Tests replace this."""
    message.send()


def render_confirmation(order: Order) -> tuple[str, str, str]:
    """Subject, plain text and HTML of an order's confirmation (Figma Email 01)."""
    payment = order.payments.filter(status="succeeded").exclude(paid_with="").first()
    items = list(order.items.select_related("piece").order_by("position"))
    rows = [{"label": item.piece.title, "value": order.money(item.price_minor)} for item in items]
    if order.tax_minor:
        where = f" · {place_name(order.tax_region)}" if order.tax_region else ""
        rows.append({"label": f"Sales tax{where}", "value": order.money(order.tax_minor)})
    paid_with = payment.paid_with if payment else ""
    rows.append(
        {
            "label": f"Paid today · {paid_with}" if paid_with else "Paid today",
            "value": order.money(order.total_minor),
        }
    )
    context: dict[str, Any] = {
        "order": order,
        "pieces": len(items),
        "first_name": order.buyer.first_name,
        "preheader": f"Order {order.order_number} · paid. Book your courier on your order page.",
        "eyebrow": f"Order {order.order_number}",
        "heading": "Your order is confirmed.",
        "hero_url": core_emails.photo_url(items[0].piece) if items else "",
        "hero_alt": items[0].piece.title if items else "",
        "button_url": _order_url(order),
        "button_label": "Book your courier",
        "rows": rows,
    }
    subject = f"Your Samwab order {order.order_number} is confirmed"
    text, html = core_emails.render("orders/confirmation", context)
    return subject, text, html


def _order_url(order: Order) -> str:
    return str(settings.ORDER_PAGE_URL.format(order_id=order.pk, order_number=order.order_number))


def send_confirmation(order_id: Any) -> bool:
    """Send the confirmation if the order is paid and it has not gone yet.

    Returns True when this call sent it.
    """
    claimed = Order.objects.filter(
        pk=order_id, status=OrderStatus.PAID, confirmation_sent_at__isnull=True
    ).update(confirmation_sent_at=timezone.now())
    if not claimed:
        return False
    order = Order.objects.select_related("buyer").get(pk=order_id)
    subject, text, html = render_confirmation(order)
    message = EmailMultiAlternatives(
        subject,
        text,
        settings.DEFAULT_FROM_EMAIL,
        [order.buyer.email],
        reply_to=[settings.SUPPORT_EMAIL] if settings.SUPPORT_EMAIL else None,
    )
    message.attach_alternative(html, "text/html")
    try:
        deliver(message)
    except Exception:  # a mail outage must never undo a payment; it is logged loudly
        logger.exception(
            "order %s: could not send the confirmation email; run send_order_confirmations later",
            order.order_number,
        )
        Order.objects.filter(pk=order_id).update(confirmation_sent_at=None)
        return False
    return True


def send_waiting(until: float | None = None) -> tuple[int, int]:
    """Send every confirmation a mail outage held back (oldest first): how many went,
    and how many are still waiting. ``until`` (a ``time.monotonic()`` value, build
    E30): stop before the next email once it has passed."""
    sent = 0
    for pk in list(unsent_confirmations().values_list("pk", flat=True)):
        if until is not None and time.monotonic() >= until:
            break
        sent += send_confirmation(pk)
    return sent, unsent_confirmations().count()


def unsent_confirmations() -> Any:
    """Paid orders whose confirmation has not gone out (oldest first)."""
    return Order.objects.filter(
        status=OrderStatus.PAID, confirmation_sent_at__isnull=True
    ).order_by("paid_at", "id")


# ---------- "On its way" (build E31) ----------


def render_shipped(shipment: Shipment) -> tuple[str, str, str]:
    """Subject, plain text and HTML of the "on its way" email (Figma Email 02's frame)."""
    order = shipment.order
    items = list(order.items.select_related("piece").order_by("position"))
    from_seller = shipment.direction == ShipmentDirection.OWNER_TO_BUYER  # build E75
    context: dict[str, Any] = {
        "order": order,
        "shipment": shipment,
        "from_seller": from_seller,
        "first_name": order.buyer.first_name,
        "titles": [item.piece.title for item in items],
        "preheader": f"The seller sent order {order.order_number} today."
        if from_seller
        else f"Order {order.order_number} was handed to your courier today.",
        "eyebrow": f"Order {order.order_number}",
        "heading": "Your order is on its way.",
        "hero_url": core_emails.photo_url(items[0].piece) if items else "",
        "hero_alt": items[0].piece.title if items else "",
        "button_url": _order_url(order),
        "button_label": "Track the order",
        "rows": [
            {"label": "Courier", "value": shipment.carrier},
            {"label": "Tracking number", "value": shipment.tracking_number},
            {"label": "Collected by", "value": shipment.collected_by_name},
            {"label": "Seal number", "value": shipment.seal_number},
            {"label": "Hand-over", "value": "Filmed"},
        ],
    }
    if from_seller:
        context["rows"] = [
            {"label": "Courier", "value": shipment.carrier},
            {"label": "Tracking number", "value": shipment.tracking_number},
            {"label": "Sent by", "value": "The seller, from their home"},
        ]
    subject = f"Your Samwab order {order.order_number} is on its way"
    text, html = core_emails.render("orders/shipped", context)
    return subject, text, html


def send_shipped_notice(shipment_id: Any) -> bool:
    """Send "on its way" once, after the hand-over is saved: claimed first, released if
    the send fails (the jobs then retry it). Returns True when this call sent it."""
    claimed = Shipment.objects.filter(
        pk=shipment_id, shipped_at__isnull=False, notice_sent_at__isnull=True
    ).update(notice_sent_at=timezone.now())
    if not claimed:
        return False
    shipment = Shipment.objects.select_related("order__buyer").get(pk=shipment_id)
    subject, text, html = render_shipped(shipment)
    message = EmailMultiAlternatives(
        subject,
        text,
        settings.DEFAULT_FROM_EMAIL,
        [shipment.order.buyer.email],
        reply_to=[settings.SUPPORT_EMAIL] if settings.SUPPORT_EMAIL else None,
    )
    message.attach_alternative(html, "text/html")
    try:
        deliver(message)
    except Exception:  # a mail outage never undoes a hand-over; the jobs retry it
        logger.exception(
            "order %s: could not send the on-its-way email; the jobs will try again",
            shipment.order.order_number,
        )
        Shipment.objects.filter(pk=shipment_id).update(notice_sent_at=None)
        return False
    return True


def send_waiting_shipped_notices(until: float | None = None) -> tuple[int, int]:
    """Send every "on its way" email a mail outage held back: how many went, how many
    are still waiting; ``until`` as in ``send_waiting``."""
    sent = 0
    for pk in list(unsent_shipped_notices().values_list("pk", flat=True)):
        if until is not None and time.monotonic() >= until:
            break
        sent += send_shipped_notice(pk)
    return sent, unsent_shipped_notices().count()


def unsent_shipped_notices() -> Any:
    """Handed-over shipments whose "on its way" email has not gone (oldest first)."""
    return Shipment.objects.filter(shipped_at__isnull=False, notice_sent_at__isnull=True).order_by(
        "shipped_at", "id"
    )


# ---------- "Refund sent" (build E33, Figma Email 06) ----------


def render_refund(made: OrderRefund) -> tuple[str, str, str]:
    """Subject, plain text and HTML of the "refund sent" email."""
    order = made.order
    amount = str(made.money(made.amount_minor))
    pieces = [item.piece for item in made.items.select_related("piece").order_by("position")]
    paid_with = made.money_back.payment.paid_with or "the card you paid with"
    rows: list[dict[str, str]] = [{"label": "Piece", "value": piece.title} for piece in pieces]
    rows += [
        {"label": "Refunded", "value": amount},
        {"label": "To", "value": paid_with},
        {"label": "When it shows on your card", "value": "Usually 5 to 10 working days"},
    ]
    context: dict[str, Any] = {
        "order": order,
        "made": made,
        "amount": amount,
        "titles": [piece.title for piece in pieces],
        "paid_with": made.money_back.payment.paid_with,
        "first_name": order.buyer.first_name,
        "preheader": f"We\u2019ve refunded {amount} for order {order.order_number}.",
        "eyebrow": f"Refund \u00b7 order {order.order_number}",
        "heading": "You\u2019ve been refunded.",
        "hero_url": core_emails.photo_url(pieces[0]) if pieces else "",
        "hero_alt": pieces[0].title if pieces else "",
        "button_url": settings.MY_VAULT_URL,
        "button_label": "Back to My Vault",
        "rows": rows,
    }
    subject = f"You\u2019ve been refunded {amount}"
    text, html = core_emails.render("orders/refunded", context)
    return subject, text, html


def send_refund_notice(refund_id: Any) -> bool:
    """Send "refund sent" once the money has gone (Stripe said "succeeded"): claimed
    first, released if the send fails (the jobs then retry). True when this call sent it."""
    claimed = OrderRefund.objects.filter(
        pk=refund_id, money_back__status="succeeded", notice_sent_at__isnull=True
    ).update(notice_sent_at=timezone.now())
    if not claimed:
        return False
    made = OrderRefund.objects.select_related("order__buyer", "money_back__payment").get(
        pk=refund_id
    )
    subject, text, html = render_refund(made)
    message = EmailMultiAlternatives(
        subject,
        text,
        settings.DEFAULT_FROM_EMAIL,
        [made.order.buyer.email],
        reply_to=[settings.SUPPORT_EMAIL] if settings.SUPPORT_EMAIL else None,
    )
    message.attach_alternative(html, "text/html")
    try:
        deliver(message)
    except Exception:  # a mail outage never undoes a refund; the jobs retry it
        logger.exception(
            "order %s: could not send the refund email; the jobs will try again",
            made.order.order_number,
        )
        OrderRefund.objects.filter(pk=refund_id).update(notice_sent_at=None)
        return False
    return True


def send_waiting_refund_notices(until: float | None = None) -> tuple[int, int]:
    """Send every "refund sent" email a mail outage held back."""
    sent = 0
    for pk in list(unsent_refund_notices().values_list("pk", flat=True)):
        if until is not None and time.monotonic() >= until:
            break
        sent += send_refund_notice(pk)
    return sent, unsent_refund_notices().count()


def unsent_refund_notices() -> Any:
    """Refunds Stripe has sent whose email has not gone (oldest first)."""
    return OrderRefund.objects.filter(
        money_back__status="succeeded", notice_sent_at__isnull=True
    ).order_by("id")


# ---------- "Your courier booking" (build E46: "We have emailed you a copy.") ----------


def render_courier_booked(shipment: Shipment) -> tuple[str, str, str]:
    from apps.shop.orders import vault_hours

    order = shipment.order
    items = list(order.items.select_related("piece").order_by("position"))
    local = shipment.booked_collection_at.astimezone(vault_hours.zone())
    pickup = f"{local:%a} {local.day} {local:%b}, {local:%H:%M}"
    context: dict[str, Any] = {
        "order": order,
        "first_name": order.buyer.first_name,
        "titles": [item.piece.title for item in items],
        "carrier": shipment.carrier,
        "pickup": pickup,
        "vault": str(settings.VAULT_NAME),
        "agent_name": shipment.booked_agent_name,
        "address": vault_address_lines(),
        "hours": vault_hours.hours_text(),
        "preheader": f"{shipment.carrier} collects on {pickup}.",
        "eyebrow": f"Order {order.order_number}",
        "heading": "Your courier is booked.",
        "hero_url": core_emails.photo_url(items[0].piece) if items else "",
        "hero_alt": items[0].piece.title if items else "",
        "button_url": _order_url(order),
        "button_label": "See your booking",
        "rows": [
            {"label": "Courier", "value": shipment.carrier},
            {"label": "Pickup", "value": pickup},
            {"label": "Tracking number", "value": shipment.tracking_number or "Not given yet"},
            {"label": "Person collecting", "value": shipment.booked_agent_name or "Not given yet"},
        ],
    }
    subject = f"Your courier booking for order {order.order_number}"
    text, html = core_emails.render("orders/courier_booked", context)
    return subject, text, html


def send_courier_booked(shipment_id: Any) -> bool:
    """A copy of her booking, after each save. A mail outage never undoes the booking
    (logged; she sees the booking on her order page)."""
    shipment = Shipment.objects.select_related("order__buyer").filter(pk=shipment_id).first()
    if shipment is None or shipment.booked_collection_at is None:
        return False
    subject, text, html = render_courier_booked(shipment)
    message = EmailMultiAlternatives(
        subject,
        text,
        settings.DEFAULT_FROM_EMAIL,
        [shipment.order.buyer.email],
        reply_to=[settings.SUPPORT_EMAIL] if settings.SUPPORT_EMAIL else None,
    )
    message.attach_alternative(html, "text/html")
    try:
        deliver(message)
    except Exception:
        logger.exception(
            "order %s: could not send the courier booking copy", shipment.order.order_number
        )
        return False
    return True


# ---------- Returns (build E34, Figma Emails 04 and 05) ----------


def vault_address_lines() -> list[str]:
    """The vault's address as lines, or [] while it is not set."""
    a = settings.VAULT_ADDRESS
    if not (a["line1"] and a["city"] and a["postal_code"]):
        return []
    lines = [a["line1"], a["line2"], f"{a['city']}, {a['region']} {a['postal_code']}"]
    return [line for line in lines if line]


def render_return(made: OrderReturn) -> tuple[str, str, str]:
    """Subject, text and HTML of the email for the return's current step."""
    order = made.order
    pieces = [item.piece for item in order.items.select_related("piece").order_by("position")]
    titles = ", ".join(piece.title for piece in pieces)
    total = str(order.money(order.total_minor))
    rows = [{"label": "Piece", "value": piece.title} for piece in pieces]
    rows.append({"label": "Return reference", "value": made.reference})
    address = vault_address_lines()
    if made.status == "claim_sent":
        kind, subject, heading = "claim", "We have your claim", "We have your claim."
        preheader = "A person is reading it now. We\u2019ll write back with what happens next."
        eyebrow = f"Claim \u00b7 order {order.order_number}"
        button = "See your claim"
    elif made.status == "declined":
        kind, subject, heading = "declined", "About your claim", "About your claim."
        preheader = f"We\u2019ve read your claim for order {order.order_number}."
        eyebrow = f"Claim \u00b7 order {order.order_number}"
        button = "See your order"
    else:  # started: a change of mind, or an accepted claim
        kind = "accepted" if made.claim_accepted else "started"
        subject = "Your return has started"
        heading = "Your return has started."
        preheader = f"{titles} \u00b7 send it back with your courier."
        eyebrow = f"Return \u00b7 order {order.order_number}"
        button = "See your return"
        rows.append({"label": "Refund", "value": f"{total}, once it\u2019s checked"})
        rows.append({"label": "Return shipping", "value": "To be confirmed"})
    context: dict[str, Any] = {
        "order": order,
        "made": made,
        "kind": kind,
        "titles": titles,
        "total": total,
        "address": address,
        "vault": settings.VAULT_NAME,
        "first_name": order.buyer.first_name,
        "preheader": preheader,
        "eyebrow": eyebrow,
        "heading": heading,
        "hero_url": core_emails.photo_url(pieces[0]) if pieces else "",
        "hero_alt": pieces[0].title if pieces else "",
        "button_url": _order_url(order),
        "button_label": button,
        "rows": rows,
    }
    text, html = core_emails.render("orders/return", context)
    return subject, text, html


def send_return_notice(return_id: Any) -> bool:
    """Email her the return's current step, once (claimed first, released on failure)."""
    claimed = OrderReturn.objects.filter(pk=return_id, notice_sent_at__isnull=True).update(
        notice_sent_at=timezone.now()
    )
    if not claimed:
        return False
    made = OrderReturn.objects.select_related("order__buyer").get(pk=return_id)
    subject, text, html = render_return(made)
    message = EmailMultiAlternatives(
        subject,
        text,
        settings.DEFAULT_FROM_EMAIL,
        [made.order.buyer.email],
        reply_to=[settings.SUPPORT_EMAIL] if settings.SUPPORT_EMAIL else None,
    )
    message.attach_alternative(html, "text/html")
    try:
        deliver(message)
    except Exception:  # never undoes the return; the jobs retry it
        logger.exception(
            "order %s: could not send the return email; the jobs will try again",
            made.order.order_number,
        )
        OrderReturn.objects.filter(pk=return_id).update(notice_sent_at=None)
        return False
    return True


def send_waiting_return_notices(until: float | None = None) -> tuple[int, int]:
    """Send return emails a mail outage held back."""
    waiting = OrderReturn.objects.filter(notice_sent_at__isnull=True).order_by("id")
    sent = 0
    for pk in list(waiting.values_list("pk", flat=True)):
        if until is not None and time.monotonic() >= until:
            break
        sent += send_return_notice(pk)
    return sent, OrderReturn.objects.filter(notice_sent_at__isnull=True).count()

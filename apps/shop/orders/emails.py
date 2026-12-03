"""Order emails: the confirmation (build E21) and "on its way" (build E31).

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
from django.template.loader import render_to_string
from django.utils import timezone

from apps.shop.orders.enums import OrderStatus
from apps.shop.orders.models import Order, Shipment

logger = logging.getLogger(__name__)


def deliver(message: EmailMultiAlternatives) -> None:
    """Hand the message to the mailer (Resend on the live site). Tests replace this."""
    message.send()


def render_confirmation(order: Order) -> tuple[str, str, str]:
    """Subject, plain text and HTML of an order's confirmation."""
    payment = order.payments.filter(status="succeeded").exclude(paid_with="").first()
    context: dict[str, Any] = {
        "order": order,
        "lines": [
            {"title": item.piece.title, "price": order.money(item.price_minor)}
            for item in order.items.select_related("piece").order_by("position")
        ],
        "paid_with": payment.paid_with if payment else "",
        "first_name": order.buyer.first_name,
        "tax": order.money(order.tax_minor) if order.tax_minor else None,
        "total": order.money(order.total_minor),
        "order_url": settings.ORDER_PAGE_URL.format(
            order_id=order.pk, order_number=order.order_number
        ),
        "company": settings.COMPANY_LEGAL_NAME,
        "support_email": settings.SUPPORT_EMAIL,
    }
    subject = f"Your Samwab order {order.order_number} is confirmed"
    return (
        subject,
        render_to_string("orders/confirmation.txt", context),
        render_to_string("orders/confirmation.html", context),
    )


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
    """Subject, plain text and HTML of the "on its way" email."""
    order = shipment.order
    context: dict[str, Any] = {
        "order": order,
        "shipment": shipment,
        "titles": [
            item.piece.title for item in order.items.select_related("piece").order_by("position")
        ],
        "first_name": order.buyer.first_name,
        "order_url": settings.ORDER_PAGE_URL.format(
            order_id=order.pk, order_number=order.order_number
        ),
        "company": settings.COMPANY_LEGAL_NAME,
        "support_email": settings.SUPPORT_EMAIL,
    }
    subject = f"Your Samwab order {order.order_number} is on its way"
    return (
        subject,
        render_to_string("orders/shipped.txt", context),
        render_to_string("orders/shipped.html", context),
    )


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

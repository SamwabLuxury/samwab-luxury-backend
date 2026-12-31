"""Emails to a seller about her sold bag (build E75): "You've sold it: send it by …",
"Send it by tomorrow", and "Your sale was cancelled" when the deadline passed.

The first two are claimed before sending (``seller_told_at``, ``ship_reminder_sent_at``)
and released if the send fails, so each goes once; the jobs retry "You've sold it".
None carries the buyer's address: the button opens the "Ship it" page, where she signs in.
"""

import logging
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from apps.platform.core import emails as core_emails
from apps.shop.orders.models import Order

logger = logging.getLogger(__name__)


def ship_page_url(order: Order) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/sell/sales/{order.pk}"


def _deadline(order: Order) -> str:
    if order.ship_by is None:
        return ""
    local = timezone.localtime(order.ship_by, ZoneInfo(settings.VAULT_TIMEZONE))
    return f"{local:%A %d %B}, 11:59 pm Chicago time"


def _context(order: Order, **values: Any) -> tuple[Any, dict[str, Any]]:
    item = order.items.select_related("piece", "seller").get()
    context: dict[str, Any] = {
        "order": order,
        "title": item.piece.title,
        "first_name": item.seller.first_name,
        "deadline": _deadline(order),
        "eyebrow": f"Sale {order.order_number}",
        "hero_url": core_emails.photo_url(item.piece),
        "hero_alt": item.piece.title,
        "button_url": ship_page_url(order),
        "button_label": "Ship it",
        "rows": [
            {"label": "Send it by", "value": _deadline(order)},
            {"label": "You receive", "value": str(order.money(item.seller_share_minor))},
        ],
        **values,
    }
    return item.seller, context


def _send(order: Order, subject: str, template: str, **values: Any) -> None:
    seller, context = _context(order, **values)
    core_emails.compose(subject, template, context, [seller.email]).send()


def send_sold(order_id: Any) -> bool:
    """ "You've sold it", once. True when this call sent it."""
    claimed = Order.objects.filter(pk=order_id, seller_told_at__isnull=True).update(
        seller_told_at=timezone.now()
    )
    if not claimed:
        return False
    order = Order.objects.get(pk=order_id)
    title = order.items.select_related("piece").get().piece.title
    try:
        _send(
            order,
            f"You've sold your {title}: send it by {_deadline(order).split(',')[0]}",
            "orders/seller_sold",
            heading="You've sold it.",
            preheader=f"Send it to the buyer by {_deadline(order)}.",
        )
    except Exception:
        logger.exception("order %s: the 'you've sold it' email failed; retried", order.order_number)
        Order.objects.filter(pk=order_id).update(seller_told_at=None)
        return False
    return True


def send_reminder(order_id: Any) -> bool:
    claimed = Order.objects.filter(pk=order_id, ship_reminder_sent_at__isnull=True).update(
        ship_reminder_sent_at=timezone.now()
    )
    if not claimed:
        return False
    order = Order.objects.get(pk=order_id)
    try:
        _send(
            order,
            f"Reminder: send sale {order.order_number} by {_deadline(order).split(',')[0]}",
            "orders/seller_reminder",
            heading="Send it by tomorrow.",
            preheader=f"The buyer is waiting. Send it by {_deadline(order)}.",
        )
    except Exception:
        logger.exception("order %s: the ship reminder failed; retried", order.order_number)
        Order.objects.filter(pk=order_id).update(ship_reminder_sent_at=None)
        return False
    return True


def send_cancelled(order_id: Any) -> None:
    order = Order.objects.get(pk=order_id)
    try:
        _send(
            order,
            f"Sale {order.order_number} was cancelled",
            "orders/seller_cancelled",
            heading="Your sale was cancelled.",
            preheader="It wasn't sent in time, so the buyer has been refunded.",
            button_label="Your selling desk",
            button_url=f"{settings.FRONTEND_URL.rstrip('/')}/sell",
            rows=[],
        )
    except Exception:
        logger.exception("order %s: the 'sale cancelled' email failed", order.order_number)


def unsent_sold() -> Any:
    """Paid seller sales whose "you've sold it" hasn't gone (a mail outage)."""
    return Order.objects.filter(
        delivery_choice="seller_ships", paid_at__isnull=False, seller_told_at__isnull=True
    )


def send_waiting_sold(until: float | None = None) -> dict[str, int]:
    import time

    sent = 0
    for pk in list(unsent_sold().values_list("pk", flat=True)[:100]):
        if until is not None and time.monotonic() >= until:
            break
        sent += send_sold(pk)
    return {"sent": sent, "left": unsent_sold().count()}

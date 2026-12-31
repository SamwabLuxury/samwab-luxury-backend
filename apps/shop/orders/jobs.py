"""The shop's jobs that run every 30 minutes (build E30; see ``apps/platform/core/jobs``).

Registered in ``OrdersConfig.ready`` in this order: payments are checked before holds
expire, so a buyer who paid in the last minutes is never cancelled; emails go after
both, so an order just found paid gets its confirmation in the same run.
"""

from apps.platform.core.jobs import Counts
from apps.shop.orders import emails, services


def check_waiting_payments(until: float) -> Counts:
    """Ask Stripe about orders still waiting: catches a missed "paid" notice."""
    return {"checked": services.reconcile_pending(until=until)}


def free_expired_holds(until: float) -> Counts:
    """Close unpaid orders past their 15-minute hold, so the pieces are on sale again."""
    freed = services.expire_stale_orders(until=until)
    return {"freed": freed, "left": services.stale_orders().count()}


def send_waiting_confirmations(until: float) -> Counts:
    """Send confirmation emails that a mail outage held back."""
    sent, left = emails.send_waiting(until=until)
    return {"sent": sent, "left": left}


def send_waiting_shipped_emails(until: float) -> Counts:
    """Send "on its way" emails that a mail outage held back (build E31)."""
    sent, left = emails.send_waiting_shipped_notices(until=until)
    return {"sent": sent, "left": left}


def send_waiting_refund_emails(until: float) -> Counts:
    """Send "refund sent" emails that a mail outage held back (build E33)."""
    sent, left = emails.send_waiting_refund_notices(until=until)
    return {"sent": sent, "left": left}


def complete_after_return_window(until: float) -> Counts:
    """Make final the delivered orders whose 12 hours passed (build E34)."""
    from apps.shop.orders import delivery

    return delivery.complete_finished(until=until)


def send_waiting_seller_emails(until: float) -> Counts:
    """Send "you've sold it" emails a mail outage held back, and "send it by tomorrow"
    reminders (build E75)."""
    from apps.shop.orders import seller_emails, seller_shipping

    told = seller_emails.send_waiting_sold(until=until)
    reminded = seller_shipping.send_reminders(until=until)
    return {"sold": told["sent"], "reminded": reminded["sent"], "left": told["left"]}


def refund_unsent_seller_sales(until: float) -> Counts:
    """Refund sales a seller didn't send within 3 working days (build E75)."""
    from apps.shop.orders import seller_shipping

    return seller_shipping.refund_unsent(until=until)


def send_waiting_return_emails(until: float) -> Counts:
    """Send return emails a mail outage held back (build E34)."""
    sent, left = emails.send_waiting_return_notices(until=until)
    return {"sent": sent, "left": left}

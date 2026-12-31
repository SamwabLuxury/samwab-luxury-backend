"""Writes for payments: starting, cancelling and refunding payments, and acting on
what the provider tells us.

Orders call these functions; this module never imports orders. When a payment
changes, the apps that care are told through ``listen`` (orders registers in its
``ready()``), so the payment provider stays a plug-in.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.money.payments.models import Payment, Refund, StripeEvent
from apps.money.payments.providers import get_provider
from apps.money.payments.providers.base import (
    ProviderEvent,
    ProviderPayment,
    TaxAddress,
    TaxQuote,
)
from apps.platform.core.money import Money
from apps.users.accounts.models import User

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PaymentUpdate:
    """A payment of ours and what the provider says about it now."""

    payment: Payment
    seen: ProviderPayment


Listener = Callable[[PaymentUpdate], None]
_listeners: list[Listener] = []


def listen(listener: Listener) -> None:
    """Call ``listener`` whenever one of our payments changes."""
    if listener not in _listeners:
        _listeners.append(listener)


def start_payment(
    *, order: Any, amount: Money, reference: str, key: str, tax_calculation: str = ""
) -> tuple[Payment, str]:
    """Ask the provider for a payment the buyer confirms in the browser.

    ``key`` makes it safe to repeat: the same key never makes a second payment.
    ``tax_calculation`` (from ``quote_tax``) lets the provider record the sales tax.
    Returns the payment and the client secret for the browser.
    """
    seen = get_provider().create_payment(
        amount, reference=reference, idempotency_key=key, tax_calculation=tax_calculation
    )
    payment = Payment.objects.create(
        order=order,
        provider_payment_id=seen.id,
        amount_minor=amount.amount_minor,
        currency=amount.currency,
        status=seen.status,
        idempotency_key=key,
    )
    return payment, seen.client_secret


def quote_tax(amount: Money, *, address: TaxAddress, reference: str, key: str) -> TaxQuote:
    """Sales tax on one item delivered to ``address`` (build E22), from the provider
    (Stripe Tax: only where the company is registered; elsewhere 0)."""
    return get_provider().calculate_tax(
        amount,
        address=address,
        reference=reference,
        tax_code=settings.SALES_TAX_CODE,
        idempotency_key=key,
    )


@transaction.atomic
def payment_changed(provider_payment_id: str, *, source: str) -> Payment | None:
    """Read the payment's current state from the provider and tell the listeners.

    The provider's answer, not the event that woke us, decides: so a repeated,
    late or out-of-order event can never move a payment backwards. Payments that
    are not ours (made in the dashboard, or by ``check_payments``) are ignored.
    """
    payment = (
        Payment.objects.select_for_update(of=("self",))
        .filter(provider_payment_id=provider_payment_id)
        .first()
    )
    if payment is None:
        return None
    seen = get_provider().get_payment(provider_payment_id)
    payment.status = seen.status
    payment.failure_reason = seen.failure_reason[:255]
    payment.paid_with = seen.paid_with[:40] or payment.paid_with
    payment.save(update_fields=["status", "failure_reason", "paid_with", "updated_at"])
    logger.info("payment %s is %s (%s)", payment.provider_payment_id, seen.status, source)
    for listener in _listeners:
        listener(PaymentUpdate(payment, seen))
    return payment


def cancel_payment(payment: Payment) -> ProviderPayment:
    """Cancel at the provider. Raises ``PaymentProviderError`` if it cannot (already paid)."""
    seen = get_provider().cancel_payment(payment.provider_payment_id)
    payment.status = seen.status
    payment.save(update_fields=["status", "updated_at"])
    return seen


def refund(
    payment: Payment,
    *,
    reason: str,
    by: User | None = None,
    amount_minor: int | None = None,
    key: str = "",
) -> Refund:
    """Give money back: the whole payment, or ``amount_minor`` of it (build E33).

    Safe to repeat: the same ``key`` (default: per payment and reason) never refunds
    twice. The provider may answer "pending"; ``refund_changed`` follows it later.
    """
    amount = Money(payment.amount_minor if amount_minor is None else amount_minor, payment.currency)
    done = get_provider().refund_payment(
        payment.provider_payment_id,
        amount,
        idempotency_key=key or f"refund-{payment.pk}-{reason}",
    )
    found, _ = Refund.objects.get_or_create(
        provider_refund_id=done.id,
        defaults={
            "payment": payment,
            "amount_minor": done.amount.amount_minor,
            "currency": done.amount.currency,
            "reason": reason,
            "status": done.status,
            "failure_reason": done.failure_reason[:255],
            "created_by": by,
        },
    )
    logger.warning("refunded %s for %s (%s)", amount, payment.provider_payment_id, reason)
    return found


# ---------- refunds after they start (build E33) ----------

RefundListener = Callable[[Refund], None]
_refund_listeners: list[RefundListener] = []

# Stripe's refund statuses that can still change.
REFUND_STILL_MOVING = ("pending", "requires_action")


def listen_to_refunds(listener: RefundListener) -> None:
    """Call ``listener`` whenever one of our refunds changes status."""
    if listener not in _refund_listeners:
        _refund_listeners.append(listener)


@transaction.atomic
def refund_changed(provider_refund_id: str, *, source: str) -> Refund | None:
    """Read the refund's current state from the provider and, if it moved, tell the
    listeners. As with payments, the provider's answer decides, not the event."""
    found = (
        Refund.objects.select_for_update(of=("self",))
        .filter(provider_refund_id=provider_refund_id)
        .first()
    )
    if found is None:
        return None
    seen = get_provider().get_refund(provider_refund_id)
    if seen.status == found.status:
        return found
    found.status = seen.status
    found.failure_reason = seen.failure_reason[:255]
    found.save(update_fields=["status", "failure_reason", "updated_at"])
    logger.info("refund %s is %s (%s)", provider_refund_id, seen.status, source)
    for listener in _refund_listeners:
        listener(found)
    return found


def check_waiting_refunds(until: float) -> dict[str, int]:
    """Ask the provider about refunds still on their way: catches a missed notice.
    A job (every 30 minutes); a refund it cannot read now is tried on the next run."""
    import time

    checked = 0
    waiting = Refund.objects.filter(status__in=REFUND_STILL_MOVING).order_by("id")
    for row in waiting.values_list("provider_refund_id", flat=True)[:200]:
        if time.monotonic() >= until:
            break
        try:
            refund_changed(row, source="job")
        except Exception:
            logger.exception("refund %s: could not read it now", row)
            continue
        checked += 1
    left = Refund.objects.filter(status__in=REFUND_STILL_MOVING).count()
    return {"checked": checked, "left": left}


def _without_secrets(data: Any) -> Any:
    """Drop every ``client_secret``: it lets anyone finish that payment, and we never need it."""
    if isinstance(data, dict):
        return {k: _without_secrets(v) for k, v in data.items() if k != "client_secret"}
    if isinstance(data, list):
        return [_without_secrets(item) for item in data]
    return data


def record_stripe_event(event: ProviderEvent) -> tuple[StripeEvent, bool]:
    """Store a verified event once. Returns the row and whether it was new.

    Stripe may deliver an event more than once; the event id is the primary key,
    so a repeat changes nothing (Stripe's webhook docs: track event ids).
    """
    return StripeEvent.objects.get_or_create(
        id=event.id,
        defaults={
            "type": event.type,
            "livemode": event.livemode,
            "payload": _without_secrets(event.payload),
        },
    )


def handle_stripe_event(stored: StripeEvent) -> None:
    """Act on a stored event once. If it fails, keep the error and raise, so the
    webhook answers 500 and Stripe sends the event again."""
    if stored.processed_at is not None:
        return
    stored.attempts += 1
    try:
        with transaction.atomic():
            if stored.type.startswith("payment_intent."):
                payment_changed(
                    stored.payload["data"]["object"]["id"], source=f"webhook {stored.id}"
                )
            elif stored.type.startswith("setup_intent."):
                # Build E58: her card for the failed-sale fee was saved (or not).
                from apps.money.payments import payout_setup

                payout_setup.card_setup_changed(stored.payload["data"]["object"]["id"])
            elif stored.type.startswith("identity.verification_session."):
                # Build E59: a seller's ID check moved on.
                from apps.money.payments import identity_check

                identity_check.session_changed(stored.payload["data"]["object"]["id"])
            elif stored.type == "account.updated":
                # Build E58: a seller's payout account changed (sent only if the Stripe
                # endpoint also listens to connected accounts; reading on view covers it).
                from apps.money.payments import payout_setup

                payout_setup.payout_account_changed(stored.payload["data"]["object"]["id"])
            elif stored.type.startswith("charge.dispute."):
                # Build E74: a chargeback opened, moved or was decided.
                from apps.money.payments import disputes

                disputes.dispute_changed(
                    stored.payload["data"]["object"]["id"], source=f"webhook {stored.id}"
                )
            elif stored.type.startswith(("refund.", "charge.refund.")):
                # Build E33: a refund moved (refund.updated, refund.failed, ...).
                refund_changed(
                    stored.payload["data"]["object"]["id"], source=f"webhook {stored.id}"
                )
            stored.processed_at = timezone.now()
            stored.last_error = ""
            stored.save(update_fields=["attempts", "processed_at", "last_error"])
    except Exception as failure:
        stored.last_error = f"{type(failure).__name__}: {failure}"[:2000]
        stored.save(update_fields=["attempts", "last_error"])
        raise

"""Writes to orders: placing, cancelling and expiring them, and acting on payments.

Rule: an order's status changes only on our server, from what the payment
provider confirms (``on_payment_update``), never from what the browser says.
Every change locks the order row, re-reads it and checks ``state.py``, so
repeated, late or crossing messages cannot move an order twice or backwards.
"""

import logging
import time
from collections.abc import Sequence
from datetime import timedelta
from functools import partial
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.inventory.pieces.enums import Source, VerificationStatus
from apps.money.payments import services as payments
from apps.money.payments.exceptions import PaymentProviderError, TaxAddressError
from apps.money.payments.models import Payment
from apps.money.payments.providers.base import TaxAddress
from apps.platform.audit import services as audit
from apps.platform.core import policy
from apps.platform.core.exceptions import NotFoundError
from apps.shop.listings import drops
from apps.shop.listings import services as listings
from apps.shop.listings.enums import Fulfilment, ListingStatus
from apps.shop.listings.models import Listing
from apps.shop.orders import address_copy, emails
from apps.shop.orders.enums import CancelReason, Channel, DeliveryChoice, OrderKind, OrderStatus
from apps.shop.orders.exceptions import (
    BagNotValidError,
    CannotBuyOwnListingError,
    DeliveryChoiceNotAvailableError,
    DropNotOpenError,
    EmailNotVerifiedError,
    ListingUnavailableError,
    OrderAlreadyPaidError,
    OrderNotCancellableError,
    SellerShippingNotReadyError,
    TermsNotAcceptedError,
)
from apps.shop.orders.models import Order, OrderItem
from apps.shop.orders.numbers import next_order_number
from apps.shop.orders.state import ORDER
from apps.users.accounts import selectors as accounts
from apps.users.accounts.models import User
from apps.users.addresses.models import Address
from apps.users.legal import selectors as legal

logger = logging.getLogger(__name__)


def _tax_address(address: Address) -> TaxAddress:
    return TaxAddress(
        line1=address.line1,
        line2=address.line2 or "",
        city=address.city,
        state=address.region,
        postal_code=address.postal_code,
        country=address.country,
    )


def _vault_tax_address() -> TaxAddress:
    """Where a piece collected in person is handed over: the vault (build E34)."""
    a = settings.VAULT_ADDRESS
    return TaxAddress(
        line1=a["line1"],
        line2=a["line2"],
        city=a["city"],
        state=a["region"],
        postal_code=a["postal_code"],
        country=a["country"],
    )


def _add_sales_tax(order: Order, address: Address | None) -> None:
    """Tax on the pieces' prices, the calculation it came from (build E22), and where
    and at what rate it was charged (E29), set on the unsaved order.

    Nothing while ``SALES_TAX_ENABLED`` is off. Tax follows the delivery address, so
    an order with none cannot be taxed (``TaxAddressError``). One calculation for the
    whole bag, so the buyer sees one sales tax line (E27)."""
    if not settings.SALES_TAX_ENABLED:
        return
    if order.delivery_choice == DeliveryChoice.COLLECT_IN_PERSON:
        where = _vault_tax_address()  # she takes it at the vault (E34)
    elif address is None:
        raise TaxAddressError()
    else:
        where = _tax_address(address)
    quote = payments.quote_tax(
        order.money(order.subtotal_minor),
        address=where,
        reference=order.order_number,
        key=f"order-{order.pk}-tax",
    )
    order.tax_minor = quote.tax.amount_minor
    order.tax_calculation_id = quote.calculation_id
    order.tax_region = quote.region
    order.tax_rate = quote.rate


def _kind(listing: Listing) -> str:
    return (
        OrderKind.CONSIGNMENT_SALE
        if listing.piece.source == Source.CONSIGNED
        else OrderKind.HOUSE_SALE
    )


def _commission(listing: Listing, price_minor: int) -> tuple[int, int]:
    """Samwab's fee on a seller's bag, at the rate she listed with (E44): basis points
    and cents. House stock: none, as before."""
    if listing.piece.source != Source.CONSIGNED:
        return 0, 0
    bps = listing.fee_bps if listing.fee_bps is not None else settings.CONSIGNMENT_FEE_BPS
    return bps, (price_minor * bps + 5_000) // 10_000


def _check_buyable(listing: Listing, buyer: User) -> None:
    """Refuse a piece that cannot be bought now, naming it (the bag may hold several)."""
    title = listing.piece.title
    if (
        listing.status != ListingStatus.LIVE
        or listing.piece.verification_status == VerificationStatus.NOT_AUTHENTIC
    ):
        raise ListingUnavailableError(
            f"Sorry, {title} isn't available any more. Remove it from your bag to pay for the rest."
        )
    if listing.order_items.filter(holds_listing=True).exists():
        # Build E68 (the lead, 22 Dec): say plainly that someone is paying and that it may come
        # back; the piece page shows the exact time (`reserved_until`).
        raise ListingUnavailableError(
            f"Someone is paying for {title} right now. If they don't finish within "
            f"{settings.CHECKOUT_HOLD_MINUTES} minutes, it goes back on sale and you can buy "
            "it. Remove it from your bag to pay for the rest now."
        )
    if listing.seller_id == buyer.pk:
        raise CannotBuyOwnListingError(f"You can't buy {title}: you're selling it.")
    if listing.fulfilment == Fulfilment.FROM_HOME and not settings.SELLER_HELD_SALES_OPEN:
        raise SellerShippingNotReadyError(
            f"{title} can't be bought online just yet. Save it and check back soon."
        )
    if not drops.open_to(listing, buyer):
        raise DropNotOpenError(
            f"{title} is part of a drop that isn't open to you yet. "
            "Mailing-list members get in first."
        )


def create_order(
    buyer: User,
    listings: Sequence[Listing],
    *,
    delivery_choice: str,
    shipping_address: Address | None = None,
    acquisition_source: str = "",
    known_before: bool | None = None,
) -> tuple[Order, str]:
    """Place one order for the live listings in her bag and start its one payment.

    Returns the order and the client secret the browser confirms the payment with.
    The listing rows are locked (always in the same order, so two bags never wait on
    each other), so two buyers cannot both get a piece; one piece that cannot be
    bought refuses the whole order, naming the piece, and nothing is held. If the
    provider cannot be reached, nothing is saved. Only the delivery choices in
    ``DELIVERY_CHOICES_OFFERED`` are accepted. Every text in
    ``LEGAL_CHECKOUT_DOCUMENTS`` that is in force must be accepted first (422
    ``terms_not_accepted``), and her email must be verified (422
    ``email_not_verified``, build E26). With ``SALES_TAX_ENABLED``, sales tax from the
    delivery address is added on top of the pieces' prices; an address Stripe Tax
    cannot place is 422 ``tax_address_invalid``, and nothing is saved.
    """
    ids = [listing.pk for listing in listings]
    if not ids or len(ids) > policy.MAX_PIECES_PER_ORDER or len(set(ids)) != len(ids):
        raise BagNotValidError()
    if delivery_choice not in settings.DELIVERY_CHOICES_OFFERED:
        raise DeliveryChoiceNotAvailableError()
    if legal.missing(buyer, settings.LEGAL_CHECKOUT_DOCUMENTS):
        raise TermsNotAcceptedError()
    if not accounts.has_verified_email(buyer):
        raise EmailNotVerifiedError()
    for listing in listings:
        release_expired_hold(listing)
    with transaction.atomic():
        locked = {
            found.pk: found
            for found in Listing.objects.select_for_update(of=("self",))
            .select_related("piece")
            .filter(pk__in=ids)
            .order_by("pk")
        }
        bag = [locked[pk] for pk in ids]  # in the buyer's order
        for listing in bag:
            _check_buyable(listing, buyer)
        from apps.shop.orders import seller_shipping

        seller_shipping.check_bag(bag, delivery_choice)  # build E75: a seller's bag alone
        if len({listing.currency for listing in bag}) != 1:
            raise BagNotValidError()
        from apps.shop.offers.services import checkout_price_minor

        prices = {listing.pk: checkout_price_minor(listing, buyer) for listing in bag}
        subtotal = sum(prices.values())
        order = Order(
            buyer=buyer,
            channel=Channel.BUY_NOW,
            acquisition_source=acquisition_source,
            known_before=known_before,
            subtotal_minor=subtotal,
            total_minor=subtotal,
            currency=bag[0].currency,
            delivery_choice=delivery_choice,
            shipping_address=address_copy.write(shipping_address) if shipping_address else None,
            hold_until=timezone.now() + timedelta(minutes=settings.CHECKOUT_HOLD_MINUTES),
        )
        order.order_number = next_order_number(timezone.now())
        _add_sales_tax(order, shipping_address)
        order.total_minor = order.subtotal_minor + order.tax_minor
        order.save()
        OrderItem.objects.bulk_create(
            OrderItem(
                order=order,
                position=position,
                kind=_kind(listing),
                listing=listing,
                piece=listing.piece,
                seller_id=listing.seller_id,
                price_minor=prices[listing.pk],
                commission_bps=_commission(listing, prices[listing.pk])[0],
                commission_minor=_commission(listing, prices[listing.pk])[1],
                seller_share_minor=prices[listing.pk] - _commission(listing, prices[listing.pk])[1],
            )
            for position, listing in enumerate(bag, start=1)
        )
        _, client_secret = payments.start_payment(
            order=order,
            amount=order.money(order.total_minor),
            reference=order.order_number,
            key=f"order-{order.pk}-full",
            tax_calculation=order.tax_calculation_id,
        )
        audit.record_saved(order, before=None, by=buyer)
    return order, client_secret


def _locked(order: Order) -> Order:
    return Order.objects.select_for_update(of=("self",)).get(pk=order.pk)


def mark_shipped(order: Order, *, by: User) -> Order:
    """Paid -> shipped, when staff hand the order to the buyer's courier (build E31)."""
    return _move(order, OrderStatus.SHIPPED, verb="shipped", by=by)


def _move(order: Order, to: str, *, verb: str, by: User | None, **fields: object) -> Order:
    was = order.status
    ORDER.check(was, to)
    order.status = to
    for name, value in fields.items():
        setattr(order, name, value)
    order.save()
    if to in (OrderStatus.CANCELLED, OrderStatus.REFUNDED):
        # A closed order lets go of its pieces, so they can be bought again.
        order.items.update(holds_listing=False, updated_at=timezone.now())
    audit.record(verb, order, by=by, changes={"status": {"from": was, "to": to}})
    return order


def _close(order: Order, *, reason: str, by: User | None) -> Order:
    """Cancel a waiting order and its payment. If the payment went through meanwhile,
    the order is marked paid instead and returned paid: callers commit that first,
    then report it."""
    payment = order.payments.order_by("-id").first()
    if payment is not None:
        try:
            payments.cancel_payment(payment)
        except PaymentProviderError:
            payments.payment_changed(payment.provider_payment_id, source="cancel")
            order.refresh_from_db()
            if order.status == OrderStatus.PAID:
                return order
            raise
    return _move(
        order,
        OrderStatus.CANCELLED,
        verb="cancelled",
        by=by,
        cancelled_at=timezone.now(),
        cancel_reason=reason,
    )


def cancel_order(order: Order, *, by: User) -> Order:
    """The buyer leaves checkout. Only while waiting for payment (409 otherwise).

    If the payment succeeded at that very moment, the order is saved as paid and
    then ``OrderAlreadyPaidError`` (409) is raised.
    """
    with transaction.atomic():
        current = _locked(order)
        if current.buyer_id != by.pk:
            raise NotFoundError()
        if current.status != OrderStatus.PENDING_PAYMENT:
            raise OrderNotCancellableError()
        closed = _close(current, reason=CancelReason.BUYER_CANCELLED, by=by)
    if closed.status == OrderStatus.PAID:
        raise OrderAlreadyPaidError()
    return closed


def _expire(order: Order) -> None:
    """Close one order whose hold ran out, in its own transaction, so that what
    it learns (even "it was paid after all") is kept."""
    with transaction.atomic():
        current = _locked(order)
        if current.status == OrderStatus.PENDING_PAYMENT and current.hold_until <= timezone.now():
            _close(current, reason=CancelReason.HOLD_EXPIRED, by=None)


def release_expired_hold(listing: Listing) -> None:
    """Free a listing whose checkout hold ran out (checked when the next buyer comes)."""
    for order in Order.objects.filter(
        items__listing=listing,
        status=OrderStatus.PENDING_PAYMENT,
        hold_until__lte=timezone.now(),
    ):
        _expire(order)


def stale_orders() -> Any:
    """Orders still waiting for payment whose hold ran out (oldest hold first)."""
    return Order.objects.filter(
        status=OrderStatus.PENDING_PAYMENT, hold_until__lte=timezone.now()
    ).order_by("hold_until", "id")


def expire_stale_orders(until: float | None = None) -> int:
    """Close every order whose hold ran out. Returns how many were looked at.

    ``until`` (a ``time.monotonic()`` value, build E30): stop before the next order
    once it has passed; the rest wait for the next run."""
    done = 0
    for order in list(stale_orders()):
        if _out_of_time(until):
            break
        _expire(order)
        done += 1
    return done


def reconcile_pending(until: float | None = None) -> int:
    """Ask the provider about every payment of an order still waiting (a webhook may
    have been missed). Returns how many were asked about; ``until`` as above."""
    waiting = Payment.objects.filter(order__status=OrderStatus.PENDING_PAYMENT)
    done = 0
    for provider_payment_id in list(waiting.values_list("provider_payment_id", flat=True)):
        if _out_of_time(until):
            break
        payments.payment_changed(provider_payment_id, source="reconcile")
        done += 1
    return done


def _out_of_time(until: float | None) -> bool:
    return until is not None and time.monotonic() >= until


def on_payment_update(update: payments.PaymentUpdate) -> None:
    """The provider says something about one of our payments. Only "succeeded" acts.

    Every piece is sold together, or (if one was withdrawn meanwhile) the order is
    cancelled and the money given back: the buyer never pays for part of a bag."""
    seen, payment = update.seen, update.payment
    if seen.status != "succeeded":
        return
    order = Order.objects.select_for_update(of=("self",)).get(pk=payment.order_id)
    expected = order.money(order.total_minor)
    if seen.amount_received != expected:
        logger.error(
            "payment %s: amount received %s, but order %s expects %s; not accepted",
            payment.provider_payment_id,
            seen.amount_received,
            order.order_number,
            expected,
        )
        payment.failure_reason = "amount_mismatch"
        payment.save(update_fields=["failure_reason", "updated_at"])
        return
    if order.status == OrderStatus.PENDING_PAYMENT:
        bag = list(
            Listing.objects.select_for_update(of=("self",))
            .filter(order_items__order=order)
            .order_by("pk")
        )
        if all(listing.status == ListingStatus.LIVE for listing in bag):
            _move(order, OrderStatus.PAID, verb="paid", by=None, paid_at=timezone.now())
            from apps.shop.offers.services import on_sold
            from apps.shop.orders import seller_shipping

            order.refresh_from_db(fields=["paid_at", "status"])
            seller_shipping.on_paid(order)  # build E75: her deadline and "you've sold it"

            for listing in bag:
                listings.mark_sold(listing)
                on_sold(listing)
            # Email the buyer once the payment is saved, never for a rolled-back one.
            transaction.on_commit(partial(emails.send_confirmation, order.pk))
            return
        _move(
            order,
            OrderStatus.CANCELLED,
            verb="cancelled",
            by=None,
            cancelled_at=timezone.now(),
            cancel_reason=CancelReason.LISTING_UNAVAILABLE,
        )
    if order.status == OrderStatus.CANCELLED:
        # The money came after the order closed: give it back (decision D2) and tell finance.
        payments.refund(payment, reason="missed_deadline")
        _move(order, OrderStatus.REFUNDED, verb="refunded", by=None)
        logger.warning("order %s: payment arrived after it closed; refunded", order.order_number)

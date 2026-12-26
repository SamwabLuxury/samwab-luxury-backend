"""Refunds from the admin (build E33): finance staff give money back on a paid or
shipped order, in whole or in part.

What can be refunded (the owners' choice, 4 Dec):

- ``whole``: what is left of the order.
- ``pieces``: chosen pieces, each with its share of the sales tax (the last pieces
  left take whatever is left, so rounding never strands a cent).
- ``amount``: a typed amount, such as a goodwill gesture; no piece is marked.

For each refunded piece staff choose: back on sale once the money has gone, or kept
off the shop. Back on sale needs the piece still in the vault (the order not handed
to a courier).

The money goes through ``payments.refund``. Stripe may answer "pending" (decision D1):
nothing else changes until it confirms ("succeeded"), through ``refund_changed``
(webhook or the 5-minute job). Then, once: the pieces are let go and relisted if
chosen, the order becomes ``refunded`` when every cent is back, and the buyer gets
the "refund sent" email (Figma Email 06). A failed refund is recorded and logged;
staff see it on the order and can refund again.
"""

import logging
from dataclasses import dataclass
from functools import partial

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.inventory.pieces.enums import CustodyStatus
from apps.money.payments import services as payments
from apps.money.payments.models import Payment, Refund
from apps.platform.audit import services as audit
from apps.platform.core.exceptions import AppError
from apps.shop.listings import services as listings
from apps.shop.listings.enums import ListingStatus
from apps.shop.listings.models import Listing
from apps.shop.orders import emails
from apps.shop.orders.enums import OrderStatus, RefundReason, RefundScope
from apps.shop.orders.exceptions import (
    AlreadyRefundedError,
    CannotRelistError,
    NoPaymentToRefundError,
    NoPiecesChosenError,
    OrderNotRefundableError,
    PieceAlreadyRefundedError,
    RefundAmountInvalidError,
    RefundReasonRequiredError,
)
from apps.shop.orders.models import Order, OrderItem, OrderRefund
from apps.shop.orders.services import _locked, _move
from apps.users.accounts.models import User

logger = logging.getLogger(__name__)

# Build E34 adds delivery and returns: a returned order is refunded here, and a
# delivered or completed one can still get a goodwill refund.
REFUNDABLE = (
    OrderStatus.PAID,
    OrderStatus.SHIPPED,
    OrderStatus.DELIVERED,
    OrderStatus.RETURN_REQUESTED,
    OrderStatus.RETURNED,
    OrderStatus.COMPLETED,
)
# Stripe's refund statuses that mean the money did not go (it can be tried again).
NOT_SENT = ("failed", "canceled")
SENT = "succeeded"
NOTE_LIMIT = 500


@dataclass(frozen=True)
class Plan:
    """What a refund would give back, before it is made (the admin form shows it)."""

    amount_minor: int
    tax_minor: int
    items: list[OrderItem]


def given_back(order: Order) -> int:
    """Refunded so far, counting refunds on their way; failed ones do not count."""
    total = (
        order.refunds.exclude(money_back__status__in=NOT_SENT).aggregate(s=Sum("amount_minor"))["s"]
        or 0
    )
    return int(total)


def tax_given_back(order: Order) -> int:
    total = (
        order.refunds.exclude(money_back__status__in=NOT_SENT).aggregate(s=Sum("tax_minor"))["s"]
        or 0
    )
    return int(total)


def left_to_refund(order: Order) -> int:
    return max(0, order.total_minor - given_back(order))


def open_items(order: Order) -> list[OrderItem]:
    """Pieces not yet refunded (a failed refund frees its pieces again)."""
    return [
        item
        for item in order.items.select_related("piece", "listing", "refund__money_back")
        if item.refund is None or item.refund.money_back.status in NOT_SENT
    ]


def plan(
    order: Order,
    *,
    scope: str,
    item_ids: list[str] | None = None,
    amount_minor: int | None = None,
) -> Plan:
    """Work out a refund without making it. Raises the same errors ``refund_order`` would."""
    if order.status not in REFUNDABLE:
        raise OrderNotRefundableError()
    left = left_to_refund(order)
    if left <= 0:
        raise AlreadyRefundedError()
    tax_left = max(0, order.tax_minor - tax_given_back(order))
    still = open_items(order)
    if scope == RefundScope.WHOLE:
        return Plan(amount_minor=left, tax_minor=min(tax_left, left), items=still)
    if scope == RefundScope.PIECES:
        wanted = {str(i) for i in item_ids or []}
        if not wanted:
            raise NoPiecesChosenError()
        chosen = [item for item in still if str(item.pk) in wanted]
        if len(chosen) != len(wanted):
            raise PieceAlreadyRefundedError()
        if len(chosen) == len(still):  # the last pieces take whatever is left
            return Plan(amount_minor=left, tax_minor=min(tax_left, left), items=chosen)
        tax = sum(_tax_share(order, item) for item in chosen)
        amount = min(left, sum(item.price_minor for item in chosen) + tax)
        return Plan(amount_minor=amount, tax_minor=min(tax, amount, tax_left), items=chosen)
    if scope == RefundScope.AMOUNT:
        if amount_minor is None or amount_minor <= 0 or amount_minor > left:
            raise RefundAmountInvalidError(
                "Type an amount greater than zero and no more than "
                f"{order.money(left)}, what is left to refund."
            )
        # The tax part of a typed amount is in proportion to the order (for the books).
        tax = order.tax_minor * amount_minor // order.total_minor if order.total_minor else 0
        return Plan(amount_minor=amount_minor, tax_minor=min(tax, tax_left), items=[])
    raise AppError("Choose what to refund.", code="refund_scope_invalid")


def _tax_share(order: Order, item: OrderItem) -> int:
    if not order.subtotal_minor:
        return 0
    return round(order.tax_minor * item.price_minor / order.subtotal_minor)


def can_relist(order: Order, item: OrderItem) -> bool:
    """A refunded piece can go back on sale only while it is still in the vault."""
    return (
        order.status in (OrderStatus.PAID, OrderStatus.RETURNED)
        and item.piece.custody_status == CustodyStatus.IN_VAULT
    )


def refund_order(
    order: Order,
    *,
    by: User | None,
    scope: str,
    reason: str,
    note: str = "",
    item_ids: list[str] | None = None,
    amount_minor: int | None = None,
    relist_ids: list[str] | None = None,
) -> OrderRefund:
    """Give money back on ``order`` and record it. See the module notes.

    Raises ``PaymentProviderError`` (502) if Stripe cannot be reached: nothing is
    recorded and nothing was sent, so staff can try again. ``by`` is None when the jobs
    give the money back on their own (build E75: a seller's bag not sent in time).
    """
    note = note.strip()
    if reason not in RefundReason.values or (reason == RefundReason.OTHER and not note):
        raise RefundReasonRequiredError()
    if len(note) > NOTE_LIMIT:
        raise AppError(f"Keep the note under {NOTE_LIMIT} characters.", code="refund_note_long")
    with transaction.atomic():
        current = _locked(order)
        planned = plan(current, scope=scope, item_ids=item_ids, amount_minor=amount_minor)
        relist = {str(i) for i in relist_ids or []}
        for item in planned.items:
            if str(item.pk) in relist and not can_relist(current, item):
                raise CannotRelistError(
                    f"{item.piece.title} can't go back on sale: it is no longer in the vault."
                )
        payment = Payment.objects.filter(order=current, status="succeeded").order_by("-id").first()
        if payment is None:
            raise NoPaymentToRefundError()
        # The same order, count and amount give the same key: a retry after a lost
        # answer never refunds twice.
        count = current.refunds.count()
        key = f"order-{current.pk}-refund-{count + 1}-{planned.amount_minor}"
        money_back = payments.refund(
            payment,
            reason=f"admin_{reason}"[:30],
            by=by,
            amount_minor=planned.amount_minor,
            key=key,
        )
        made = OrderRefund.objects.create(
            order=current,
            money_back=money_back,
            scope=scope,
            amount_minor=planned.amount_minor,
            tax_minor=planned.tax_minor,
            reason=reason,
            note=note,
            created_by=by,
        )
        for item in planned.items:
            item.refund = made
            item.relist_after_refund = str(item.pk) in relist
            item.save(update_fields=["refund", "relist_after_refund", "updated_at"])
        audit.record(
            "refunded",
            made,
            by=by,
            changes={
                "amount_minor": planned.amount_minor,
                "scope": scope,
                "reason": reason,
                "items": [str(item.pk) for item in planned.items],
                "relist": sorted(relist),
                "status": money_back.status,
            },
        )
        settle(made)
    return made


# ---------- Several whole orders at once (build E37, decision D101) ----------
# For test orders bought with the sandbox card: each order is refunded whole through
# ``refund_order``, as staff would one by one, with every piece still in the vault
# put back on sale once Stripe confirms. Staff choose the orders and confirm them on
# a page that lists each one; code never decides which orders are tests.

AT_ONCE = 25  # the most orders one confirmation refunds (each is one call to Stripe)
BULK_NOTE = "Test order"


def relistable_ids(order: Order) -> list[str]:
    """The order's pieces that can go back on sale once refunded."""
    return [str(item.pk) for item in open_items(order) if can_relist(order, item)]


def refund_whole_and_relist(order: Order, *, by: User, note: str) -> OrderRefund:
    """Refund what is left of ``order`` (reason "other", ``note`` for staff) and put
    every piece still in the vault back on sale once Stripe confirms."""
    return refund_order(
        order,
        by=by,
        scope=RefundScope.WHOLE,
        reason=RefundReason.OTHER,
        note=note,
        relist_ids=relistable_ids(order),
    )


def on_refund_update(money_back: Refund) -> None:
    """A refund of ours moved (``payments.listen_to_refunds``)."""
    made = OrderRefund.objects.filter(money_back=money_back).first()
    if made is not None:
        settle(made)


def settle(made: OrderRefund) -> None:
    """Act on the refund's status. Safe to call again: each step happens once."""
    status = made.money_back.status
    if status in NOT_SENT:
        logger.error(
            "order %s: refund %s %s (%s)",
            made.order.order_number,
            made.money_back.provider_refund_id,
            status,
            made.money_back.failure_reason or "no reason given",
        )
        audit.record("refund_failed", made, by=None, changes={"status": status})
        return
    if status != SENT:
        return  # still on its way (pending): wait for Stripe
    order = _locked(made.order)
    items = list(made.items.select_related("piece", "listing"))
    now = timezone.now()
    for item in items:
        if item.holds_listing:
            item.holds_listing = False
            item.save(update_fields=["holds_listing", "updated_at"])
        # Only staff choose to relist; the jobs' own refunds (E75) never put a piece back.
        if item.relist_after_refund and item.relisted_at is None and made.created_by:
            _relist(item, by=made.created_by)
            item.relisted_at = now
            item.save(update_fields=["relisted_at", "updated_at"])
    if order.status in REFUNDABLE and _all_sent_back(order):
        _move(order, OrderStatus.REFUNDED, verb="refunded", by=made.created_by)
    if made.notice_sent_at is None:
        transaction.on_commit(partial(emails.send_refund_notice, made.pk))


def _all_sent_back(order: Order) -> bool:
    sent = order.refunds.filter(money_back__status=SENT).aggregate(s=Sum("amount_minor"))["s"] or 0
    return int(sent) >= order.total_minor


def _relist(item: OrderItem, *, by: User) -> None:
    """Put a refunded piece back on sale with a new listing at its last price. If it
    cannot go live (a photo or check missing), it stays a draft for staff."""
    old = item.listing
    fresh = Listing(
        piece=item.piece,
        fulfilment=old.fulfilment,
        ask_minor=old.ask_minor,
        floor_minor=old.floor_minor,
        acquisition_source=old.acquisition_source,
        known_before=old.known_before,
    )
    try:
        with transaction.atomic():
            fresh = listings.create_listing(fresh, by=by)
            for row in old.price_adjustments.all():  # the price explainer's lines
                row.pk = None
                row.id = None
                row._state.adding = True
                row.listing = fresh
                row.save()
            if listings.missing_before_publishing(fresh):
                logger.warning("piece %s: back as a draft, not live", item.piece_id)
                return
            listings.publish_listing(fresh, by=by)
    except AppError as refused:
        logger.warning("piece %s could not go back on sale: %s", item.piece_id, refused.message)
    else:
        if fresh.status != ListingStatus.LIVE:
            logger.warning("piece %s is back as a draft", item.piece_id)

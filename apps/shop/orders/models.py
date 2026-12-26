"""An order: one buyer paying once for the pieces in her bag (build E27).

The order holds what is paid once: its number, the buyer, delivery, sales tax, the
total and the payment. Each piece is an ``OrderItem`` with its own listing, seller,
price and seller's share, so a later build can move, return or refund pieces one by
one (architecture rule 10 said "one piece per order" until E27, decision D80).
Prices are copied from the listings when the order is made, so a later price change
never alters it. ``hold_until`` is the 15-minute checkout hold.
"""

from django.conf import settings
from django.db import models

from apps.inventory.pieces.models import Piece
from apps.platform.core.fields import EncryptedTextField
from apps.platform.core.models import BaseModel
from apps.platform.core.money import DEFAULT_CURRENCY, Money
from apps.shop.listings.models import Listing
from apps.shop.orders.enums import (
    BuyerSource,
    CancelReason,
    Channel,
    DeliveryChoice,
    OrderKind,
    OrderStatus,
    RefundReason,
    RefundScope,
    ReturnReason,
    ReturnStatus,
    ShipmentDirection,
    ShipmentStatus,
)


class Order(BaseModel):
    order_number = models.CharField(max_length=20, unique=True, editable=False)
    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="purchases"
    )
    channel = models.CharField(max_length=20, choices=Channel.choices)
    acquisition_source = models.CharField(
        max_length=30,
        choices=BuyerSource.choices,
        blank=True,
        help_text="Checkout's optional question: how did you hear about us?",
    )
    known_before = models.BooleanField(null=True, blank=True)
    status = models.CharField(
        max_length=30, choices=OrderStatus.choices, default=OrderStatus.PENDING_PAYMENT
    )
    subtotal_minor = models.PositiveBigIntegerField(help_text="The pieces' prices added up.")
    tax_minor = models.PositiveBigIntegerField(default=0)
    total_minor = models.PositiveBigIntegerField()
    reservation_deposit_minor = models.PositiveBigIntegerField(default=0)
    currency = models.CharField(max_length=3, default=DEFAULT_CURRENCY)
    delivery_choice = models.CharField(max_length=20, choices=DeliveryChoice.choices)
    shipping_address = EncryptedTextField(
        db_column="shipping_address_enc", null=True, blank=True, help_text="A copy, not a link."
    )
    hold_until = models.DateTimeField(help_text="Unpaid by then, the piece goes back on sale.")
    paid_at = models.DateTimeField(null=True, blank=True)
    tax_calculation_id = models.CharField(
        max_length=255,
        blank=True,
        editable=False,
        help_text="Stripe Tax calculation behind tax_minor; empty when none (E22).",
    )
    tax_region = models.CharField(
        max_length=10,
        blank=True,
        editable=False,
        help_text="Where the sales tax was charged, such as US-IL; empty when none (E29).",
    )
    tax_rate = models.DecimalField(
        max_digits=7,
        decimal_places=4,
        null=True,
        blank=True,
        editable=False,
        help_text="The sales tax percentage charged, such as 10.25; empty when none (E29).",
    )
    confirmation_sent_at = models.DateTimeField(
        null=True, blank=True, editable=False, help_text="When the confirmation email went (E21)."
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=40, choices=CancelReason.choices, blank=True)
    # Build E34: delivery and the return window (12 hours from delivery, the owners).
    delivered_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the pieces reached her (her tap, staff, or in person).",
    )
    return_window_ends_at = models.DateTimeField(
        null=True, blank=True, help_text="Until then she may ask to return it."
    )
    completed_at = models.DateTimeField(
        null=True, blank=True, help_text="When the sale became final (no return asked in time)."
    )
    # Build E75: a seller's bag (delivery "seller_ships") must be sent by then, or the
    # buyer is refunded. Set when the payment arrives; empty for every other order.
    ship_by = models.DateTimeField(
        null=True, blank=True, help_text="The seller must send it by then (3 working days)."
    )
    ship_reminder_sent_at = models.DateTimeField(
        null=True, blank=True, editable=False, help_text='When "send it by tomorrow" went.'
    )
    seller_told_at = models.DateTimeField(
        null=True, blank=True, editable=False, help_text='When "you\'ve sold it" went.'
    )

    class Meta:
        db_table = "orders"
        ordering = ("-id",)
        constraints = (
            models.CheckConstraint(
                condition=models.Q(total_minor=models.F("subtotal_minor") + models.F("tax_minor")),
                name="orders_total_is_subtotal_plus_tax",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=OrderStatus.values), name="orders_status_is_known"
            ),
        )
        permissions = (
            ("hand_over_order", "Can hand an order to the buyer's courier"),
            ("refund_order", "Can refund an order, in whole or in part"),
            ("mark_delivered_order", "Can mark an order delivered"),
            ("decide_return_order", "Can accept or decline a return claim"),
            ("receive_return_order", "Can check a returned piece back into the vault"),
        )

    def __str__(self) -> str:
        return f"{self.order_number} · {self.status}"

    def money(self, minor: int) -> Money:
        return Money(minor, self.currency)


class OrderItem(BaseModel):
    """One piece in an order, at the price its listing asked when the order was made.

    ``holds_listing`` is True while the order holds or has sold the listing, and False
    once the order is cancelled or refunded: the database lets one listing be held by
    one order at a time (``order_items_one_open_per_listing``).
    """

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    position = models.PositiveSmallIntegerField(help_text="Its place in the bag, from 1.")
    kind = models.CharField(max_length=20, choices=OrderKind.choices)
    listing = models.ForeignKey(Listing, on_delete=models.PROTECT, related_name="order_items")
    piece = models.ForeignKey(Piece, on_delete=models.PROTECT, related_name="order_items")
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales"
    )
    price_minor = models.PositiveBigIntegerField()
    commission_bps = models.PositiveIntegerField(default=0)
    commission_minor = models.PositiveBigIntegerField(default=0)
    seller_share_minor = models.PositiveBigIntegerField()
    holds_listing = models.BooleanField(default=True, editable=False)
    refund = models.ForeignKey(
        "OrderRefund",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="items",
        help_text="The refund that gave this piece's money back (build E33).",
    )
    relist_after_refund = models.BooleanField(
        default=False, help_text="Put the piece back on sale once the refund is sent."
    )
    relisted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "order_items"
        ordering = ("order", "position")
        constraints = (
            models.UniqueConstraint(
                fields=("listing",),
                condition=models.Q(holds_listing=True),
                name="order_items_one_open_per_listing",
            ),
            models.UniqueConstraint(
                fields=("order", "position"), name="order_items_one_per_position"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    seller_share_minor=models.F("price_minor") - models.F("commission_minor")
                ),
                name="order_items_seller_share_is_price_less_commission",
            ),
        )

    def __str__(self) -> str:
        return f"{self.order.order_number} · {self.position}"


class OrderNumberCounter(models.Model):
    """How many order numbers a month has given out: one row per month ("2611").

    Only ``apps/shop/orders/numbers.py`` writes it, with the row locked, so two orders
    never share a number. Rows are never deleted.
    """

    month = models.CharField(max_length=4, primary_key=True, help_text="YYMM, in UTC.")
    last = models.PositiveIntegerField(default=0, help_text="The last count given out.")

    class Meta:
        db_table = "order_number_counters"
        verbose_name = "order number counter"

    def __str__(self) -> str:
        return f"{self.month}: {self.last}"


class Shipment(BaseModel):
    """A parcel on its way (build E31): today, an order collected at the vault by the
    courier the buyer booked herself (the owners' rule, D24).

    The data model's ``shipments`` table, with two differences recorded for the team:
    one shipment carries the whole order (an order is the whole bag since E27, and one
    courier collects it), so there is no ``piece_id``; and the buyer's booking keeps
    ``booked_collection_at`` and ``booked_agent_name`` (the contract's
    ``CourierBooking``), which the table had no columns for. Columns for labels we buy,
    insurance, sites and delivery come with the builds that use them.
    """

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="shipments")
    direction = models.CharField(max_length=30, choices=ShipmentDirection.choices)
    arranged_by = models.CharField(max_length=10, default="buyer")
    provider = models.CharField(max_length=20, default="manual")
    carrier = models.CharField(max_length=40)
    tracking_number = models.CharField(max_length=60, blank=True)
    booked_collection_at = models.DateTimeField(help_text="When the buyer's courier will come.")
    booked_agent_name = models.CharField(
        max_length=160, blank=True, help_text="The agent the buyer said will come, if she knows."
    )
    currency = models.CharField(max_length=3, default=DEFAULT_CURRENCY)
    seal_number = models.CharField(max_length=30, blank=True)
    status = models.CharField(
        max_length=20, choices=ShipmentStatus.choices, default=ShipmentStatus.AWAITING_COLLECTION
    )
    collected_by_name = models.CharField(
        max_length=160, blank=True, help_text="The agent who collected it, checked by staff."
    )
    collected_at = models.DateTimeField(null=True, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    handover_note = models.TextField(blank=True)
    handover_video_url = models.URLField(max_length=500, blank=True)
    notice_sent_at = models.DateTimeField(
        null=True, blank=True, editable=False, help_text='When the "on its way" email went.'
    )

    class Meta:
        db_table = "shipments"
        ordering = ("-id",)
        constraints = (
            models.UniqueConstraint(
                fields=("order",),
                condition=models.Q(direction="vault_to_buyer"),
                name="shipments_one_to_the_buyer_per_order",
            ),
            models.UniqueConstraint(
                fields=("order",),
                condition=models.Q(direction="owner_to_buyer"),
                name="shipments_one_from_the_seller_per_order",
            ),
            models.CheckConstraint(
                condition=models.Q(direction__in=ShipmentDirection.values),
                name="shipments_direction_is_known",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=ShipmentStatus.values),
                name="shipments_status_is_known",
            ),
        )

    def __str__(self) -> str:
        return f"{self.carrier} {self.tracking_number}".strip()


class OrderRefund(BaseModel):
    """Money given back on an order from the admin (build E33).

    One row per refund staff make: the whole order, chosen pieces (``OrderItem.refund``
    points here) or an amount. The money itself is a ``payments.Refund``; its status
    (pending until Stripe confirms, decision D1) says whether the money has gone.
    ``tax_minor`` is the part of ``amount_minor`` that was sales tax, for the books.
    """

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="refunds")
    money_back = models.OneToOneField(
        "payments.Refund", on_delete=models.PROTECT, related_name="order_refund"
    )
    scope = models.CharField(max_length=10, choices=RefundScope.choices)
    amount_minor = models.PositiveBigIntegerField()
    tax_minor = models.PositiveBigIntegerField(default=0)
    reason = models.CharField(max_length=30, choices=RefundReason.choices)
    note = models.TextField(blank=True, help_text="For staff only; the buyer never sees it.")
    # Empty when the jobs gave it back on their own (build E75: the seller didn't send it).
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    notice_sent_at = models.DateTimeField(
        null=True, blank=True, help_text='When the "refund sent" email went out.'
    )

    class Meta:
        db_table = "order_refunds"
        ordering = ("order", "id")
        verbose_name = "refund"  # the admin's Refunds list (build A2)
        constraints = (
            models.CheckConstraint(
                condition=models.Q(amount_minor__gt=0), name="order_refunds_amount_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(tax_minor__lte=models.F("amount_minor")),
                name="order_refunds_tax_within_amount",
            ),
        )

    def __str__(self) -> str:
        return f"{self.order.order_number} · refund {self.money(self.amount_minor)}"

    def money(self, minor: int) -> Money:
        return Money(minor, self.order.currency)


class OrderReturn(BaseModel):
    """She sends pieces back within the return window (build E34, Figma "10 · Returns").

    A change of mind starts at once (``started``): she sends it back with her own
    courier. A claim that it isn't as described (``claim_sent``) waits for a person:
    declined, the sale stands; accepted, she sends it back. Once the pieces are back
    and checked at the vault (``checked``), the order is ``returned`` and finance
    refund it with "Refund…" (build E33). One return per order.
    """

    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name="sent_back")
    reason = models.CharField(max_length=30, choices=ReturnReason.choices)
    status = models.CharField(max_length=20, choices=ReturnStatus.choices)
    note = models.TextField(blank=True, help_text="Her words: what is different, or anything else.")
    answers = models.JSONField(
        default=dict, blank=True, help_text="Her answers to the change-of-mind checks."
    )
    reference = models.CharField(
        max_length=20,
        unique=True,
        help_text="Quoted on the parcel coming back, such as R-2612-0042.",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    claim_accepted = models.BooleanField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    message = models.TextField(blank=True, help_text="What staff tell her about the decision.")
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    checked_at = models.DateTimeField(null=True, blank=True)
    check_note = models.TextField(blank=True, help_text="For staff: how it came back.")
    notice_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "order_returns"
        ordering = ("-id",)

    def __str__(self) -> str:
        return f"{self.order.order_number} \u00b7 return {self.reference}"

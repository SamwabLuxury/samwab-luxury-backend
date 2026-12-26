from typing import Any

from django.conf import settings
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.inventory.pieces.api.serializers import PublicPieceSerializer, vault_location
from apps.platform.core import policy
from apps.platform.core.api.money import MoneySerializer
from apps.shop.orders import address_copy
from apps.shop.orders.enums import (
    BuyerSource,
    DeliveryChoice,
    OrderKind,
    OrderStatus,
    RefundReason,
    ReturnReason,
    ReturnStatus,
    ShipmentDirection,
    ShipmentStatus,
)
from apps.shop.orders.models import Order, OrderItem, OrderRefund, OrderReturn, Shipment
from apps.shop.orders.tax_places import place_name
from apps.users.addresses.models import Address


class OrderCreateSerializer(serializers.Serializer[None]):
    """``POST /api/v1/orders/``. Prices are never sent: they come from the listings."""

    listing_ids = serializers.ListField(
        child=serializers.UUIDField(),
        min_length=1,
        max_length=policy.MAX_PIECES_PER_ORDER,
        help_text="The listings in her bag, in the order shown (1 to 10, each once).",
    )
    payment_option = serializers.ChoiceField(choices=["pay_in_full", "reserve"])
    delivery_choice = serializers.ChoiceField(choices=DeliveryChoice.choices)
    shipping_address_id = serializers.UUIDField(
        required=False, help_text="One of your addresses; needed for courier delivery."
    )
    acquisition_source = serializers.ChoiceField(
        choices=BuyerSource.choices,
        required=False,
        allow_blank=True,
        help_text="Checkout's optional question: how did you hear about us?",
    )
    known_before = serializers.BooleanField(required=False, allow_null=True, default=None)

    def validate_listing_ids(self, ids: list[Any]) -> list[Any]:
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError("Each piece can be in the bag only once.")
        return ids

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        address_id = data.pop("shipping_address_id", None)
        if address_id is not None:
            address = Address.objects.filter(pk=address_id, user=self.context["user"]).first()
            if address is None:
                raise serializers.ValidationError(
                    {"shipping_address_id": "Not one of your addresses."}
                )
            data["shipping_address"] = address
        elif data["delivery_choice"] == DeliveryChoice.BUYER_COURIER:
            raise serializers.ValidationError(
                {"shipping_address_id": "Choose one of your addresses for the courier."}
            )
        elif data["delivery_choice"] == DeliveryChoice.SELLER_SHIPS:  # build E75
            raise serializers.ValidationError(
                {"shipping_address_id": "Choose the address the seller sends it to."}
            )
        if data["delivery_choice"] == DeliveryChoice.COLLECT_IN_PERSON:
            data.pop("shipping_address", None)  # she collects it: taxed at the vault (E34)
        return data


class CollectionBookingSerializer(serializers.Serializer[dict[str, Any]]):
    """When she will come to the vault, and who will collect (build E34)."""

    collection_at = serializers.DateTimeField(help_text="When she (or someone) will come.")
    collector_name = serializers.CharField(
        max_length=160, help_text="As on their photo ID: staff check it at the hand-over."
    )


class ReturnAskSerializer(serializers.Serializer[dict[str, Any]]):
    """``POST /api/v1/orders/{id}/returns/`` (build E34, Figma "10 · Returns")."""

    reason = serializers.ChoiceField(choices=ReturnReason.choices)
    note = serializers.CharField(
        max_length=2000,
        required=False,
        allow_blank=True,
        default="",
        help_text="Needed for not_as_described: what is different, in a sentence or two.",
    )
    not_worn = serializers.BooleanField(required=False, default=False)
    tag_attached = serializers.BooleanField(required=False, default=False)
    all_included = serializers.BooleanField(
        required=False,
        default=False,
        help_text="For changed_mind all three must be true: unworn, tag on, everything back.",
    )


class ReturnRequestSerializer(serializers.Serializer[OrderReturn]):
    """Her return (build E34)."""

    reference = serializers.CharField(help_text="Write it on the parcel she sends back.")
    reason = serializers.ChoiceField(choices=ReturnReason.choices)
    reason_label = serializers.CharField()
    status = serializers.ChoiceField(
        choices=["started", "claim_sent", "declined", "checked"],
        help_text="started: send it back; claim_sent: a person is looking; declined: the "
        "sale stands; checked: back at the vault, the refund follows.",
    )
    note = serializers.CharField(allow_null=True, help_text="What she wrote.")
    message = serializers.CharField(allow_null=True, help_text="Our answer to her claim.")
    send_to = serializers.ListField(
        child=serializers.CharField(),
        allow_null=True,
        help_text="The vault's address lines, while she should send it back.",
    )
    requested_at = serializers.DateTimeField()
    decided_at = serializers.DateTimeField(allow_null=True)
    checked_at = serializers.DateTimeField(allow_null=True)

    def to_representation(self, made: OrderReturn) -> dict[str, Any]:
        when = serializers.DateTimeField()
        steps = {
            "started": "started",
            "claim_sent": "claim_sent",
            "declined": "declined",
            "checked": "checked",
        }
        address = None
        if made.status == ReturnStatus.STARTED:
            from apps.shop.orders.emails import vault_address_lines

            address = vault_address_lines() or None

        def at(value: Any) -> Any:
            return when.to_representation(value) if value else None

        return {
            "reference": made.reference,
            "reason": made.reason,
            "reason_label": made.get_reason_display(),
            "status": steps[made.status],
            "note": made.note or None,
            "message": made.message or None,
            "send_to": address,
            "requested_at": at(made.created_at),
            "decided_at": at(made.decided_at),
            "checked_at": at(made.checked_at),
        }


def _handover_hours() -> str:
    from apps.shop.orders import vault_hours

    return vault_hours.hours_text()


class CollectionSerializer(serializers.Serializer[Order]):
    """Collecting in person at the vault (build E34)."""

    vault = serializers.CharField()
    address = serializers.ListField(
        child=serializers.CharField(), allow_null=True, help_text="Shown once she has paid."
    )
    hours = serializers.CharField(allow_null=True)
    status = serializers.ChoiceField(choices=["not_booked", "booked", "collected"])
    collection_at = serializers.DateTimeField(allow_null=True)
    collector_name = serializers.CharField(allow_null=True)
    collected_at = serializers.DateTimeField(allow_null=True)

    def to_representation(self, order: Order) -> dict[str, Any]:
        from apps.shop.orders.emails import vault_address_lines

        when = serializers.DateTimeField()
        shipment = next(
            (s for s in order.shipments.all() if s.direction == ShipmentDirection.VAULT_TO_BUYER),
            None,
        )
        paid = order.status != OrderStatus.PENDING_PAYMENT and order.paid_at is not None
        status = "not_booked"
        if shipment is not None:
            status = "collected" if shipment.collected_at else "booked"
        return {
            "vault": str(settings.VAULT_NAME),
            "address": (vault_address_lines() or None) if paid else None,
            "hours": settings.VAULT_HOURS or _handover_hours() or None,
            "status": status,
            "collection_at": (
                when.to_representation(shipment.booked_collection_at) if shipment else None
            ),
            "collector_name": (shipment.booked_agent_name or None) if shipment else None,
            "collected_at": (
                when.to_representation(shipment.collected_at)
                if shipment and shipment.collected_at
                else None
            ),
        }


class TimelineStepSerializer(serializers.Serializer[dict[str, Any]]):
    status = serializers.ChoiceField(choices=OrderStatus.choices)
    at = serializers.DateTimeField()


class CourierBookingSerializer(serializers.Serializer[dict[str, Any]]):
    """The buyer's own courier, as she booked it (the contract's ``CourierBooking``)."""

    carrier = serializers.CharField(
        max_length=40, help_text="The courier company, such as DHL Express."
    )
    tracking_number = serializers.CharField(
        max_length=60, required=False, allow_blank=True, default=""
    )
    collection_at = serializers.DateTimeField(
        help_text="When the courier will collect at the vault."
    )
    agent_name = serializers.CharField(
        max_length=160,
        required=False,
        allow_blank=True,
        default="",
        help_text="Who will come, if she knows: staff check it at the hand-over.",
    )


class CourierSerializer(serializers.Serializer[Shipment]):
    """The courier on an order (build E31): her booking, then the hand-over."""

    carrier = serializers.CharField()
    tracking_number = serializers.CharField(allow_null=True)
    collection_at = serializers.DateTimeField()
    agent_name = serializers.CharField(allow_null=True)
    status = serializers.ChoiceField(choices=("booked", "handed_over"))
    handed_over_at = serializers.DateTimeField(allow_null=True)
    seal_number = serializers.CharField(allow_null=True)

    def to_representation(self, shipment: Shipment) -> dict[str, Any]:
        when = serializers.DateTimeField()
        handed_over = shipment.status != ShipmentStatus.AWAITING_COLLECTION
        return {
            "carrier": shipment.carrier,
            "tracking_number": shipment.tracking_number or None,
            "collection_at": when.to_representation(shipment.booked_collection_at),
            "agent_name": shipment.booked_agent_name or None,
            "status": "handed_over" if handed_over else "booked",
            "handed_over_at": (
                when.to_representation(shipment.collected_at) if shipment.collected_at else None
            ),
            "seal_number": shipment.seal_number or None,
        }


class DeliveringToSerializer(serializers.Serializer[dict[str, str]]):
    """Where the order goes, as it was when she ordered (build E29). No phone number."""

    recipient_name = serializers.CharField()
    line1 = serializers.CharField()
    line2 = serializers.CharField(allow_blank=True)
    city = serializers.CharField()
    region = serializers.CharField(allow_blank=True)
    postal_code = serializers.CharField(allow_blank=True)
    country = serializers.CharField(help_text="Two letters, such as US.")


class TaxDetailsSerializer(serializers.Serializer[dict[str, str]]):
    """The sales tax line: "Sales tax · Illinois", "10.25%" (build E29)."""

    region = serializers.CharField(help_text="Where it was charged, such as US-IL.")
    place = serializers.CharField(help_text="The place in words, such as Illinois.")
    rate = serializers.CharField(help_text='The percentage, such as "10.25" (no % sign).')


class OrderItemSerializer(serializers.ModelSerializer[OrderItem]):
    """One piece in the order, at the price it had when the order was made."""

    listing_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=OrderKind.choices)
    piece = PublicPieceSerializer()
    price = serializers.SerializerMethodField()
    seller_share = serializers.SerializerMethodField()
    commission = serializers.SerializerMethodField()

    class Meta:
        model = OrderItem
        fields = (
            "position",
            "listing_id",
            "kind",
            "piece",
            "price",
            "seller_share",
            "commission",
        )

    def _money(self, item: OrderItem, minor: int) -> dict[str, Any]:
        return dict(MoneySerializer(item.order.money(minor)).data)

    @extend_schema_field(MoneySerializer)
    def get_price(self, item: OrderItem) -> dict[str, Any]:
        return self._money(item, item.price_minor)

    @extend_schema_field(MoneySerializer)
    def get_seller_share(self, item: OrderItem) -> dict[str, Any]:
        return self._money(item, item.seller_share_minor)

    @extend_schema_field(MoneySerializer)
    def get_commission(self, item: OrderItem) -> dict[str, Any]:
        return self._money(item, item.commission_minor)

    def to_representation(self, item: OrderItem) -> dict[str, Any]:
        data: dict[str, Any] = super().to_representation(item)
        user = self.context.get("user")
        if not (user and user.pk == item.seller_id):
            # Only the seller of this piece sees her share and our commission.
            data.pop("seller_share")
            data.pop("commission")
        return data


class OrderRefundSerializer(serializers.Serializer[OrderRefund]):
    """Money given back on her order (build E33). ``status``: ``pending`` (Stripe is
    sending it), ``sent`` or ``failed`` (staff will try again)."""

    id = serializers.UUIDField()
    amount = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    reason = serializers.ChoiceField(choices=RefundReason.choices)
    reason_label = serializers.CharField(source="get_reason_display")
    listing_ids = serializers.SerializerMethodField(
        help_text="The pieces it was for; empty for an amount such as a goodwill gesture."
    )
    created_at = serializers.DateTimeField()

    @extend_schema_field(MoneySerializer)
    def get_amount(self, made: OrderRefund) -> dict[str, Any]:
        return dict(MoneySerializer(made.money(made.amount_minor)).data)

    @extend_schema_field(serializers.ChoiceField(choices=["pending", "sent", "failed"]))
    def get_status(self, made: OrderRefund) -> str:
        return refund_status(made.money_back.status)

    @extend_schema_field(serializers.ListField(child=serializers.UUIDField()))
    def get_listing_ids(self, made: OrderRefund) -> list[str]:
        return [str(item.listing_id) for item in made.items.all()]


def refund_status(provider_status: str) -> str:
    if provider_status == "succeeded":
        return "sent"
    if provider_status in ("failed", "canceled"):
        return "failed"
    return "pending"


class OpenDaySerializer(serializers.Serializer[Any]):
    date = serializers.DateField()
    opens_at = serializers.DateTimeField()
    closes_at = serializers.DateTimeField()


class HandOverSerializer(serializers.Serializer[Order]):
    """Where and when her courier collects (build E46; Figma "Book your courier")."""

    vault = serializers.CharField(help_text="Vault 1")
    place = serializers.CharField(help_text="Illinois")
    address = serializers.ListField(
        child=serializers.CharField(), allow_null=True, help_text="Null until the owners set it."
    )
    timezone = serializers.CharField(help_text="America/Chicago: times below are in it.")
    hours = serializers.CharField(
        allow_blank=True,
        help_text="Such as Mon-Fri 10:00-18:00, Sat 10:00-14:00 (empty: any time).",
    )
    open_days = OpenDaySerializer(
        many=True, help_text="The next days a courier can collect, today first if still open."
    )

    def to_representation(self, order: Order) -> dict[str, Any]:
        from apps.shop.orders import vault_hours
        from apps.shop.orders.emails import vault_address_lines

        when = serializers.DateTimeField()
        place = str(settings.VAULT_PLACE).split(",")[0].strip()
        return {
            "vault": str(settings.VAULT_NAME),
            "place": place,
            "address": vault_address_lines() or None,
            "timezone": str(settings.VAULT_TIMEZONE),
            "hours": vault_hours.hours_text(),
            "open_days": [
                {
                    "date": day.day.isoformat(),
                    "opens_at": when.to_representation(day.opens_at),
                    "closes_at": when.to_representation(day.closes_at),
                }
                for day in vault_hours.next_open_days()
            ],
        }


class SellerShipmentSerializer(serializers.Serializer[Shipment]):
    """The seller's parcel to the buyer (build E75)."""

    carrier = serializers.CharField()
    tracking_number = serializers.CharField()
    tracking_url = serializers.CharField(
        allow_null=True, help_text="The courier's tracking page, for UPS, FedEx and USPS."
    )
    sent_at = serializers.DateTimeField()

    def to_representation(self, shipment: Shipment) -> dict[str, Any]:
        from apps.shop.orders import seller_shipping

        return {
            "carrier": shipment.carrier,
            "tracking_number": shipment.tracking_number,
            "tracking_url": seller_shipping.tracking_url(shipment) or None,
            "sent_at": (
                serializers.DateTimeField().to_representation(shipment.shipped_at)
                if shipment.shipped_at
                else None
            ),
        }


class OrderSerializer(serializers.ModelSerializer[Order]):
    """One order for the pieces in her bag, paid once (build E27). The buyer sees
    ``tax`` and ``amount_due``; a seller sees only her own pieces, with her share."""

    items = serializers.SerializerMethodField()
    piece_count = serializers.SerializerMethodField()
    subtotal = serializers.SerializerMethodField(help_text="The pieces' prices added up.")
    tax = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    reservation_deposit = serializers.SerializerMethodField()
    amount_due = serializers.SerializerMethodField(help_text="What the buyer still has to pay now.")
    paid_with = serializers.SerializerMethodField(
        help_text='How she paid, in words ("Visa", "Apple Pay"); null until paid.'
    )
    courier = serializers.SerializerMethodField(
        help_text="Her courier: the booking, then the hand-over (build E31); null until she books."
    )
    hand_over = serializers.SerializerMethodField(
        help_text="Where and when her courier collects: vault, address, hours, the next open "
        "days (E46); null unless she sends her own courier and has paid."
    )
    tax_details = serializers.SerializerMethodField(
        help_text="Where and at what rate sales tax was charged; null when none was."
    )
    delivering_to = serializers.SerializerMethodField(
        help_text="The delivery address as it was when she ordered; null when none, "
        "or for orders placed before 2 December 2026."
    )
    pay_by = serializers.DateTimeField(
        source="hold_until",
        help_text="Unpaid by then, the order is cancelled (`CHECKOUT_HOLD_MINUTES`: 10).",
    )
    reserved_until = serializers.SerializerMethodField()
    bring_in_deadline = serializers.SerializerMethodField()
    return_window_ends_at = serializers.DateTimeField(
        read_only=True,
        allow_null=True,
        help_text="Until then she may ask to return it: 12 hours from delivery (E34).",
    )
    delivered_at = serializers.DateTimeField(read_only=True, allow_null=True)
    completed_at = serializers.DateTimeField(
        read_only=True, allow_null=True, help_text="When the sale became final."
    )
    collection = serializers.SerializerMethodField(
        help_text="Collecting in person at the vault; null for other delivery choices (E34)."
    )
    return_request = serializers.SerializerMethodField(
        help_text="Her return, once she asks for one; null before (E34)."
    )
    buyer_confirmation_required = serializers.SerializerMethodField()
    timeline = serializers.SerializerMethodField()
    refunds = serializers.SerializerMethodField(
        help_text="Money given back on this order, oldest first (build E33); empty if none."
    )
    refunded = serializers.SerializerMethodField(
        help_text="How much has reached her so far (refunds with status sent)."
    )
    ship_by = serializers.DateTimeField(
        read_only=True,
        allow_null=True,
        help_text="A seller's bag (delivery seller_ships, build E75): the seller sends it by "
        "then, or the order is refunded. Null for every other order.",
    )
    seller_shipment = serializers.SerializerMethodField(
        help_text="The seller's parcel to her, once sent (build E75); null before and for "
        "other delivery choices."
    )

    class Meta:
        model = Order
        fields = (
            "id",
            "ship_by",
            "seller_shipment",
            "order_number",
            "channel",
            "status",
            "piece_count",
            "items",
            "subtotal",
            "tax",
            "tax_details",
            "total",
            "reservation_deposit",
            "amount_due",
            "paid_with",
            "pay_by",
            "reserved_until",
            "delivery_choice",
            "delivering_to",
            "courier",
            "hand_over",
            "acquisition_source",
            "bring_in_deadline",
            "return_window_ends_at",
            "delivered_at",
            "completed_at",
            "collection",
            "return_request",
            "buyer_confirmation_required",
            "cancel_reason",
            "refunds",
            "refunded",
            "timeline",
            "created_at",
        )

    def _money(self, order: Order, minor: int) -> dict[str, Any]:
        return dict(MoneySerializer(order.money(minor)).data)

    def _is_buyer(self, order: Order) -> bool:
        user = self.context.get("user")
        return bool(user and user.pk == order.buyer_id)

    def _items(self, order: Order) -> list[OrderItem]:
        items = list(order.items.all())
        if self._is_buyer(order):
            return items
        user = self.context.get("user")
        return [item for item in items if user and item.seller_id == user.pk]

    @extend_schema_field(OrderItemSerializer(many=True))
    def get_items(self, order: Order) -> list[dict[str, Any]]:
        return [
            dict(OrderItemSerializer(item, context=self.context).data)
            for item in self._items(order)
        ]

    def get_piece_count(self, order: Order) -> int:
        return len(self._items(order))

    @extend_schema_field(MoneySerializer)
    def get_subtotal(self, order: Order) -> dict[str, Any]:
        return self._money(order, order.subtotal_minor)

    @extend_schema_field(MoneySerializer)
    def get_tax(self, order: Order) -> dict[str, Any]:
        return self._money(order, order.tax_minor)

    @extend_schema_field(TaxDetailsSerializer(allow_null=True))
    def get_tax_details(self, order: Order) -> dict[str, str] | None:
        if not order.tax_minor or not order.tax_region or order.tax_rate is None:
            return None
        return {
            "region": order.tax_region,
            "place": place_name(order.tax_region),
            "rate": format(order.tax_rate.normalize(), "f"),
        }

    @extend_schema_field(CourierSerializer(allow_null=True))
    def get_courier(self, order: Order) -> dict[str, Any] | None:
        if order.delivery_choice != DeliveryChoice.BUYER_COURIER:
            return None
        for shipment in order.shipments.all():  # prefetched
            if shipment.direction == ShipmentDirection.VAULT_TO_BUYER:
                return CourierSerializer(shipment).data
        return None

    @extend_schema_field(SellerShipmentSerializer(allow_null=True))
    def get_seller_shipment(self, order: Order) -> dict[str, Any] | None:
        for shipment in order.shipments.all():  # prefetched
            if shipment.direction == ShipmentDirection.OWNER_TO_BUYER:
                return SellerShipmentSerializer(shipment).data
        return None

    @extend_schema_field(HandOverSerializer(allow_null=True))
    def get_hand_over(self, order: Order) -> dict[str, Any] | None:
        if order.delivery_choice != DeliveryChoice.BUYER_COURIER or order.paid_at is None:
            return None
        return HandOverSerializer(order).data

    @extend_schema_field(DeliveringToSerializer(allow_null=True))
    def get_delivering_to(self, order: Order) -> dict[str, str] | None:
        parts = address_copy.read(order.shipping_address)
        if parts is None:
            return None
        parts.pop("phone")  # kept for the courier hand-over, not shown on the page
        return parts

    @extend_schema_field(MoneySerializer)
    def get_total(self, order: Order) -> dict[str, Any]:
        return self._money(order, order.total_minor)

    @extend_schema_field(MoneySerializer)
    def get_reservation_deposit(self, order: Order) -> dict[str, Any]:
        return self._money(order, order.reservation_deposit_minor)

    @extend_schema_field(MoneySerializer)
    def get_amount_due(self, order: Order) -> dict[str, Any]:
        due = order.total_minor if order.status == OrderStatus.PENDING_PAYMENT else 0
        return self._money(order, due)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_paid_with(self, order: Order) -> str | None:
        if order.paid_at is None:
            return None
        paid = [p.paid_with for p in order.payments.all() if p.status == "succeeded"]
        return next((words for words in paid if words), None)

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_reserved_until(self, order: Order) -> None:
        return None  # reservations with a deposit come later

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_bring_in_deadline(self, order: Order) -> None:
        return None  # house stock is already in the vault

    @extend_schema_field(CollectionSerializer(allow_null=True))
    def get_collection(self, order: Order) -> dict[str, Any] | None:
        if order.delivery_choice != DeliveryChoice.COLLECT_IN_PERSON:
            return None
        return dict(CollectionSerializer(order).data)

    @extend_schema_field(ReturnRequestSerializer(allow_null=True))
    def get_return_request(self, order: Order) -> dict[str, Any] | None:
        made = getattr(order, "sent_back", None)
        return dict(ReturnRequestSerializer(made).data) if made is not None else None

    def get_buyer_confirmation_required(self, order: Order) -> bool:
        return False

    @extend_schema_field(TimelineStepSerializer(many=True))
    def get_timeline(self, order: Order) -> list[dict[str, Any]]:
        steps = [(OrderStatus.PENDING_PAYMENT, order.created_at)]
        if order.paid_at:
            steps.append((OrderStatus.PAID, order.paid_at))
        for shipment in order.shipments.all():
            if shipment.shipped_at and shipment.direction == ShipmentDirection.VAULT_TO_BUYER:
                steps.append((OrderStatus.SHIPPED, shipment.shipped_at))
        if order.delivered_at:
            steps.append((OrderStatus.DELIVERED, order.delivered_at))
        made = getattr(order, "sent_back", None)
        if made is not None:
            steps.append((OrderStatus.RETURN_REQUESTED, made.created_at))
            if made.checked_at:
                steps.append((OrderStatus.RETURNED, made.checked_at))
        if order.completed_at:
            steps.append((OrderStatus.COMPLETED, order.completed_at))
        if order.cancelled_at:
            steps.append((OrderStatus.CANCELLED, order.cancelled_at))
        if order.status == OrderStatus.REFUNDED:
            # One "refunded" step, when the last money went back (a part refund from the
            # admin is listed in ``refunds``, not as a step: the order is still hers).
            backs = [refund for payment in order.payments.all() for refund in payment.refunds.all()]
            if backs:
                steps.append((OrderStatus.REFUNDED, max(refund.updated_at for refund in backs)))
        when = serializers.DateTimeField()
        return [{"status": str(s), "at": when.to_representation(at)} for s, at in steps]

    @extend_schema_field(OrderRefundSerializer(many=True))
    def get_refunds(self, order: Order) -> list[dict[str, Any]]:
        return [dict(OrderRefundSerializer(made).data) for made in order.refunds.all()]

    @extend_schema_field(MoneySerializer)
    def get_refunded(self, order: Order) -> dict[str, Any]:
        sent = sum(
            m.amount_minor for m in order.refunds.all() if m.money_back.status == "succeeded"
        )
        return self._money(order, sent)

    def to_representation(self, order: Order) -> dict[str, Any]:
        data: dict[str, Any] = super().to_representation(order)
        if not self._is_buyer(order):
            # A seller sees her pieces, not the buyer's tax, total or answers.
            buyer_only = ("subtotal", "tax", "tax_details", "total", "amount_due", "paid_with")
            hers = (
                "delivering_to",
                "courier",
                "hand_over",
                "collection",
                "return_request",
                "refunds",
                "refunded",
            )
            for name in (*buyer_only, *hers):
                data.pop(name)
            data.pop("acquisition_source")
        return data


class PaymentSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.UUIDField()
    kind = serializers.CharField()
    amount = MoneySerializer()
    client_secret = serializers.CharField(help_text="For Stripe Elements in the browser.")


class PaymentStepSerializer(serializers.Serializer[dict[str, Any]]):
    """Confirm the payment in the browser; the order moves on only when Stripe confirms it."""

    order = OrderSerializer()
    payment = PaymentSerializer()


class MyPieceSerializer(serializers.Serializer[OrderItem]):
    """A piece she bought and still has (build E33), for My Vault.

    ``where``: ``in_vault`` (paid; kept for her until her courier collects it),
    ``with_courier`` (handed to her courier) or ``delivered``. ``next_step``:
    ``book_courier`` (she has not booked one), ``courier_booked`` or ``none``."""

    piece = PublicPieceSerializer()
    order_id = serializers.UUIDField()
    order_number = serializers.CharField(source="order.order_number")
    listing_id = serializers.UUIDField()
    price = serializers.SerializerMethodField(help_text="What she paid for it, before tax.")
    bought_at = serializers.DateTimeField(source="order.paid_at")
    where = serializers.SerializerMethodField()
    where_label = serializers.SerializerMethodField(
        help_text='In words, such as "In Vault 1 \u00b7 shelf 14-B, kept for you".'
    )
    next_step = serializers.SerializerMethodField()

    @extend_schema_field(MoneySerializer)
    def get_price(self, item: OrderItem) -> dict[str, Any]:
        return dict(MoneySerializer(item.order.money(item.price_minor)).data)

    @extend_schema_field(serializers.ChoiceField(choices=["in_vault", "with_courier", "delivered"]))
    def get_where(self, item: OrderItem) -> str:
        status = item.order.status
        if status == OrderStatus.PAID:
            return "in_vault"
        if status == OrderStatus.SHIPPED:
            return "with_courier"
        return "delivered"  # delivered, returning, or final

    def get_where_label(self, item: OrderItem) -> str:
        where = self.get_where(item)
        if where == "in_vault":
            place = vault_location(item.piece) or str(settings.VAULT_NAME)
            return f"In {place}, kept for you"
        if where == "with_courier":
            return "With your courier"
        return "Delivered"

    @extend_schema_field(
        serializers.ChoiceField(
            choices=[
                "book_courier",
                "courier_booked",
                "book_collection",
                "collection_booked",
                "none",
            ]
        )
    )
    def get_next_step(self, item: OrderItem) -> str:
        if item.order.status != OrderStatus.PAID:
            return "none"
        if item.order.delivery_choice == DeliveryChoice.COLLECT_IN_PERSON:  # build E34
            booked = any(
                s.direction == ShipmentDirection.VAULT_TO_BUYER for s in item.order.shipments.all()
            )
            return "collection_booked" if booked else "book_collection"
        booked = any(
            s.direction == ShipmentDirection.VAULT_TO_BUYER for s in item.order.shipments.all()
        )
        return "courier_booked" if booked else "book_courier"

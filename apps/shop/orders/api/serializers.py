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
    ShipmentDirection,
    ShipmentStatus,
)
from apps.shop.orders.models import Order, OrderItem, OrderRefund, Shipment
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
        return data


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
    tax_details = serializers.SerializerMethodField(
        help_text="Where and at what rate sales tax was charged; null when none was."
    )
    delivering_to = serializers.SerializerMethodField(
        help_text="The delivery address as it was when she ordered; null when none, "
        "or for orders placed before 2 December 2026."
    )
    pay_by = serializers.DateTimeField(
        source="hold_until", help_text="Unpaid by then, the order is cancelled (15 minutes)."
    )
    reserved_until = serializers.SerializerMethodField()
    bring_in_deadline = serializers.SerializerMethodField()
    return_window_ends_at = serializers.SerializerMethodField()
    buyer_confirmation_required = serializers.SerializerMethodField()
    timeline = serializers.SerializerMethodField()
    refunds = serializers.SerializerMethodField(
        help_text="Money given back on this order, oldest first (build E33); empty if none."
    )
    refunded = serializers.SerializerMethodField(
        help_text="How much has reached her so far (refunds with status sent)."
    )

    class Meta:
        model = Order
        fields = (
            "id",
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
            "acquisition_source",
            "bring_in_deadline",
            "return_window_ends_at",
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
        for shipment in order.shipments.all():  # prefetched
            if shipment.direction == ShipmentDirection.VAULT_TO_BUYER:
                return CourierSerializer(shipment).data
        return None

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

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_return_window_ends_at(self, order: Order) -> None:
        return None  # starts at delivery (later build)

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
            for name in (*buyer_only, "delivering_to", "courier", "refunds", "refunded"):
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
        return "delivered"

    def get_where_label(self, item: OrderItem) -> str:
        where = self.get_where(item)
        if where == "in_vault":
            place = vault_location(item.piece) or str(settings.VAULT_NAME)
            return f"In {place}, kept for you"
        if where == "with_courier":
            return "With your courier"
        return "Delivered"

    @extend_schema_field(
        serializers.ChoiceField(choices=["book_courier", "courier_booked", "none"])
    )
    def get_next_step(self, item: OrderItem) -> str:
        if item.order.status != OrderStatus.PAID:
            return "none"
        booked = any(
            s.direction == ShipmentDirection.VAULT_TO_BUYER for s in item.order.shipments.all()
        )
        return "courier_booked" if booked else "book_courier"

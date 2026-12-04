"""Orders, payments and refunds, read only. Orders change only through the buyer,
the payment provider, and two staff steps: handing the order to the buyer's courier
(build E31, "Hand to the courier…", for people with ``hand_over_order``) and
refunding it in whole or in part (build E33, "Refund…", for finance staff and
superusers, ``refund_order``)."""

from typing import Any

from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.template.response import TemplateResponse

from apps.money.payments.models import Payment
from apps.platform.core.admin_badges import TONES, status_column
from apps.platform.core.admin_dollars import dollars_column
from apps.platform.core.admin_look import ModelAdmin, StackedInline, TabularInline
from apps.platform.core.exceptions import AppError
from apps.shop.orders import courier, refunds
from apps.shop.orders.enums import RefundReason, RefundScope
from apps.shop.orders.models import Order, OrderItem, OrderRefund, Shipment
from apps.shop.orders.tax_places import place_name

MONEY_LABELS = (
    ("subtotal", "subtotal_minor"),
    ("tax", "tax_minor"),
    ("total", "total_minor"),
    ("reservation_deposit", "reservation_deposit_minor"),
)
MONEY_COLUMNS = tuple(column for _, column in MONEY_LABELS)


class ReadOnly:
    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


class PaymentInline(ReadOnly, TabularInline):  # type: ignore[type-arg]
    model = Payment
    fields = ("provider_payment_id", "kind", "amount", "state", "failure_reason")
    readonly_fields = fields
    extra = 0
    amount = dollars_column("amount_minor", "Amount")
    state = status_column("status", TONES["payment_status"], "Status")


class OrderItemInline(ReadOnly, TabularInline):  # type: ignore[type-arg]
    """The pieces in the order (build E27), each at the price it was bought for."""

    model = OrderItem
    fields = ("position", "piece", "listing", "kind", "seller", "price", "seller_share")
    readonly_fields = fields
    extra = 0
    price = dollars_column("price_minor", "Price")
    seller_share = dollars_column("seller_share_minor", "Seller's share")


class ShipmentInline(ReadOnly, StackedInline):  # type: ignore[type-arg]
    """The buyer's courier booking and the hand-over (build E31)."""

    model = Shipment
    verbose_name = "Courier"
    verbose_name_plural = "Courier"
    fields = (
        ("carrier", "tracking_number"),
        ("booked_collection_at", "booked_agent_name"),
        "state",
        ("collected_by_name", "seal_number", "collected_at"),
        "handover_note",
        "handover_video_url",
    )
    readonly_fields = (
        "carrier",
        "tracking_number",
        "booked_collection_at",
        "booked_agent_name",
        "state",
        "collected_by_name",
        "seal_number",
        "collected_at",
        "handover_note",
        "handover_video_url",
    )
    extra = 0
    state = status_column("status", TONES["shipment_status"], "Status")


class RefundInline(ReadOnly, TabularInline):  # type: ignore[type-arg]
    """Money given back on the order (build E33): who, how much, why and whether
    Stripe has sent it yet."""

    model = OrderRefund
    verbose_name = "Refund"
    verbose_name_plural = "Refunds"
    fields = ("created_at", "amount", "scope", "pieces", "reason", "note", "sent", "created_by")
    readonly_fields = fields
    extra = 0
    amount = dollars_column("amount_minor", "Amount")

    @admin.display(description="Pieces")
    def pieces(self, made: OrderRefund) -> str:
        titles = [item.piece.title for item in made.items.select_related("piece")]
        return ", ".join(titles) or "\u2014"

    @admin.display(description="Status")
    def sent(self, made: OrderRefund) -> str:
        status = made.money_back.status
        words = {
            "succeeded": "Sent",
            "pending": "Pending at Stripe",
            "requires_action": "Pending at Stripe",
            "failed": "Failed",
            "canceled": "Cancelled",
        }.get(status, status)
        if made.money_back.failure_reason:
            words += f" ({made.money_back.failure_reason})"
        return words


HAND_OVER_FIELDS = ("agent_name", "seal_number", "tracking_number", "note", "video_url")


@admin.register(Order)
class OrderAdmin(ReadOnly, ModelAdmin):  # type: ignore[type-arg]
    list_display = ("order_number", "state", "pieces", "buyer", "total", "created_at")
    list_filter = ("status",)
    list_select_related = ("buyer",)
    search_fields = ("order_number", "buyer__email", "items__piece__title")
    # Grouped by what staff look for (E23). shipping_address is personal data and not
    # shown: read it through the buyer if needed. Money is shown in dollars (E16).
    fieldsets = (
        (
            "The order",
            {"fields": ("order_number", "state", "channel")},
        ),
        (
            "Buyer and delivery",
            {
                "fields": (
                    "buyer",
                    "delivery_choice",
                    "acquisition_source",
                    "known_before",
                )
            },
        ),
        (
            "Money",
            {
                "fields": (
                    "subtotal",
                    "tax",
                    "tax_where",
                    "total",
                    "paid_with",
                    "reservation_deposit",
                )
            },
        ),
        (
            "Dates",
            {
                "fields": (
                    "created_at",
                    "hold_until",
                    "paid_at",
                    "confirmation_sent_at",
                    "cancelled_at",
                    "cancel_reason",
                )
            },
        ),
        ("Technical", {"classes": ("collapse",), "fields": ("tax_calculation_id", "currency")}),
    )
    # Fields the code alone sets (editable=False) are shown only when listed here: the
    # Stripe Tax calculation behind the tax (E22) and when the confirmation went (E21).
    readonly_fields = (
        *(name for name, _ in MONEY_LABELS),
        "state",
        "paid_with",
        "tax_where",
        "order_number",
        "tax_calculation_id",
        "confirmation_sent_at",
        "created_at",
    )
    state = status_column("status", TONES["order_status"], "Status")

    @admin.display(description="Pieces")
    def pieces(self, order: Order) -> str:
        titles = [item.piece.title for item in order.items.all()]
        return ", ".join(titles)

    @admin.display(description="Paid with")
    def paid_with(self, order: Order) -> str:
        paid = order.payments.filter(status="succeeded").exclude(paid_with="").first()
        return paid.paid_with if paid else "—"

    @admin.display(description="Sales tax charged in")
    def tax_where(self, order: Order) -> str:
        """Such as "Illinois (US-IL), 10.25%" (build E29); a dash when none was charged."""
        if not order.tax_region or order.tax_rate is None:
            return "—"
        rate = format(order.tax_rate.normalize(), "f")
        return f"{place_name(order.tax_region)} ({order.tax_region}), {rate}%"

    def get_queryset(self, request: HttpRequest) -> Any:
        return super().get_queryset(request).prefetch_related("items__piece")

    subtotal = dollars_column("subtotal_minor", "Pieces")
    tax = dollars_column("tax_minor", "Sales tax")
    total = dollars_column("total_minor", "Total paid")
    reservation_deposit = dollars_column("reservation_deposit_minor", "Reservation deposit")
    inlines = (OrderItemInline, ShipmentInline, PaymentInline, RefundInline)
    actions = ("hand_over", "refund")

    # ---------- Hand to the courier (build E31) ----------

    def has_hand_over_permission(self, request: HttpRequest) -> bool:
        return bool(request.user.has_perm("orders.hand_over_order"))

    @admin.action(description="Hand to the courier…", permissions=["hand_over"])
    def hand_over(self, request: HttpRequest, queryset: QuerySet[Order]) -> HttpResponse | None:
        orders = list(queryset[:2])
        if len(orders) != 1:
            self.message_user(
                request, "Choose one order at a time to hand to a courier.", messages.WARNING
            )
            return None
        order = orders[0]
        shipment = courier.outbound(order)
        typed = {name: request.POST.get(name, "") for name in HAND_OVER_FIELDS}
        error = ""
        if request.POST.get("run") == "yes":
            try:
                courier.hand_over(order, by=request.user, **typed)  # type: ignore[arg-type]
            except AppError as refused:
                error = refused.message
            else:
                done = courier.outbound(order)
                carrier = f"{done.carrier}, tracking {done.tracking_number}" if done else "courier"
                self.message_user(
                    request,
                    f"{order.order_number}: handed to {carrier}. "
                    "The buyer gets an \u201con its way\u201d email.",
                )
                return None
        elif shipment is not None:
            typed["agent_name"] = shipment.booked_agent_name
        context = {
            **self.admin_site.each_context(request),
            "title": f"Hand order {order.order_number} to the courier",
            "opts": self.model._meta,
            "order": order,
            "shipment": shipment,
            "typed": typed,
            "error": error,
            "action": "hand_over",
        }
        return TemplateResponse(request, "admin/orders/hand_over.html", context)

    # ---------- Refund (build E33) ----------

    def has_refund_permission(self, request: HttpRequest) -> bool:
        return bool(request.user.has_perm("orders.refund_order"))

    @admin.action(description="Refund\u2026", permissions=["refund"])
    def refund(self, request: HttpRequest, queryset: QuerySet[Order]) -> HttpResponse | None:
        orders = list(queryset[:2])
        if len(orders) != 1:
            self.message_user(request, "Choose one order at a time to refund.", messages.WARNING)
            return None
        order = orders[0]
        post = request.POST
        chosen = post.getlist("items")
        relist = post.getlist("relist")
        typed: dict[str, Any] = {
            "scope": post.get("scope", RefundScope.WHOLE),
            "reason": post.get("reason", ""),
            "note": post.get("note", ""),
            "amount": post.get("amount", ""),
            "items": chosen,
            "relist": relist,
        }
        error = ""
        if post.get("run") == "yes":
            try:
                made = refunds.refund_order(
                    order,
                    by=request.user,  # type: ignore[arg-type]
                    scope=str(typed["scope"]),
                    reason=str(typed["reason"]),
                    note=str(typed["note"]),
                    item_ids=list(chosen),
                    amount_minor=_minor(str(typed["amount"])),
                    relist_ids=list(relist),
                )
            except AppError as refused:
                error = refused.message
            else:
                status = made.money_back.status
                then = (
                    "The buyer gets a \u201crefund sent\u201d email."
                    if status == "succeeded"
                    else "Stripe has it as pending: the order updates, and the buyer is "
                    "emailed, when Stripe confirms."
                )
                self.message_user(
                    request,
                    f"{order.order_number}: refunded {made.money(made.amount_minor)}. {then}",
                )
                return None
        items = []
        left = refunds.left_to_refund(order)
        if order.status in refunds.REFUNDABLE and left > 0:
            for item in refunds.open_items(order):
                items.append(
                    {
                        "item": item,
                        "price": order.money(item.price_minor),
                        "can_relist": refunds.can_relist(order, item),
                    }
                )
        context = {
            **self.admin_site.each_context(request),
            "title": f"Refund order {order.order_number}",
            "opts": self.model._meta,
            "order": order,
            "items": items,
            "left": order.money(left),
            "paid": order.money(order.total_minor),
            "refundable": order.status in refunds.REFUNDABLE and left > 0,
            "scopes": RefundScope.choices,
            "reasons": RefundReason.choices,
            "typed": typed,
            "error": error,
            "action": "refund",
        }
        return TemplateResponse(request, "admin/orders/refund.html", context)


def _minor(typed: str) -> int | None:
    """\u201c1,250.50\u201d or \u201c$80\u201d to cents; ``None`` when empty or not a number."""
    cleaned = typed.replace(",", "").replace("$", "").strip()
    if not cleaned:
        return None
    try:
        from decimal import Decimal, InvalidOperation

        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if value != value.quantize(Decimal("0.01")):
        return None
    return int(value * 100)

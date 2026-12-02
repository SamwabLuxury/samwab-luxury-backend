"""Orders, payments and refunds, read only, for superusers. Orders change only
through the buyer and the payment provider."""

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from apps.money.payments.models import Payment
from apps.platform.core.admin_badges import TONES, status_column
from apps.platform.core.admin_dollars import dollars_column
from apps.platform.core.admin_look import ModelAdmin, TabularInline
from apps.shop.orders.models import Order, OrderItem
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
    inlines = (OrderItemInline, PaymentInline)

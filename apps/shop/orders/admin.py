"""Orders, payments and refunds, read only. Orders change only through the buyer,
the payment provider, and two staff steps: handing the order to the buyer's courier
(build E31, "Hand to the courier…", for people with ``hand_over_order``) and
refunding it in whole or in part (build E33, "Refund…", for finance staff and
superusers, ``refund_order``)."""

from datetime import UTC, datetime
from typing import Any

from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.money.payments.models import Payment
from apps.platform.core.admin_badges import (
    GOOD,
    PLAIN,
    STOPPED,
    TONES,
    WAITING,
    badge,
    status_column,
)
from apps.platform.core.admin_dollars import dollars_column
from apps.platform.core.admin_look import ModelAdmin, StackedInline, TabularInline
from apps.platform.core.admin_passport import passport_cells, search_by_passport
from apps.platform.core.exceptions import AppError
from apps.shop.orders import courier, delivery, refunds, returns
from apps.shop.orders.enums import DeliveryChoice, RefundReason, RefundScope, ReturnStatus
from apps.shop.orders.models import Order, OrderItem, OrderRefund, OrderReturn, Shipment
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


class ReturnInline(ReadOnly, TabularInline):  # type: ignore[type-arg]
    """Her return (build E34): why, where it is, who decided and checked it."""

    model = OrderReturn
    verbose_name = "Return"
    verbose_name_plural = "Return"
    fields = (
        "reference",
        "reason",
        "status",
        "note",
        "created_at",
        "decided_by",
        "message",
        "checked_by",
        "checked_at",
        "check_note",
    )
    readonly_fields = fields
    extra = 0


HAND_OVER_FIELDS = ("agent_name", "seal_number", "tracking_number", "note", "video_url")


# ---------- Delivery and returns (build E34) ----------


def _one_order(admin_view: Any, request: HttpRequest, queryset: QuerySet[Order]) -> Order | None:
    orders = list(queryset[:2])
    if len(orders) != 1:
        admin_view.message_user(request, "Choose one order at a time.", messages.WARNING)
        return None
    return orders[0]


def _step_page(
    admin_view: Any, request: HttpRequest, order: Order, **context: Any
) -> TemplateResponse:
    full = {
        **admin_view.admin_site.each_context(request),
        "opts": admin_view.model._meta,
        "order": order,
        **context,
    }
    return TemplateResponse(request, "admin/orders/step.html", full)


def _pieces_line(order: Order) -> str:
    titles = ", ".join(item.piece.title for item in order.items.select_related("piece"))
    return f"Pieces: {titles}"


def _when(typed: str) -> datetime | None:
    """A time typed as 2026-12-05T14:30 (the browser's picker), read as UTC."""
    if not typed:
        return None
    try:
        parsed = datetime.fromisoformat(typed)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class _DeliverySteps:
    """Mixed into OrderAdmin below: the four E34 steps."""

    def has_mark_delivered_permission(self, request: HttpRequest) -> bool:
        return bool(request.user.has_perm("orders.mark_delivered_order"))

    def has_decide_return_permission(self, request: HttpRequest) -> bool:
        return bool(request.user.has_perm("orders.decide_return_order"))

    def has_return_checked_permission(self, request: HttpRequest) -> bool:
        return bool(request.user.has_perm("orders.receive_return_order"))

    @admin.action(description="Mark delivered\u2026", permissions=["mark_delivered"])
    def mark_delivered(self, request: HttpRequest, queryset: QuerySet[Order]) -> Any:
        order = _one_order(self, request, queryset)
        if order is None:
            return None
        typed = request.POST.get("delivered_at", "")
        error = ""
        if request.POST.get("run") == "yes":
            at = _when(typed)
            if typed and at is None:
                error = "Type the time as on the courier's tracking, such as 2026-12-05 14:30."
            else:
                try:
                    delivery.mark_delivered(order, by=request.user, at=at)  # type: ignore[arg-type]
                except AppError as refused:
                    error = refused.message
                else:
                    self.message_user(  # type: ignore[attr-defined]
                        request,
                        f"{order.order_number}: delivered. She has 12 hours from then to ask "
                        "for a return; then the sale is final.",
                    )
                    return None
        shipment = courier.outbound(order)
        lines = [_pieces_line(order), f"Status: {order.get_status_display()}"]
        if shipment is not None:
            lines.append(f"Courier: {shipment.carrier}, tracking {shipment.tracking_number}")
        return _step_page(
            self,
            request,
            order,
            title=f"Mark order {order.order_number} delivered",
            heading="Delivered",
            action="mark_delivered",
            lines=lines,
            fields=[
                {
                    "name": "delivered_at",
                    "label": "Delivered at, UTC (empty: now)",
                    "type": "datetime-local",
                    "value": typed,
                    "help": "From the courier's tracking. The 12 hours to ask for a return "
                    "count from this time.",
                }
            ],
            button="Mark delivered",
            error=error,
        )

    @admin.action(description="Hand over in person\u2026", permissions=["hand_over"])
    def hand_over_in_person(self, request: HttpRequest, queryset: QuerySet[Order]) -> Any:
        order = _one_order(self, request, queryset)
        if order is None:
            return None
        if order.delivery_choice != DeliveryChoice.COLLECT_IN_PERSON:
            self.message_user(  # type: ignore[attr-defined]
                request,
                f"{order.order_number} isn't being collected in person: use "
                "\u201cHand to the courier\u2026\u201d.",
                messages.WARNING,
            )
            return None
        shipment = courier.outbound(order)
        typed = {
            "collector_name": request.POST.get(
                "collector_name", shipment.booked_agent_name if shipment else ""
            ),
            "id_checked": request.POST.get("id_checked") == "yes",
            "note": request.POST.get("note", ""),
        }
        error = ""
        if request.POST.get("run") == "yes":
            try:
                delivery.hand_over_in_person(
                    order,
                    by=request.user,  # type: ignore[arg-type]
                    collector_name=str(typed["collector_name"]),
                    id_checked=bool(typed["id_checked"]),
                    note=str(typed["note"]),
                )
            except AppError as refused:
                error = refused.message
            else:
                self.message_user(  # type: ignore[attr-defined]
                    request,
                    f"{order.order_number}: handed over in person. Delivered now; she has 12 "
                    "hours to ask for a return.",
                )
                return None
        lines = [_pieces_line(order)]
        if shipment is not None and shipment.booked_collection_at:
            lines.append(
                f"Booked: {shipment.booked_agent_name or 'no name given'}, "
                f"{shipment.booked_collection_at:%a %d %b %Y, %H:%M} UTC"
            )
        else:
            lines.append("She has not booked a time yet.")
        return _step_page(
            self,
            request,
            order,
            title=f"Hand order {order.order_number} over in person",
            heading="Hand over in person",
            action="hand_over_in_person",
            lines=lines,
            fields=[
                {
                    "name": "collector_name",
                    "label": "Collector's name, as on their photo ID",
                    "value": typed["collector_name"],
                },
                {
                    "name": "id_checked",
                    "label": "I checked their photo ID and it matches",
                    "type": "checkbox",
                    "value": typed["id_checked"],
                },
                {
                    "name": "note",
                    "label": "Note (optional)",
                    "type": "textarea",
                    "value": typed["note"],
                },
            ],
            warning="Film the hand-over as for a courier. The pieces leave the vault now.",
            button="Hand over",
            error=error,
        )

    @admin.action(description="Decide the return claim\u2026", permissions=["decide_return"])
    def decide_return(self, request: HttpRequest, queryset: QuerySet[Order]) -> Any:
        order = _one_order(self, request, queryset)
        if order is None:
            return None
        made = OrderReturn.objects.filter(order=order).first()
        if made is None or made.status != ReturnStatus.CLAIM_SENT:
            self.message_user(  # type: ignore[attr-defined]
                request, f"{order.order_number} has no claim waiting.", messages.WARNING
            )
            return None
        typed = {
            "decision": request.POST.get("decision", ""),
            "message": request.POST.get("message", ""),
        }
        error = ""
        if request.POST.get("run") == "yes":
            if typed["decision"] not in ("accept", "decline"):
                error = "Choose accept or decline."
            else:
                try:
                    returns.decide(
                        made,
                        by=request.user,  # type: ignore[arg-type]
                        accept=typed["decision"] == "accept",
                        message=typed["message"],
                    )
                except AppError as refused:
                    error = refused.message
                else:
                    word = "accepted" if typed["decision"] == "accept" else "declined"
                    self.message_user(  # type: ignore[attr-defined]
                        request, f"{order.order_number}: claim {word}. She has been emailed."
                    )
                    return None
        return _step_page(
            self,
            request,
            order,
            title=f"Decide the claim on order {order.order_number}",
            heading="Her claim",
            action="decide_return",
            lines=[
                _pieces_line(order),
                f"Reason: {made.get_reason_display()}",
                f"Her words: {made.note}",
                f"Asked: {made.created_at:%a %d %b %Y, %H:%M} UTC",
            ],
            fields=[
                {
                    "name": "decision",
                    "label": "Decision",
                    "type": "radio",
                    "value": typed["decision"],
                    "choices": [
                        ("accept", "Accept: she sends it back, we refund once it's checked"),
                        ("decline", "Decline: the sale stands"),
                    ],
                },
                {
                    "name": "message",
                    "label": "Message to her (needed when declining)",
                    "type": "textarea",
                    "value": typed["message"],
                },
            ],
            button="Send the decision",
            error=error,
        )

    @admin.action(description="Return checked at the vault\u2026", permissions=["return_checked"])
    def return_checked(self, request: HttpRequest, queryset: QuerySet[Order]) -> Any:
        order = _one_order(self, request, queryset)
        if order is None:
            return None
        made = OrderReturn.objects.filter(order=order).first()
        if made is None or made.status != ReturnStatus.STARTED:
            self.message_user(  # type: ignore[attr-defined]
                request, f"{order.order_number} has no return on its way back.", messages.WARNING
            )
            return None
        typed = {
            "on_camera": request.POST.get("on_camera") == "yes",
            "note": request.POST.get("note", ""),
        }
        error = ""
        if request.POST.get("run") == "yes":
            if not typed["on_camera"]:
                error = "Open it on camera and check it against its passport first."
            else:
                try:
                    returns.checked(
                        made,
                        by=request.user,  # type: ignore[arg-type]
                        note=str(typed["note"]),
                    )
                except AppError as refused:
                    error = refused.message
                else:
                    self.message_user(  # type: ignore[attr-defined]
                        request,
                        f"{order.order_number}: back in the vault. Finance can now refund it "
                        "with \u201cRefund\u2026\u201d.",
                    )
                    return None
        return _step_page(
            self,
            request,
            order,
            title=f"Check order {order.order_number} back in",
            heading="Back at the vault",
            action="return_checked",
            lines=[
                _pieces_line(order),
                f"Return reference: {made.reference}",
                f"Reason: {made.get_reason_display()}",
            ],
            fields=[
                {
                    "name": "on_camera",
                    "label": "Opened on camera and checked against its passport and photos",
                    "type": "checkbox",
                    "value": typed["on_camera"],
                },
                {
                    "name": "note",
                    "label": "How it came back (for staff)",
                    "type": "textarea",
                    "value": typed["note"],
                },
            ],
            warning="The pieces go back into the vault; the order becomes \u201creturned\u201d.",
            button="Check it in",
            error=error,
        )


@admin.register(Order)
class OrderAdmin(_DeliverySteps, ReadOnly, ModelAdmin):  # type: ignore[type-arg]
    # Build A2: the pieces' passports lead, then the order number.
    list_display = ("passports", "order_number", "state", "pieces", "total", "buyer", "created_at")
    list_display_links = ("order_number",)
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
                    "ship_by",
                    "seller_told_at",
                    "ship_reminder_sent_at",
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
        "seller_told_at",  # build E75
        "ship_reminder_sent_at",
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
        return super().get_queryset(request).prefetch_related("items__piece__passport")

    @admin.display(description="Passport")
    def passports(self, order: Order) -> SafeString:
        return passport_cells(
            [p for item in order.items.all() if (p := getattr(item.piece, "passport", None))]
        )

    def get_search_results(
        self, request: HttpRequest, queryset: QuerySet[Order], search_term: str
    ) -> tuple[QuerySet[Order], bool]:
        """The admin's own search, and the passport number however it is typed (A2)."""
        found, _ = super().get_search_results(request, queryset, search_term)
        number_path = "items__piece__passport__passport_number"
        by_passport = search_by_passport(queryset, found, search_term, number_path)
        return by_passport, True  # one row per piece: the list removes repeats

    subtotal = dollars_column("subtotal_minor", "Pieces")
    tax = dollars_column("tax_minor", "Sales tax")
    total = dollars_column("total_minor", "Total paid")
    reservation_deposit = dollars_column("reservation_deposit_minor", "Reservation deposit")
    inlines = (OrderItemInline, ShipmentInline, PaymentInline, RefundInline, ReturnInline)
    actions = (
        "hand_over",
        "hand_over_in_person",
        "mark_delivered",
        "decide_return",
        "return_checked",
        "refund",
        "refund_many",
    )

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

    # ---------- Several whole orders at once (build E37, decision D101) ----------

    @admin.action(
        description="Refund whole orders and put back on sale\u2026", permissions=["refund"]
    )
    def refund_many(self, request: HttpRequest, queryset: QuerySet[Order]) -> HttpResponse | None:
        orders = list(queryset.order_by("created_at", "id")[: refunds.AT_ONCE + 1])
        if len(orders) > refunds.AT_ONCE:
            self.message_user(
                request,
                f"Choose at most {refunds.AT_ONCE} orders at a time to refund together.",
                messages.WARNING,
            )
            return None
        post = request.POST
        running = post.get("run") == "yes"
        note = post.get("note", refunds.BULK_NOTE) if running else refunds.BULK_NOTE
        error = ""
        if running:
            if post.get("sure") != "yes":
                error = "Tick the box to confirm these are the orders to refund."
            elif not note.strip():
                error = "Type a note for staff, such as \u201cTest order\u201d."
            else:
                self._refund_each(request, orders, note)
                return None
        rows = [_bulk_row(order) for order in orders]
        to_refund = [row for row in rows if not row["refused"]]
        total = sum(row["amount_minor"] for row in to_refund)
        context = {
            **self.admin_site.each_context(request),
            "title": "Refund whole orders and put back on sale",
            "opts": self.model._meta,
            "rows": rows,
            "to_refund": to_refund,
            "total": to_refund[0]["order"].money(total) if to_refund else None,
            "note": note,
            "error": error,
            "action": "refund_many",
        }
        return TemplateResponse(request, "admin/orders/refund_many.html", context)

    def _refund_each(self, request: HttpRequest, orders: list[Order], note: str) -> None:
        """Each order on its own: one refused never stops the others."""
        done: list[str] = []
        for order in orders:
            try:
                made = refunds.refund_whole_and_relist(
                    order,
                    by=request.user,  # type: ignore[arg-type]
                    note=note,
                )
            except AppError as refused:
                self.message_user(
                    request,
                    f"{order.order_number} was not refunded: {refused.message}",
                    messages.WARNING,
                )
            else:
                done.append(f"{order.order_number} ({made.money(made.amount_minor)})")
        if done:
            count = f"{len(done)} order{'' if len(done) == 1 else 's'}"
            self.message_user(
                request,
                f"Refunded {count}: {', '.join(done)}. Pieces still in the vault go back "
                "on sale once Stripe confirms each refund, and each buyer gets a "
                "\u201crefund sent\u201d email.",
            )


def _bulk_row(order: Order) -> dict[str, Any]:
    """One order on the confirmation page: what it gives back, or why it is skipped."""
    try:
        planned = refunds.plan(order, scope=RefundScope.WHOLE)
    except AppError as refused:
        return {"order": order, "refused": refused.message, "amount_minor": 0, "pieces": []}
    pieces = [
        {"title": item.piece.title, "back_on_sale": refunds.can_relist(order, item)}
        for item in planned.items
    ]
    return {
        "order": order,
        "refused": "",
        "amount_minor": planned.amount_minor,
        "amount": order.money(planned.amount_minor),
        "pieces": pieces,
    }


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


# ---------- Refunds, one list for finance (build A2) ----------

REFUND_WORDS = {
    "succeeded": ("Sent", GOOD),
    "pending": ("Pending at Stripe", WAITING),
    "requires_action": ("Pending at Stripe", WAITING),
    "failed": ("Failed", STOPPED),
    "canceled": ("Cancelled", PLAIN),
}


@admin.register(OrderRefund)
class OrderRefundAdmin(ReadOnly, ModelAdmin):  # type: ignore[type-arg]
    """Every refund, newest first, read only: money is given back from the order list
    (\u201cRefund\u2026\u201d), never here. Support and finance see it (``view_orderrefund``)."""

    list_display = ("order_link", "amount", "status_word", "reason", "made_by", "when")
    list_display_links = None
    list_filter = ("reason", "money_back__status")
    list_select_related = ("order", "money_back", "created_by")
    search_fields = ("order__order_number", "order__buyer__email", "note")
    ordering = ("-created_at",)
    amount = dollars_column("amount_minor", "Amount")

    @admin.display(description="Order", ordering="order__order_number")
    def order_link(self, made: OrderRefund) -> SafeString:
        link = reverse("admin:orders_order_change", args=[made.order_id])
        return format_html('<a class="text-link" href="{}">{}</a>', link, made.order.order_number)

    @admin.display(description="Status", ordering="money_back__status")
    def status_word(self, made: OrderRefund) -> SafeString:
        words, tone = REFUND_WORDS.get(made.money_back.status, (made.money_back.status, PLAIN))
        return badge(words, tone)

    @admin.display(description="When", ordering="created_at")
    def when(self, made: OrderRefund) -> object:
        return made.created_at

    @admin.display(description="By", ordering="created_by__email")
    def made_by(self, made: OrderRefund) -> str:
        return made.created_by.email if made.created_by else "\u2014"

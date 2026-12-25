"""Stripe events, read only, for superusers checking what Stripe sent; sellers' payout
setup and ID checks; chargebacks (build E74). All read only: Stripe is where they change."""

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from apps.money.payments.disputes import reason_in_words
from apps.money.payments.models import Dispute, IdentityCheck, PayoutSetup, StripeEvent
from apps.platform.core.admin_look import ModelAdmin


@admin.register(StripeEvent)
class StripeEventAdmin(ModelAdmin):  # type: ignore[type-arg]
    list_display = ("id", "type", "livemode", "received_at", "processed_at")
    list_filter = ("type", "livemode")
    search_fields = ("id",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(PayoutSetup)
class PayoutSetupAdmin(ModelAdmin):  # type: ignore[type-arg]
    """Sellers' payout setup (build E58): read only; Stripe is where it changes."""

    list_display = (
        "user",
        "payouts_enabled",
        "bank_last4",
        "card_brand",
        "card_last4",
        "updated_at",
    )
    list_filter = ("payouts_enabled", "details_submitted")
    search_fields = ("user__email", "stripe_account_id")
    readonly_fields = tuple(field.name for field in PayoutSetup._meta.fields)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(IdentityCheck)
class IdentityCheckAdmin(ModelAdmin):  # type: ignore[type-arg]
    """Sellers' ID checks (build E59): the outcome only; the ID itself stays at Stripe."""

    list_display = ("user", "status", "error_code", "verified_at", "updated_at")
    list_filter = ("status",)
    search_fields = ("user__email", "stripe_session_id")
    readonly_fields = tuple(field.name for field in IdentityCheck._meta.fields)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(Dispute)
class DisputeAdmin(ModelAdmin):  # type: ignore[type-arg]
    """Chargebacks (build E74): read only. Answer them in Stripe's dashboard before
    ``evidence_due_by``; this list shows which are open and when each is due."""

    list_display = ("order", "amount", "why", "status", "evidence_due_by", "created_at")
    list_filter = ("status", "reason")
    search_fields = ("provider_dispute_id", "payment__order__order_number")
    readonly_fields = tuple(field.name for field in Dispute._meta.fields)
    list_select_related = ("payment__order",)

    @admin.display(description="Order", ordering="payment__order__order_number")
    def order(self, obj: Dispute) -> str:
        return str(obj.payment.order.order_number)

    @admin.display(description="Amount", ordering="amount_minor")
    def amount(self, obj: Dispute) -> str:
        from apps.platform.core.money import Money

        return str(Money(obj.amount_minor, obj.currency.upper()))

    @admin.display(description="Reason", ordering="reason")
    def why(self, obj: Dispute) -> str:
        return reason_in_words(obj.reason)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

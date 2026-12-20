"""Stripe events, read only, for superusers checking what Stripe sent."""

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from apps.money.payments.models import IdentityCheck, PayoutSetup, StripeEvent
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

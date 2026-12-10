"""Offers in the admin (build E44): read only, for support and disputes. Every
change goes through the offer rules. Staff see the seller's lowest price."""

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from apps.platform.core.admin_look import ModelAdmin, TabularInline
from apps.shop.offers.models import Conversation, ListingReservation, Message, Offer


class ReadOnly(ModelAdmin):  # type: ignore[type-arg]
    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


class MessageInline(TabularInline):  # type: ignore[type-arg]
    model = Message
    extra = 0
    fields = ("created_at", "kind", "sender", "body", "moderation_status", "moderation_reasons")
    readonly_fields = fields
    can_delete = False
    show_change_link = False

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(Conversation)
class ConversationAdmin(ReadOnly):
    list_display = ("listing", "buyer", "seller", "blocked_messages", "updated_at")
    search_fields = ("buyer__email", "seller__email")
    readonly_fields = ("listing", "buyer", "seller", "created_at", "updated_at")
    fields = readonly_fields
    inlines = (MessageInline,)

    @admin.display(description="Blocked messages")
    def blocked_messages(self, conversation: Conversation) -> int:
        return conversation.messages.filter(moderation_status="blocked").count()


@admin.register(Offer)
class OfferAdmin(ReadOnly):
    list_display = ("listing", "from_party", "money", "status", "expires_at", "created_at")
    list_filter = ("status", "from_party")
    readonly_fields = (
        "listing",
        "conversation",
        "from_party",
        "amount_minor",
        "status",
        "answers_offer",
        "expires_at",
        "decided_at",
        "created_at",
    )
    fields = readonly_fields


@admin.register(ListingReservation)
class ListingReservationAdmin(ReadOnly):
    list_display = ("listing", "buyer", "pay_by", "status")
    list_filter = ("status",)
    readonly_fields = ("listing", "offer", "buyer", "pay_by", "status", "created_at")
    fields = readonly_fields

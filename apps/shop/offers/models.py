"""Offers on seller listings (build E44; ML engineer's Part B, B3).

A buyer and the seller talk about one listing in one ``Conversation``. Its
``Message`` rows are text, offer events and Samwab's own lines. Each ``Offer``
belongs to a conversation; a counter is a new offer from the other party that
``answers_offer``. Accepting creates a ``ListingReservation``: the bag waits for
that buyer to pay at the offer price.
"""

from django.db import models

from apps.platform.core.models import BaseModel
from apps.platform.core.money import DEFAULT_CURRENCY, Money
from apps.shop.offers.enums import (
    MessageKind,
    Moderation,
    OfferStatus,
    Party,
    ReservationStatus,
)


class Conversation(BaseModel):
    listing = models.ForeignKey(
        "listings.Listing", on_delete=models.PROTECT, related_name="conversations"
    )
    buyer = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, related_name="buying_conversations"
    )
    seller = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, related_name="selling_conversations"
    )

    class Meta:
        db_table = "conversations"
        ordering = ("-updated_at",)
        constraints = (
            models.UniqueConstraint(
                fields=("listing", "buyer"), name="conversations_one_per_buyer"
            ),
            models.CheckConstraint(
                condition=~models.Q(buyer=models.F("seller")),
                name="conversations_not_with_yourself",
            ),
        )

    def __str__(self) -> str:
        return f"{self.buyer} about {self.listing_id}"

    def party(self, user_id: object) -> str | None:
        if user_id == self.buyer_id:
            return Party.BUYER
        if user_id == self.seller_id:
            return Party.SELLER
        return None


class Offer(BaseModel):
    listing = models.ForeignKey("listings.Listing", on_delete=models.PROTECT, related_name="offers")
    conversation = models.ForeignKey(Conversation, on_delete=models.PROTECT, related_name="offers")
    from_party = models.CharField(max_length=10, choices=Party.choices)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default=DEFAULT_CURRENCY, editable=False)
    status = models.CharField(max_length=20, choices=OfferStatus.choices, default=OfferStatus.OPEN)
    answers_offer = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="counters"
    )
    expires_at = models.DateTimeField()
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "offers"
        ordering = ("-created_at",)
        constraints = (
            models.CheckConstraint(
                condition=models.Q(status__in=OfferStatus.values), name="offers_status_known"
            ),
            models.CheckConstraint(
                condition=models.Q(from_party__in=Party.values), name="offers_party_known"
            ),
            models.CheckConstraint(
                condition=models.Q(amount_minor__gt=0), name="offers_amount_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(currency=DEFAULT_CURRENCY), name="offers_in_usd"
            ),
        )
        indexes = (models.Index(fields=("status", "expires_at"), name="offers_open_expiry_idx"),)

    def __str__(self) -> str:
        return f"{self.get_from_party_display()} offer {self.money}"

    @property
    def money(self) -> Money:
        return Money(self.amount_minor, self.currency)

    @property
    def to_party(self) -> str:
        return Party.SELLER if self.from_party == Party.BUYER else Party.BUYER


class Message(BaseModel):
    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="messages"
    )
    sender = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    kind = models.CharField(max_length=20, choices=MessageKind.choices)
    body = models.TextField(max_length=2000)
    offer = models.ForeignKey(
        Offer, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    moderation_status = models.CharField(
        max_length=20, choices=Moderation.choices, default=Moderation.ALLOWED
    )
    moderation_reasons = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = "messages"
        ordering = ("created_at",)
        constraints = (
            models.CheckConstraint(
                condition=models.Q(kind__in=MessageKind.values), name="messages_kind_known"
            ),
            models.CheckConstraint(
                condition=models.Q(moderation_status__in=Moderation.values),
                name="messages_moderation_known",
            ),
        )

    def __str__(self) -> str:
        return f"{self.get_kind_display()}: {self.body[:40]}"


class ListingReservation(BaseModel):
    listing = models.ForeignKey(
        "listings.Listing", on_delete=models.PROTECT, related_name="reservations"
    )
    offer = models.OneToOneField(Offer, on_delete=models.PROTECT, related_name="reservation")
    buyer = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="+")
    pay_by = models.DateTimeField()
    status = models.CharField(
        max_length=10, choices=ReservationStatus.choices, default=ReservationStatus.ACTIVE
    )

    class Meta:
        db_table = "listing_reservations"
        ordering = ("-created_at",)
        constraints = (
            models.UniqueConstraint(
                fields=("listing",),
                condition=models.Q(status=ReservationStatus.ACTIVE),
                name="listing_reservations_one_active",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=ReservationStatus.values),
                name="listing_reservations_status_known",
            ),
        )

    def __str__(self) -> str:
        return f"Reserved for {self.buyer} until {self.pay_by:%Y-%m-%d %H:%M}"

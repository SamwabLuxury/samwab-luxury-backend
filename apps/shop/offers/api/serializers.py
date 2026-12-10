"""What buyers and sellers see of offers and conversations (build E44).

Built per viewer. A buyer never sees the seller's lowest price, the auto-accept
setting or that an offer was declined automatically (it reads as ``declined``, B2).
The seller sees what she would receive after Samwab's fee.
"""

from typing import Any

from django.utils import timezone
from rest_framework import serializers

from apps.platform.core.api.money import MoneySerializer
from apps.shop.offers import services
from apps.shop.offers.enums import OfferStatus, Party
from apps.shop.offers.models import Conversation, Message, Offer
from apps.users.accounts.models import User

BUYER_STATUSES = [s for s in OfferStatus.values if s != OfferStatus.AUTO_DECLINED]


def offer_body(offer: Offer, viewer_party: str) -> dict[str, Any]:
    status = offer.status
    if viewer_party == Party.BUYER and status == OfferStatus.AUTO_DECLINED:
        status = OfferStatus.DECLINED
    is_open = status == OfferStatus.OPEN and offer.expires_at > timezone.now()
    my_turn = is_open and viewer_party == offer.to_party
    body: dict[str, Any] = {
        "id": offer.pk,
        "from_party": offer.from_party,
        "mine": offer.from_party == viewer_party,
        "amount": offer.money,
        "status": status,
        "expires_at": offer.expires_at,
        "can_accept": my_turn,
        "can_counter": my_turn,
        "can_decline": my_turn,
        "can_withdraw": is_open and viewer_party == Party.BUYER and offer.from_party == Party.BUYER,
        "you_receive": services.money(services.you_receive_minor(offer.amount_minor))
        if viewer_party == Party.SELLER
        else None,
    }
    return body


class OfferSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    from_party = serializers.ChoiceField(choices=Party.choices)
    mine = serializers.BooleanField(help_text="This person made it.")
    amount = MoneySerializer()
    status = serializers.ChoiceField(
        choices=OfferStatus.values,
        help_text="Buyers never see `auto_declined`: it reads as `declined`.",
    )
    expires_at = serializers.DateTimeField()
    can_accept = serializers.BooleanField()
    can_counter = serializers.BooleanField()
    can_decline = serializers.BooleanField()
    can_withdraw = serializers.BooleanField()
    you_receive = MoneySerializer(
        allow_null=True, help_text="Seller only: the amount minus Samwab's fee."
    )


class MessageSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=("text", "offer_event", "system"))
    mine = serializers.BooleanField()
    body = serializers.CharField()
    created_at = serializers.DateTimeField()
    offer = OfferSerializer(allow_null=True)
    blocked = serializers.BooleanField(
        help_text="Only on her own message that wasn't sent (contact sharing)."
    )
    warning = serializers.CharField(allow_blank=True)


def message_body(message: Message, viewer: User, party: str) -> dict[str, Any]:
    from apps.shop.offers.moderation import WARNING

    blocked = message.moderation_status == "blocked"
    return {
        "id": message.pk,
        "kind": message.kind,
        "mine": message.sender_id == viewer.pk,
        "body": message.body,
        "created_at": message.created_at,
        "offer": offer_body(message.offer, party) if message.offer is not None else None,
        "blocked": blocked,
        "warning": WARNING if blocked else "",
    }


class ListingSummarySerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    title = serializers.CharField()
    ask = MoneySerializer()
    photo_url = serializers.CharField(allow_blank=True)


class ReservationSerializer(serializers.Serializer):  # type: ignore[type-arg]
    amount = MoneySerializer()
    pay_by = serializers.DateTimeField()
    for_me = serializers.BooleanField(help_text="Buyer: reserved for her to pay.")


class ConversationSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    role = serializers.ChoiceField(choices=Party.choices, help_text="This person's side.")
    listing = ListingSummarySerializer()
    latest_offer = OfferSerializer(allow_null=True)
    reservation = ReservationSerializer(allow_null=True)
    updated_at = serializers.DateTimeField()


def _photo(conversation: Conversation) -> str:
    from apps.platform.core import emails as core_emails

    return core_emails.photo_url(conversation.listing.piece)


def conversation_body(conversation: Conversation, viewer: User) -> dict[str, Any]:
    party = conversation.party(viewer.pk) or Party.BUYER
    latest = conversation.offers.order_by("-created_at").first()
    reservation = services.active_reservation(conversation.listing)
    if reservation is not None and reservation.offer.conversation_id != conversation.pk:
        reservation = None  # reserved for someone else: buyers here don't learn the price
    listing = conversation.listing
    return {
        "id": conversation.pk,
        "role": party,
        "listing": {
            "id": listing.pk,
            "title": listing.piece.title,
            "ask": listing.ask,
            "photo_url": _photo(conversation),
        },
        "latest_offer": offer_body(latest, party) if latest is not None else None,
        "reservation": {
            "amount": reservation.offer.money,
            "pay_by": reservation.pay_by,
            "for_me": reservation.buyer_id == viewer.pk,
        }
        if reservation is not None
        else None,
        "updated_at": conversation.updated_at,
    }


class ConversationDetailSerializer(ConversationSerializer):
    messages = MessageSerializer(many=True)


class AmountSerializer(serializers.Serializer):  # type: ignore[type-arg]
    amount_minor = serializers.IntegerField(
        min_value=100, max_value=100_000_000, help_text="US cents."
    )


class MessagePostSerializer(serializers.Serializer):  # type: ignore[type-arg]
    body = serializers.CharField(max_length=2000, trim_whitespace=True)


class OfferSettingsSerializer(serializers.Serializer):  # type: ignore[type-arg]
    floor_minor = serializers.IntegerField(
        min_value=100,
        max_value=100_000_000,
        allow_null=True,
        help_text="Her lowest price (never shown to buyers); null for none.",
    )
    auto_accept_at_lowest = serializers.BooleanField(
        help_text="Accept offers at or above the lowest price automatically."
    )


class OffersOnListingSerializer(serializers.Serializer):  # type: ignore[type-arg]
    """On the public listing (E44): whether it takes offers and the smallest offer."""

    accepted = serializers.BooleanField()
    minimum = MoneySerializer(allow_null=True, help_text="Half the asking price.")
    reserved = serializers.BooleanField(help_text="An offer was accepted; waiting for payment.")

"""Offers and conversations under ``/api/v1/`` (build E44; Part B, B4). Signed in.
A conversation is visible only to its buyer and seller (anyone else: 404)."""

from typing import Any

from django.db.models import QuerySet
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.platform.core.exceptions import NotFoundError
from apps.platform.idempotency.api import idempotent
from apps.shop.listings.models import Listing
from apps.shop.offers import services
from apps.shop.offers.api.serializers import (
    AmountSerializer,
    ConversationDetailSerializer,
    ConversationSerializer,
    MessagePostSerializer,
    MessageSerializer,
    OfferSettingsSerializer,
    conversation_bodies,
    conversation_body,
    message_body,
)
from apps.shop.offers.models import Conversation, Offer
from apps.users.accounts.models import User

TAG = ["Offers"]


def _user(request: Request) -> User:
    return request.user  # type: ignore[return-value]


def _conversation(request: Request, id: str) -> Conversation:
    found = services.conversations_for(_user(request)).filter(pk=id).first()
    if found is None:
        raise NotFoundError()
    return found


def _offer(request: Request, id: str) -> Offer:
    user = _user(request)
    found = (
        Offer.objects.select_related("conversation")
        .filter(pk=id)
        .filter(conversation__in=services.conversations_for(user))
        .first()
    )
    if found is None:
        raise NotFoundError()
    return found


def _detail(conversation: Conversation, user: User) -> dict[str, Any]:
    party = conversation.party(user.pk) or "buyer"
    body = conversation_body(conversation, user)
    body["messages"] = [
        message_body(message, user, party)
        for message in services.visible_messages(conversation, user)
    ]
    return body


def _valid_uuid(value: str) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


class MakeOfferView(APIView):
    change_throttle_scope = "offers"  # build E80

    @extend_schema(
        summary="Make an offer",
        description="On a live seller's listing (Samwab's own stock takes no offers: 409 "
        "`offers_not_open`). At least half the asking price (422 `offer_too_low`, a rule "
        "shown to buyers) and below it (422 `offer_above_ask`: buy it instead). One open "
        "offer per piece (409 `offer_already_open`), 3 in 24 hours (409 `too_many_offers`); "
        "409 `listing_reserved` while someone's accepted offer waits for payment. Opens or "
        "reuses her conversation with the seller. The answer is the conversation; the "
        "offer may already read `declined` or `accepted`. Idempotency-Key required.",
        operation_id="offers_make",
        tags=TAG,
        request=AmountSerializer,
        responses={201: ConversationDetailSerializer},
    )
    @idempotent
    def post(self, request: Request, id: str) -> Response:
        listing = Listing.objects.filter(pk=id).first() if _valid_uuid(id) else None
        if listing is None:
            raise NotFoundError()
        body = AmountSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        offer = services.make_offer(listing, _user(request), body.validated_data["amount_minor"])
        conversation = services.conversations_for(_user(request)).get(pk=offer.conversation_id)
        return Response(
            ConversationDetailSerializer(_detail(conversation, _user(request))).data,
            status=status.HTTP_201_CREATED,
        )


class OfferSettingsView(APIView):
    change_throttle_scope = "offers"  # build E80

    @extend_schema(
        summary="My lowest price and auto-accept",
        description="The seller of a consigned listing only (anyone else: 404). Her lowest "
        "price is never shown to buyers; offers below it are declined automatically. "
        "422 `lowest_above_ask`. Auto-accept needs a lowest price.",
        operation_id="offers_settings",
        tags=TAG,
        request=OfferSettingsSerializer,
        responses=OfferSettingsSerializer,
    )
    def put(self, request: Request, id: str) -> Response:
        listing = Listing.objects.filter(pk=id).first() if _valid_uuid(id) else None
        # E80: anyone but her seller is refused before the body is read.
        if listing is None or listing.seller_id != _user(request).pk:
            raise NotFoundError()
        body = OfferSettingsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        found = services.offer_settings(
            listing,
            _user(request),
            floor_minor=body.validated_data["floor_minor"],
            auto_accept_at_lowest=body.validated_data["auto_accept_at_lowest"],
        )
        return Response(
            OfferSettingsSerializer(
                {
                    "floor_minor": found.floor_minor,
                    "auto_accept_at_lowest": found.auto_accept_at_lowest,
                }
            ).data
        )


class ConversationListView(APIView):
    @extend_schema(
        summary="My conversations",
        description="As buyer and as seller, newest first, with the latest offer and any "
        "reservation. `?listing={id}` (build E67): only those about that listing, for the "
        "piece page to show her own offer (the website draws the piece page once for every "
        "visitor, so it never carries hers). An unknown id gives an empty list.",
        operation_id="conversations_list",
        tags=TAG,
        parameters=[
            OpenApiParameter(
                "listing", OpenApiTypes.UUID, description="Only conversations about this listing."
            )
        ],
        responses=ConversationSerializer(many=True),
    )
    def get(self, request: Request) -> Response:
        user = _user(request)
        found: QuerySet[Conversation] = services.conversations_for(user)
        listing = request.query_params.get("listing")
        if listing is not None:
            found = found.filter(listing_id=listing) if _valid_uuid(listing) else found.none()
        return Response(
            ConversationSerializer(conversation_bodies(list(found[:100]), user), many=True).data
        )


class ConversationMessagesView(APIView):
    change_throttle_scope = "messages"  # build E80

    @extend_schema(
        summary="A conversation and its messages",
        description="Offers, counters and Samwab's lines in order. Her own blocked "
        "messages show with `blocked` and the warning; the other person never sees them.",
        operation_id="conversations_messages",
        tags=TAG,
        responses=ConversationDetailSerializer,
    )
    def get(self, request: Request, id: str) -> Response:
        if not _valid_uuid(id):
            raise NotFoundError()
        conversation = _conversation(request, id)
        return Response(ConversationDetailSerializer(_detail(conversation, _user(request))).data)

    @extend_schema(
        summary="Send a message",
        description="Checked first: a message that shares a phone number, email, link, "
        "social handle or a way to pay outside Samwab isn't delivered; it comes back with "
        "`blocked: true` and the warning (201 either way).",
        operation_id="conversations_send",
        tags=TAG,
        request=MessagePostSerializer,
        responses={201: MessageSerializer},
    )
    def post(self, request: Request, id: str) -> Response:
        if not _valid_uuid(id):
            raise NotFoundError()
        conversation = _conversation(request, id)
        body = MessagePostSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        user = _user(request)
        message = services.post_message(conversation, user, body.validated_data["body"])
        party = conversation.party(user.pk) or "buyer"
        return Response(
            MessageSerializer(message_body(message, user, party)).data,
            status=status.HTTP_201_CREATED,
        )


def _answer(
    action: str, summary: str, description: str, with_amount: bool = False
) -> type[APIView]:
    class AnswerView(APIView):
        change_throttle_scope = "offers"  # build E80

        @extend_schema(
            summary=summary,
            description=description,
            operation_id=f"offers_{action}",
            tags=TAG,
            request=AmountSerializer if with_amount else None,
            responses=ConversationDetailSerializer,
        )
        def post(self, request: Request, id: str) -> Response:
            if not _valid_uuid(id):
                raise NotFoundError()
            user = _user(request)
            offer = _offer(request, id)
            if action == "counter":
                body = AmountSerializer(data=request.data)
                body.is_valid(raise_exception=True)
                services.counter(offer, user, body.validated_data["amount_minor"])
            else:
                getattr(services, action)(offer, user)
            conversation = services.conversations_for(user).get(pk=offer.conversation_id)
            return Response(ConversationDetailSerializer(_detail(conversation, user)).data)

    AnswerView.__name__ = f"{action.title()}OfferView"
    return AnswerView


TURN = "409 `offer_closed` (answered, withdrawn or expired), 409 `not_your_turn`."
AcceptOfferView = _answer(
    "accept",
    "Accept an offer",
    "The other party's open offer. Reserves the piece for the buyer at that price for 24 "
    "hours (409 `listing_reserved` if another offer already holds it). " + TURN,
)
CounterOfferView = _answer(
    "counter",
    "Counter an offer",
    "A new amount from her side; the old offer reads `countered`. Same limits as an offer; "
    "a seller can't go below her lowest price (422 `counter_below_lowest_price`). " + TURN,
    with_amount=True,
)
DeclineOfferView = _answer("decline", "Decline an offer", "The other party's open offer. " + TURN)
WithdrawOfferView = _answer("withdraw", "Withdraw my offer", "A buyer's own open offer. " + TURN)

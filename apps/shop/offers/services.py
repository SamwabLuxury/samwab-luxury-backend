"""The offer rules (build E44; the ML engineer's Part B, chosen by the lead: D128).

* Offers only on a live **consigned** listing; Samwab's own stock has no offers.
* The buyer offers; the seller accepts, counters or declines; the buyer answers a
  counter the same way; a buyer can withdraw her open offer. Each offer lasts
  ``OFFER_LIFETIME`` (24 hours).
* One open offer per buyer per listing; at most ``MAX_BUYER_OFFERS_PER_DAY`` (3) from
  a buyer on a listing in 24 hours; under half the asking price is refused up front
  (that rule is shown to buyers); at or above the asking price she buys instead.
* The seller's lowest price (``Listing.floor_minor``) is never shown to a buyer. A
  buyer's offer below it is ``auto_declined`` and reads like any decline; a seller
  can't counter below it; with ``auto_accept_at_lowest`` an offer at or above it is
  accepted at once.
* Accepting locks the listing and reserves it for that buyer for ``PAY_WITHIN`` (24
  hours) at the offer price. Paying sells it and expires the other open offers;
  otherwise the reservation lapses and the listing is open again.
"""

import logging
import time
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.inventory.pieces.enums import Source
from apps.platform.audit import services as audit
from apps.platform.core.jobs import Counts
from apps.platform.core.money import Money
from apps.shop.listings.enums import ListingStatus
from apps.shop.listings.models import Listing
from apps.shop.offers import moderation
from apps.shop.offers.enums import (
    MessageKind,
    Moderation,
    OfferStatus,
    Party,
    ReservationStatus,
)
from apps.shop.offers.exceptions import (
    CounterBelowLowestError,
    ListingReservedError,
    LowestAboveAskError,
    NotYourTurnError,
    OfferAboveAskError,
    OfferAlreadyOpenError,
    OfferClosedError,
    OffersNotOpenError,
    OfferTooLowError,
    TooManyOffersError,
)
from apps.shop.offers.models import Conversation, ListingReservation, Message, Offer
from apps.users.accounts.models import User

logger = logging.getLogger(__name__)

OFFER_LIFETIME = timedelta(hours=24)
PAY_WITHIN = timedelta(hours=24)
MAX_BUYER_OFFERS_PER_DAY = 3
MIN_SHARE_OF_ASK = Decimal("0.5")
BLOCKS_BEFORE_FLAG = 3
BLOCK_WINDOW = timedelta(days=7)

DECLINED_BY_SELLER = "The seller didn't accept this offer."
DECLINED_BY_BUYER = "The buyer didn't accept this counter-offer."


# ---------- reading ----------


def takes_offers(listing: Listing) -> bool:
    return (
        listing.status == ListingStatus.LIVE
        and listing.piece.source == Source.CONSIGNED
        and listing.takes_offers  # build E62: her "Let buyers make offers" switch (S11)
    )


def minimum_offer_minor(listing: Listing) -> int:
    return int((Decimal(listing.ask_minor) * MIN_SHARE_OF_ASK).to_integral_value(ROUND_HALF_UP))


def active_reservation(listing: Listing) -> ListingReservation | None:
    return (
        ListingReservation.objects.filter(
            listing=listing, status=ReservationStatus.ACTIVE, pay_by__gt=timezone.now()
        )
        .select_related("offer")
        .first()
    )


def is_reserved(listing: Listing) -> bool:
    return active_reservation(listing) is not None


def you_receive_minor(amount_minor: int) -> int:
    """What the seller receives at that price, after Samwab's fee (server-side, B1)."""
    fee = (
        Decimal(amount_minor) * settings.CONSIGNMENT_FEE_BPS / Decimal(10_000)
    ).to_integral_value(ROUND_HALF_UP)
    return amount_minor - int(fee)


def conversations_for(user: User) -> QuerySet[Conversation]:
    from django.db.models import Q

    return (
        Conversation.objects.filter(Q(buyer=user) | Q(seller=user))
        .select_related("listing__piece", "buyer", "seller")
        .order_by("-updated_at")
    )


def visible_messages(conversation: Conversation, user: User) -> QuerySet[Message]:
    """Blocked messages are seen only by their sender (B6)."""
    from django.db.models import Q

    return (
        conversation.messages.filter(~Q(moderation_status=Moderation.BLOCKED) | Q(sender=user))
        .select_related("offer")
        .order_by("created_at")
    )


# ---------- helpers ----------


def _locked_listing(listing_id: Any) -> Listing:
    return (
        Listing.objects.select_for_update(of=("self",)).select_related("piece").get(pk=listing_id)
    )


def _line(
    conversation: Conversation, text: str, *, offer: Offer | None = None, by: User | None = None
) -> Message:
    found = Message.objects.create(
        conversation=conversation,
        sender=by,
        kind=MessageKind.OFFER_EVENT if by is not None else MessageKind.SYSTEM,
        body=text,
        offer=offer,
    )
    Conversation.objects.filter(pk=conversation.pk).update(updated_at=timezone.now())
    return found


def _open(offer: Offer) -> bool:
    return offer.status == OfferStatus.OPEN and offer.expires_at > timezone.now()


def _check_amount(listing: Listing, amount_minor: int) -> None:
    if amount_minor < minimum_offer_minor(listing):
        raise OfferTooLowError()
    if amount_minor >= listing.ask_minor:
        raise OfferAboveAskError()


def _check_buyer_limits(listing: Listing, buyer: User) -> None:
    mine = Offer.objects.filter(listing=listing, conversation__buyer=buyer, from_party=Party.BUYER)
    if mine.filter(status=OfferStatus.OPEN, expires_at__gt=timezone.now()).exists():
        raise OfferAlreadyOpenError()
    since = timezone.now() - timedelta(hours=24)
    if mine.filter(created_at__gte=since).count() >= MAX_BUYER_OFFERS_PER_DAY:
        raise TooManyOffersError()


def _close(offer: Offer, status: str) -> None:
    offer.status = status
    offer.decided_at = timezone.now()
    offer.save(update_fields=["status", "decided_at", "updated_at"])


def _party(conversation: Conversation, user: User) -> str:
    party = conversation.party(user.pk)
    if party is None:
        from apps.shop.offers.exceptions import ConversationNotFoundError

        raise ConversationNotFoundError()
    return party


def _buyer_offer(
    listing: Listing, conversation: Conversation, amount_minor: int, answers: Offer | None
) -> Offer:
    """A new buyer offer, then the seller's standing rules (B2)."""
    offer = Offer.objects.create(
        listing=listing,
        conversation=conversation,
        from_party=Party.BUYER,
        amount_minor=amount_minor,
        answers_offer=answers,
        expires_at=timezone.now() + OFFER_LIFETIME,
    )
    label = "Counter-offer" if answers else "Offer"
    _line(conversation, f"{label}: {offer.money}", offer=offer, by=conversation.buyer)
    floor = listing.floor_minor
    if floor is not None and amount_minor < floor:
        _close(offer, OfferStatus.AUTO_DECLINED)
        _line(conversation, DECLINED_BY_SELLER, offer=offer)
        audit.record("offer_auto_declined", offer, by=None, changes={"amount_minor": amount_minor})
    elif floor is not None and listing.auto_accept_at_lowest:
        _accept(listing, offer)
    else:
        _notify(offer, "new_offer" if answers is None else "countered")
    return offer


def _accept(listing: Listing, offer: Offer) -> ListingReservation:
    if is_reserved(listing):
        raise ListingReservedError()
    _close(offer, OfferStatus.ACCEPTED)
    pay_by = timezone.now() + PAY_WITHIN
    reservation = ListingReservation.objects.create(
        listing=listing, offer=offer, buyer=offer.conversation.buyer, pay_by=pay_by
    )
    _line(
        offer.conversation,
        f"Offer of {offer.money} accepted. The piece is reserved for the buyer, who has "
        "24 hours to pay.",
        offer=offer,
    )
    audit.record(
        "offer_accepted",
        offer,
        by=None,
        changes={"amount_minor": offer.amount_minor, "pay_by": pay_by.isoformat()},
    )
    _notify(offer, "accepted")
    return reservation


# ---------- what people do ----------


@transaction.atomic
def make_offer(listing: Listing, buyer: User, amount_minor: int) -> Offer:
    """A buyer's first offer, or a fresh one after the last was answered."""
    found = _locked_listing(listing.pk)
    if not takes_offers(found) or found.seller_id is None:
        raise OffersNotOpenError()
    if found.seller_id == buyer.pk:
        raise OffersNotOpenError("You can't make an offer on your own piece.")
    if is_reserved(found):
        raise ListingReservedError()
    _check_amount(found, amount_minor)
    _check_buyer_limits(found, buyer)
    conversation, _ = Conversation.objects.get_or_create(
        listing=found, buyer=buyer, defaults={"seller_id": found.seller_id}
    )
    return _buyer_offer(found, conversation, amount_minor, answers=None)


@transaction.atomic
def accept(offer: Offer, user: User) -> Offer:
    listing = _locked_listing(offer.listing_id)
    current = Offer.objects.select_for_update().select_related("conversation").get(pk=offer.pk)
    if not _open(current):
        raise OfferClosedError()
    if _party(current.conversation, user) != current.to_party:
        raise NotYourTurnError()
    if listing.status != ListingStatus.LIVE:
        raise OffersNotOpenError()
    _accept(listing, current)
    return current


@transaction.atomic
def counter(offer: Offer, user: User, amount_minor: int) -> Offer:
    listing = _locked_listing(offer.listing_id)
    current = Offer.objects.select_for_update().select_related("conversation").get(pk=offer.pk)
    if not _open(current):
        raise OfferClosedError()
    party = _party(current.conversation, user)
    if party != current.to_party:
        raise NotYourTurnError()
    if not takes_offers(listing):
        raise OffersNotOpenError()
    if is_reserved(listing):
        raise ListingReservedError()
    _check_amount(listing, amount_minor)
    if party == Party.SELLER:
        if listing.floor_minor is not None and amount_minor < listing.floor_minor:
            raise CounterBelowLowestError()
        _close(current, OfferStatus.COUNTERED)
        new = Offer.objects.create(
            listing=listing,
            conversation=current.conversation,
            from_party=Party.SELLER,
            amount_minor=amount_minor,
            answers_offer=current,
            expires_at=timezone.now() + OFFER_LIFETIME,
        )
        _line(current.conversation, f"Counter-offer: {new.money}", offer=new, by=user)
        _notify(new, "countered")
        return new
    # The buyer answers the seller's counter with her own.
    _close(current, OfferStatus.COUNTERED)
    _check_buyer_limits(listing, user)
    return _buyer_offer(listing, current.conversation, amount_minor, answers=current)


@transaction.atomic
def decline(offer: Offer, user: User) -> Offer:
    current = Offer.objects.select_for_update().select_related("conversation").get(pk=offer.pk)
    if not _open(current):
        raise OfferClosedError()
    if _party(current.conversation, user) != current.to_party:
        raise NotYourTurnError()
    _close(current, OfferStatus.DECLINED)
    text = DECLINED_BY_SELLER if current.from_party == Party.BUYER else DECLINED_BY_BUYER
    _line(current.conversation, text, offer=current)
    _notify(current, "declined")
    return current


@transaction.atomic
def withdraw(offer: Offer, user: User) -> Offer:
    current = Offer.objects.select_for_update().select_related("conversation").get(pk=offer.pk)
    if not _open(current):
        raise OfferClosedError()
    if current.from_party != Party.BUYER or _party(current.conversation, user) != Party.BUYER:
        raise NotYourTurnError("Only the buyer can withdraw her own offer.")
    _close(current, OfferStatus.WITHDRAWN)
    _line(current.conversation, "The buyer withdrew the offer.", offer=current)
    return current


@transaction.atomic
def offer_settings(
    listing: Listing, user: User, *, floor_minor: int | None, auto_accept_at_lowest: bool
) -> Listing:
    """The seller's lowest price and whether to accept offers at it automatically."""
    found = _locked_listing(listing.pk)
    if found.seller_id != user.pk or found.piece.source != Source.CONSIGNED:
        from apps.platform.core.exceptions import NotFoundError

        raise NotFoundError()
    if floor_minor is not None and floor_minor > found.ask_minor:
        raise LowestAboveAskError()
    before = {
        "floor_minor": found.floor_minor,
        "auto_accept_at_lowest": found.auto_accept_at_lowest,
    }
    found.floor_minor = floor_minor
    found.auto_accept_at_lowest = auto_accept_at_lowest and floor_minor is not None
    found.save(update_fields=["floor_minor", "auto_accept_at_lowest", "updated_at"])
    audit.record(
        "offer_settings_changed",
        found,
        by=user,
        changes={
            "before": before,
            "after": {
                "floor_minor": floor_minor,
                "auto_accept_at_lowest": found.auto_accept_at_lowest,
            },
        },
    )
    return found


@transaction.atomic
def post_message(conversation: Conversation, user: User, body: str) -> Message:
    """Free text, checked for contact sharing first (B6, D128)."""
    _party(conversation, user)
    decision = moderation.check(body)
    found = Message.objects.create(
        conversation=conversation,
        sender=user,
        kind=MessageKind.TEXT,
        body=body,
        moderation_status=decision.status,
        moderation_reasons=decision.reasons,
    )
    if decision.status == Moderation.BLOCKED:
        since = timezone.now() - BLOCK_WINDOW
        blocks = Message.objects.filter(
            sender=user, moderation_status=Moderation.BLOCKED, created_at__gte=since
        ).count()
        if blocks >= BLOCKS_BEFORE_FLAG:
            audit.record("chat_flagged", user, by=None, changes={"blocked_in_7_days": blocks})
    else:
        Conversation.objects.filter(pk=conversation.pk).update(updated_at=timezone.now())
        _notify_message(found)
    return found


# ---------- checkout and payment ----------


def checkout_price_minor(listing: Listing, buyer: User) -> int:
    """The price she pays: the accepted offer if the piece is reserved for her.
    Reserved for someone else: refused. Called with the listing row locked."""
    reservation = active_reservation(listing)
    if reservation is None:
        return listing.ask_minor
    if reservation.buyer_id != buyer.pk:
        raise ListingReservedError()
    return reservation.offer.amount_minor


def on_sold(listing: Listing) -> None:
    """The order was paid: the reservation is paid; open offers expire (B1)."""
    ListingReservation.objects.filter(listing=listing, status=ReservationStatus.ACTIVE).update(
        status=ReservationStatus.PAID, updated_at=timezone.now()
    )
    for offer in Offer.objects.filter(listing=listing, status=OfferStatus.OPEN).select_related(
        "conversation"
    ):
        _close(offer, OfferStatus.EXPIRED)
        _line(offer.conversation, "This piece has sold, so the offer closed.", offer=offer)


# ---------- jobs (5-minute runner) ----------


def expire_offers(until: float) -> Counts:
    counts: Counts = {"expired": 0, "left": 0}
    waiting = list(
        Offer.objects.filter(status=OfferStatus.OPEN, expires_at__lte=timezone.now())
        .order_by("expires_at")
        .values_list("pk", flat=True)
    )
    for index, pk in enumerate(waiting):
        if time.monotonic() >= until:
            counts["left"] = len(waiting) - index
            break
        with transaction.atomic():
            offer = Offer.objects.select_for_update().select_related("conversation").get(pk=pk)
            if offer.status != OfferStatus.OPEN or offer.expires_at > timezone.now():
                continue
            _close(offer, OfferStatus.EXPIRED)
            _line(offer.conversation, "This offer expired after 24 hours.", offer=offer)
            counts["expired"] += 1
    return counts


def lapse_unpaid_reservations(until: float) -> Counts:
    counts: Counts = {"lapsed": 0, "left": 0}
    waiting = list(
        ListingReservation.objects.filter(
            status=ReservationStatus.ACTIVE, pay_by__lte=timezone.now()
        )
        .order_by("pay_by")
        .values_list("pk", flat=True)
    )
    for index, pk in enumerate(waiting):
        if time.monotonic() >= until:
            counts["left"] = len(waiting) - index
            break
        with transaction.atomic():
            reservation = (
                ListingReservation.objects.select_for_update()
                .select_related("offer__conversation", "listing")
                .get(pk=pk)
            )
            if reservation.status != ReservationStatus.ACTIVE:
                continue
            if reservation.listing.order_items.filter(holds_listing=True).exists():
                continue  # she is paying right now: the checkout hold decides
            reservation.status = ReservationStatus.LAPSED
            reservation.save(update_fields=["status", "updated_at"])
            _line(
                reservation.offer.conversation,
                "The buyer didn't pay within 24 hours, so the piece is available again.",
                offer=reservation.offer,
            )
            audit.record("reservation_lapsed", reservation, by=None)
            counts["lapsed"] += 1
    return counts


# ---------- emails ----------


def _notify(offer: Offer, event: str) -> None:
    from apps.shop.offers import emails

    transaction.on_commit(lambda: emails.send_offer_email(offer.pk, event))


def _notify_message(message: Message) -> None:
    from apps.shop.offers import emails

    transaction.on_commit(lambda: emails.send_message_email(message.pk))


def money(minor: int) -> Money:
    return Money(minor, "USD")

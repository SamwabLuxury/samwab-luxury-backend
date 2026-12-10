"""Offer emails (build E44), in the house email frame. Sent after the commit; a mail
failure is logged and never undoes the offer. Never the seller's lowest price."""

import logging
from datetime import timedelta
from typing import Any

from django.conf import settings

from apps.platform.core import emails as core_emails
from apps.shop.offers.enums import MessageKind, OfferStatus, Party
from apps.shop.offers.models import Message, Offer

logger = logging.getLogger(__name__)
MESSAGE_EMAIL_QUIET = timedelta(hours=1)


def deliver(message: Any) -> None:
    message.send()


def _send(to: str, subject: str, context: dict[str, Any]) -> None:
    try:
        deliver(core_emails.compose(subject, "offers/emails/offer", context, [to]))
    except Exception:  # an email outage must never undo the offer
        logger.exception("offer email could not be sent: %s", subject)


def _context(offer: Offer, heading: str, lines: list[str], button: str) -> dict[str, Any]:
    piece = offer.listing.piece
    return {
        "eyebrow": "Offers",
        "heading": heading,
        "preheader": lines[0] if lines else heading,
        "title": piece.title,
        "lines": lines,
        "hero_url": core_emails.photo_url(piece),
        "hero_alt": piece.title,
        "button_url": settings.CONVERSATION_PAGE_URL.format(conversation_id=offer.conversation_id),
        "button_label": button,
        "rows": [],
    }


def send_offer_email(offer_id: Any, event: str) -> None:
    from apps.shop.offers.services import money, you_receive_minor

    offer = (
        Offer.objects.select_related(
            "conversation__buyer", "conversation__seller", "listing__piece"
        )
        .filter(pk=offer_id)
        .first()
    )
    if offer is None:
        return
    buyer, seller = offer.conversation.buyer, offer.conversation.seller
    title = offer.listing.piece.title
    receive = money(you_receive_minor(offer.amount_minor))
    if event in ("new_offer", "countered") and offer.status == OfferStatus.OPEN:
        if offer.from_party == Party.BUYER:
            verb = "offered" if event == "new_offer" else "countered with"
            _send(
                seller.email,
                f"New offer on your {title}: {offer.money}",
                _context(
                    offer,
                    "You have a new offer.",
                    [
                        f"A buyer {verb} {offer.money} for your {title}.",
                        f"You'd receive {receive} after Samwab's fee.",
                        "Accept, counter or decline within 24 hours.",
                    ],
                    "Answer the offer",
                ),
            )
        else:
            _send(
                buyer.email,
                f"The seller countered: {offer.money}",
                _context(
                    offer,
                    "The seller made a counter-offer.",
                    [
                        f"The seller of the {title} countered with {offer.money}.",
                        "Accept, counter or decline within 24 hours.",
                    ],
                    "See the offer",
                ),
            )
    elif event == "accepted":
        _send(
            buyer.email,
            f"Offer accepted: pay {offer.money} within 24 hours",
            _context(
                offer,
                "Your offer was accepted.",
                [
                    f"The {title} is reserved for you at {offer.money}.",
                    "Pay within 24 hours, or it becomes available to others again.",
                ],
                "Pay now",
            ),
        )
        _send(
            seller.email,
            f"Offer accepted on your {title}",
            _context(
                offer,
                "An offer was accepted.",
                [
                    f"{offer.money} was accepted for your {title}; you'd receive {receive}.",
                    "The buyer has 24 hours to pay. We'll tell you when they do.",
                ],
                "See the conversation",
            ),
        )
    elif event == "declined":
        if offer.from_party == Party.BUYER:
            to, line = buyer.email, "The seller didn't accept this offer."
        else:
            to, line = seller.email, "The buyer didn't accept your counter-offer."
        _send(
            to,
            f"About your offer on the {title}",
            _context(offer, line, [line], "See the conversation"),
        )


def send_message_email(message_id: Any) -> None:
    """At most one email an hour per conversation and sender, so chat isn't noisy."""
    message = (
        Message.objects.select_related(
            "conversation__buyer", "conversation__seller", "conversation__listing__piece", "sender"
        )
        .filter(pk=message_id, kind=MessageKind.TEXT)
        .first()
    )
    if message is None or message.sender is None:
        return
    conversation = message.conversation
    recent = (
        Message.objects.filter(
            conversation=conversation,
            sender=message.sender,
            kind=MessageKind.TEXT,
            created_at__gte=message.created_at - MESSAGE_EMAIL_QUIET,
            created_at__lt=message.created_at,
        )
        .exclude(moderation_status="blocked")
        .exists()
    )
    if recent:
        return
    to = conversation.seller if message.sender_id == conversation.buyer_id else conversation.buyer
    who = "The buyer" if message.sender_id == conversation.buyer_id else "The seller"
    piece = conversation.listing.piece
    context = {
        "eyebrow": "Messages",
        "heading": "You have a new message.",
        "preheader": f"{who} wrote about the {piece.title}.",
        "title": piece.title,
        "lines": [f"{who} wrote about the {piece.title}:", f"“{message.body[:300]}”"],
        "hero_url": core_emails.photo_url(piece),
        "hero_alt": piece.title,
        "button_url": settings.CONVERSATION_PAGE_URL.format(conversation_id=conversation.pk),
        "button_label": "Reply",
        "rows": [],
    }
    try:
        deliver(
            core_emails.compose(
                f"New message about the {piece.title}", "offers/emails/offer", context, [to.email]
            )
        )
    except Exception:
        logger.exception("message email could not be sent")

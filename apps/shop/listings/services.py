"""Writes to listings. Every change to a listing goes through a function here.

Statuses move only as ``state.py`` allows, under a row lock, so two staff
members acting at once cannot both publish or withdraw. Every write records an
audit event in the same transaction.
"""

from datetime import UTC
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import dateformat, timezone

from apps.inventory.pieces.enums import CustodyStatus, MediaKind, VerificationStatus
from apps.platform.audit import services as audit
from apps.platform.core import emails as core_emails
from apps.platform.core.exceptions import NotFoundError
from apps.shop.listings import selectors
from apps.shop.listings.enums import Fulfilment, ListingStatus
from apps.shop.listings.exceptions import (
    DropAlreadyAnnouncedError,
    ListingClosedError,
    ListingHeldError,
    ListingNotReadyError,
    PieceAlreadyListedError,
    SavedLimitReachedError,
)
from apps.shop.listings.models import Drop, Listing, ListingPriceChange, SavedListing
from apps.shop.listings.state import LISTING
from apps.users.accounts.models import User
from apps.users.mailing_list import services as mailing_list


@transaction.atomic
def create_listing(listing: Listing, *, by: User) -> Listing:
    """Save a new draft. The seller is always the piece's current owner."""
    listing.seller = listing.piece.current_owner
    listing.status = ListingStatus.DRAFT
    # The database decides "one open listing per piece", so two staff members
    # drafting at the same moment cannot both succeed.
    listing.full_clean(validate_constraints=False)
    try:
        with transaction.atomic():
            listing.save()
    except IntegrityError as clash:
        raise PieceAlreadyListedError() from clash
    audit.record_saved(listing, before=None, by=by)
    return listing


def _locked(listing: Listing) -> Listing:
    return (
        Listing.objects.select_for_update(of=("self",)).select_related("piece").get(pk=listing.pk)
    )


def missing_before_publishing(listing: Listing) -> list[str]:
    """What still stops this listing going live; empty when it is ready."""
    piece = listing.piece
    missing = []
    if piece.verification_status == VerificationStatus.NOT_AUTHENTIC:
        missing.append("The piece was found not authentic and cannot be sold.")
    if (
        listing.fulfilment == Fulfilment.FROM_VAULT
        and piece.custody_status != CustodyStatus.IN_VAULT
    ):
        missing.append(
            f"The piece is not in the vault (it is {piece.get_custody_status_display().lower()})."
        )
    if not piece.photos.filter(kind=MediaKind.LISTING).exists():
        missing.append("Add at least one listing photo to the piece.")
    return missing


def _move(listing: Listing, to: str, *, verb: str, by: User | None) -> Listing:
    current = _locked(listing)
    was = current.status
    LISTING.check(was, to)
    if to == ListingStatus.LIVE:
        missing = missing_before_publishing(current)
        if missing:
            raise ListingNotReadyError(" ".join(missing))
        current.published_at = timezone.now()
    if to == ListingStatus.SOLD:
        current.sold_at = timezone.now()
    current.status = to
    current.save(update_fields=["status", "published_at", "sold_at", "updated_at"])
    audit.record(verb, current, by=by, changes={"status": {"from": was, "to": to}})
    listing.status, listing.published_at = current.status, current.published_at
    listing.sold_at = current.sold_at
    return current


@transaction.atomic
def publish_listing(listing: Listing, *, by: User) -> Listing:
    """Put a draft on sale. Refused with every missing step listed (HTTP 422)."""
    return _move(listing, ListingStatus.LIVE, verb="published", by=by)


@transaction.atomic
def withdraw_listing(listing: Listing, *, by: User) -> Listing:
    """Take a draft or live listing off sale. A withdrawn listing stays closed.

    Refused while a buyer's checkout holds it (409 ``listing_held``): wait for the
    payment or for the hold to run out.
    """
    held = listing.order_items.filter(
        order__status="pending_payment", order__hold_until__gt=timezone.now()
    )
    if held.exists():
        raise ListingHeldError()
    return _move(listing, ListingStatus.WITHDRAWN, verb="withdrawn", by=by)


def mark_sold(listing: Listing) -> Listing:
    """A paid order sold the piece. Called by orders inside their transaction."""
    return _move(listing, ListingStatus.SOLD, verb="sold", by=None)


@transaction.atomic
def change_ask(listing: Listing, *, ask_minor: int, by: User) -> Listing:
    """Change the asking price of an open listing, keeping the old price in its history."""
    current = _locked(listing)
    if not current.is_open:
        raise ListingClosedError()
    old = current.ask_minor
    if ask_minor == old:
        return current
    before = audit.snapshot(current)
    current.ask_minor = ask_minor
    current.full_clean(validate_constraints=False)
    current.save(update_fields=["ask_minor", "updated_at"])
    ListingPriceChange.objects.create(
        listing=current, old_ask_minor=old, new_ask_minor=ask_minor, changed_by=by
    )
    audit.record_saved(current, before=before, by=by)
    listing.ask_minor = ask_minor
    return current


def set_featured(listing: Listing, *, featured: bool, by: User) -> Listing:
    """Put a piece in the home page's featured spot, or take it out (build E28).
    Any listing may be featured; only live ones are shown, so a sold piece drops out."""
    current = _locked(listing)
    if current.is_featured == featured:
        return current
    before = audit.snapshot(current)
    current.is_featured = featured
    current.save(update_fields=["is_featured", "updated_at"])
    audit.record_saved(current, before=before, by=by)
    listing.is_featured = featured
    return current


def save_listing(user: User, listing_id: UUID) -> SavedListing:
    """Save a piece for later. Saving one already saved returns the first save.

    Only a piece this person may open can be saved (anything else is 404, as on the
    listing page). At most ``MAX_SAVED_LISTINGS`` per account. Nothing is held.
    """
    found = SavedListing.objects.filter(user=user, listing_id=listing_id).first()
    if found is not None:
        return found
    if not selectors.visible_listings(user).filter(pk=listing_id).exists():
        raise NotFoundError()
    if SavedListing.objects.filter(user=user).count() >= settings.MAX_SAVED_LISTINGS:
        raise SavedLimitReachedError()
    try:
        with transaction.atomic():
            return SavedListing.objects.create(user=user, listing_id=listing_id)
    except IntegrityError:  # the same person saved it from two devices at once
        return SavedListing.objects.get(user=user, listing_id=listing_id)


def unsave_listing(user: User, listing_id: UUID) -> None:
    """Remove a piece from the saved list. Removing one not saved does nothing."""
    SavedListing.objects.filter(user=user, listing_id=listing_id).delete()


def _drop_email(drop: Drop) -> dict[str, object]:
    """What the drop announcement shows (build E32b): when members and everyone else
    get in, when it closes, how many pieces; the first lot's photo on top."""
    lots = list(drop.lots.select_related("listing__piece").order_by("lot_number"))
    first = lots[0].listing.piece if lots else None
    early = settings.DROP_EARLY_HOURS
    return {
        "drop": drop,
        "drop_url": settings.DROP_PAGE_URL.format(number=drop.number),
        "early_hours": early,
        "preheader": f"List members get in {early} hours early: {_when(drop.early_at)}.",
        "eyebrow": f"Drop {drop.number:02d} · {_pieces(len(lots))}",
        "heading": f"{drop.name} opens to you first.",
        "hero_url": core_emails.photo_url(first) if first else "",
        "hero_alt": first.title if first else "",
        "button_url": settings.DROP_PAGE_URL.format(number=drop.number),
        "button_label": "See the drop",
        "rows": [
            {"label": "You can buy from", "value": _when(drop.early_at)},
            {"label": "Everyone else from", "value": _when(drop.public_at)},
            {"label": "Closes", "value": _when(drop.closes_at)},
            {"label": "Pieces", "value": _pieces(len(lots))},
        ],
    }


def _pieces(count: int) -> str:
    return f"{count} piece" if count == 1 else f"{count} pieces"


def _when(moment: Any) -> str:
    """A time in words, in UTC: "Thursday 5 December, 18:00 UTC"."""
    return dateformat.format(moment.astimezone(UTC), "l j F, H:i") + " UTC"


def announce_drop(drop: Drop, *, by: User) -> tuple[int, int]:
    """Email every confirmed list member about a drop, once. Returns (sent, failed)."""
    with transaction.atomic():
        current = Drop.objects.select_for_update().get(pk=drop.pk)
        if current.announced_at is not None:
            raise DropAlreadyAnnouncedError()
        current.announced_at = timezone.now()
        current.save(update_fields=["announced_at", "updated_at"])
    sent, failed = mailing_list.email_members(
        f"{current.name}: list members get in early", "mailing_list/drop", _drop_email(current)
    )
    audit.record("announced", current, by=by, changes={"sent": sent, "failed": failed})
    drop.announced_at = current.announced_at
    return sent, failed

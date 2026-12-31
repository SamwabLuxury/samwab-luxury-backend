"""The sell flow's step 6: her checked bag goes live (ML handoff "Going live"; build E43).

Only the "list now" path (S11 → S14 → S15): she sets her asking price (and, if she
likes, the lowest price she would accept), ticks the five agreement points, signs
the consignment agreement in force by typing her name, and her bag becomes:

* a ``Piece`` (consigned, still with her, owned by her, not yet authenticated:
  buyers see "Authenticated before it ships", build E53);
* listing photos copied from her public check photos (never the serial code,
  receipt or card slots), in the capture protocol's order;
* a live ``Listing`` shipped from her home, with Samwab's fee at the time, her signed
  agreement and the points she ticked.

Authenticating first (S12), payout setup (S13) and shipping a sold bag (step 7) are
later builds. Until shipping from a seller exists, checkout refuses bags still with
their owner (``SELLER_HELD_SALES_OPEN``).
"""

from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.inventory.catalog.enums import ConditionGrade, Department
from apps.inventory.pieces.enums import MediaKind, Source, VerificationStatus
from apps.inventory.pieces.models import Media, Piece
from apps.inventory.pieces.services import register_piece, set_verification
from apps.inventory.submissions.enums import (
    AuthenticationRoute,
    FirstCheckStatus,
    QualityStatus,
    SubmissionStatus,
)
from apps.inventory.submissions.exceptions import (
    AgreementPointsMissingError,
    FloorAboveAskError,
    NotReadyToListError,
)
from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.state import SUBMISSION
from apps.platform.audit import services as audit
from apps.shop.listings import services as listings
from apps.shop.listings.enums import Fulfilment
from apps.shop.listings.models import Listing
from apps.shop.pricing.services import grade_for
from apps.shop.pricing.services import latest as latest_price
from apps.users.legal import services as legal
from apps.users.legal.enums import DocumentKind

# S14: one tick box each (the ML handoff's seller agreement).
AGREEMENT_POINTS = {
    "samwab_fee": "Samwab's fee is taken from the sale price.",
    "failed_sale_fee": "A 5% fee applies only if the sale fails through my fault "
    "(a fake, a different bag, or not shipping in time).",
    "tag_and_fingerprint": "My bag will carry a Samwab tag and be fingerprinted.",
    "independent_couriers": "I ship through an independent courier.",
    "payout_timing": "I'm paid after the buyer's return window ends.",
}


def listing_title(submission: SellSubmission) -> str:
    """Her listing's title: the design, then colour and material (also sent to the price job)."""
    design = submission.confirmed_product_model
    name = design.name if design is not None else "Bag"
    detail = " ".join(part for part in (submission.colour, submission.material) if part)
    return f"{name}, {detail}" if detail else name


def _grade(submission: SellSubmission) -> str:
    found = latest_price(submission)
    if found is not None and found.grade in ConditionGrade.values:
        return found.grade
    return grade_for(submission)


def _copy_photos(submission: SellSubmission, piece: Piece) -> int:
    photos = (
        submission.photos.filter(
            is_current=True,
            quality_status=QualityStatus.OK,
            capture_shot__is_public=True,
        )
        .select_related("capture_shot")
        .order_by("capture_shot__sort_order", "created_at")
    )
    copied = 0
    for order, photo in enumerate(photos):
        Media.objects.create(
            piece=piece,
            kind=MediaKind.LISTING,
            file=photo.file.name,
            sha256=photo.sha256,
            width=photo.width,
            height=photo.height,
            sort_order=order,
            label=photo.capture_shot.name[:60],
        )
        copied += 1
    return copied


@transaction.atomic
def list_submission(
    submission: SellSubmission,
    *,
    ask_minor: int,
    floor_minor: int | None,
    agreement_version: str,
    signed_name: str,
    agreed: list[str],
    ip_address: str | None,
    user_agent: str = "",
    takes_offers: bool = True,
) -> Listing:
    """Her accepted bag goes live. Refused with every problem named."""
    found = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    design = found.confirmed_product_model
    if found.status != SubmissionStatus.ACCEPTED or design is None:
        raise NotReadyToListError()
    if floor_minor is not None and floor_minor > ask_minor:
        raise FloorAboveAskError()
    from apps.inventory.submissions import authenticate_first

    authenticate_first.check_can_list(found)  # build E55
    from apps.money.payments import payout_setup

    payout_setup.check_can_list(found.seller)  # build E58: S13, when required
    from apps.money.payments import identity_check

    identity_check.check_can_list(found.seller)  # build E59: S1.3, when required
    missing = [code for code in AGREEMENT_POINTS if code not in set(agreed)]
    if missing:
        raise AgreementPointsMissingError(
            errors=[
                {
                    "field": code,
                    "code": "agreement_point_missing",
                    "message": AGREEMENT_POINTS[code],
                }
                for code in missing
            ]
        )
    seller = found.seller
    signed = legal.accept(
        seller,
        kind=DocumentKind.CONSIGNMENT_AGREEMENT,
        version=agreement_version,
        ip_address=ip_address,
        user_agent=user_agent,
        signed_name=signed_name,
    )

    piece = register_piece(
        Piece(
            category=design.category,
            brand=design.brand,
            product_model=design,
            # The design's department; Women when the catalog has none for it (D126).
            department=design.department or Department.WOMEN,
            title=listing_title(found),
            size_label=found.size_label[:20],
            production_year=found.production_year,
            source=Source.CONSIGNED,
            home_country="US",
            current_owner=seller,
            condition_grade=_grade(found),
            checked_with="",
        ),
        by=seller,
    )
    _copy_photos(found, piece)
    if found.first_check_status == FirstCheckStatus.PASSED:
        # Build E55: LegitApp authenticated it before listing; buyers see so.
        Piece.objects.filter(pk=piece.pk).update(
            checked_with="LegitApp", check_reference=found.first_check_reference
        )
        piece.refresh_from_db()
        set_verification(
            piece, to=VerificationStatus.VERIFIED, by=found.first_check_decided_by or seller
        )
    elif not found.authentication_route:
        found.authentication_route = AuthenticationRoute.BEFORE_SHIPPING
        found.save(update_fields=["authentication_route", "updated_at"])

    listing = Listing(
        piece=piece,
        fulfilment=Fulfilment.FROM_HOME,
        ask_minor=ask_minor,
        floor_minor=floor_minor,
        fee_bps=settings.CONSIGNMENT_FEE_BPS,
        agreement_acceptance=signed,
        agreed_points=list(AGREEMENT_POINTS),
        takes_offers=takes_offers,  # build E62 (S11)
    )
    listing.listed_by_owner = True  # type: ignore[attr-defined]
    listings.create_listing(listing, by=seller)
    from apps.inventory.submissions import price_hold

    # Build E77: a price far under our range waits for staff (a common sign of a fake).
    held_against = price_hold.too_low(found, ask_minor)
    if held_against is None:
        listings.publish_listing(listing, by=seller)

    SUBMISSION.check(found.status, SubmissionStatus.LISTED)
    found.status = SubmissionStatus.LISTED
    found.piece, found.listing, found.listed_at = piece, listing, timezone.now()
    fields = ["status", "piece", "listing", "listed_at", "updated_at"]
    if held_against is not None:
        found.price_held_at, found.price_hold_low_minor = timezone.now(), held_against
        fields += ["price_held_at", "price_hold_low_minor"]
    found.save(update_fields=fields)
    from apps.inventory.submissions import emails

    if held_against is None:
        emails.queue(found, "listed", str(listing.pk))  # when held: once staff release it
    audit.record(
        "listed",
        found,
        by=seller,
        changes={
            "listing": str(listing.pk),
            "ask_minor": ask_minor,
            "floor_minor": floor_minor,
            "held_for_price_check": held_against is not None,
        },
    )
    return listing


def agreement_points() -> list[dict[str, Any]]:
    return [{"code": code, "text": text} for code, text in AGREEMENT_POINTS.items()]

"""Authenticate first (build E55; the Figma's S10.5, S12, S15; the ML team, 17 Dec 2026).

An independent authenticator (LegitApp) checks every bag Samwab sells, from photos. The
seller chooses when (S12): **authenticate first**, before it goes live (buyers see
"Authenticated by LegitApp"), or **list now**, authenticated before it ships to the buyer.

* **Required.** The most copied designs are always authenticated first, whatever our
  check said (``AuthenticateFirstRule`` with mode ``required``; staff edit the list).
  Staff may also mark one bag that looks off. Her screen says why (S10.5).
* **Offered.** A design with any active rule may be authenticated first; for other
  designs S12 says "Not available for this model yet".
* **Rules apply to new bags.** A bag copies its design's rule when she confirms the
  design; a later change to the rule leaves it alone.
* **LegitApp by hand.** There is no LegitApp connection yet: staff send the bag and
  record LegitApp's case ID and verdict in the admin. A pass lets it list with
  "Authenticated by LegitApp"; a fail declines it (never listed, no buyer involved).
  Each verdict goes to the photo service as an outcome.
* **Authenticate now (build E64, S15).** A bag she listed without it, while it is on sale
  and its design is offered: she asks, staff send it to LegitApp the same way, and it
  stays on sale meanwhile. A pass shows "Authenticated by LegitApp" on her live listing;
  a fail takes it off sale and declines it. If it sells first, the check before shipping
  still applies.
"""

from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.inventory.catalog.models import ProductModel
from apps.inventory.submissions.enums import (
    AuthenticateFirstMode,
    AuthenticateFirstReason,
    AuthenticationRoute,
    FirstCheckStatus,
    SubmissionStatus,
)
from apps.inventory.submissions.exceptions import (
    AuthenticateFirstRequiredError,
    AuthenticateFirstUnavailableError,
    AuthenticateNowUnavailableError,
    AuthenticationRouteLockedError,
    FirstCheckNotPassedError,
    FirstCheckStepError,
    NotReadyToListError,
)
from apps.inventory.submissions.models import AuthenticateFirstRule, SellSubmission
from apps.platform.audit import services as audit
from apps.shop.listings.enums import ListingStatus
from apps.shop.listings.models import Listing
from apps.users.accounts.models import User

R = AuthenticationRoute
F = FirstCheckStatus

FIRST_CHECK_WORDS = {
    F.REQUESTED: "We’re sending your bag’s photos to LegitApp. We’ll email you the result.",
    F.WITH_LEGITAPP: "LegitApp is authenticating your bag. We’ll email you the result.",
    F.PASSED: "LegitApp authenticated your bag. Your listing shows “Authenticated by LegitApp”.",
    F.FAILED: "Your bag didn’t pass LegitApp’s authentication, so we can’t list it.",
}
# Build E64: the same steps for a bag already on sale (S15).
LISTED_WORDS = {
    **FIRST_CHECK_WORDS,
    F.PASSED: "LegitApp authenticated your bag. Your listing now shows “Authenticated by "
    "LegitApp”.",
    F.FAILED: "Your bag didn’t pass LegitApp’s authentication, so we’ve taken it off sale.",
}


def rule_for(design: ProductModel | None) -> AuthenticateFirstRule | None:
    if design is None:
        return None
    return AuthenticateFirstRule.objects.filter(product_model=design, is_active=True).first()


def copy_rule(submission: SellSubmission) -> None:
    """When she confirms the design (inside that transaction): what its rule says now.
    A staff mark stays."""
    rule = rule_for(submission.confirmed_product_model)
    submission.authenticate_first_offered = rule is not None
    if submission.authenticate_first_reason != AuthenticateFirstReason.STAFF:
        required = rule is not None and rule.mode == AuthenticateFirstMode.REQUIRED
        submission.authenticate_first_required = required
        submission.authenticate_first_reason = (
            AuthenticateFirstReason.MODEL_LIST if required else AuthenticateFirstReason.NONE
        )
    submission.save(
        update_fields=[
            "authenticate_first_offered",
            "authenticate_first_required",
            "authenticate_first_reason",
            "updated_at",
        ]
    )


def why(submission: SellSubmission) -> str | None:
    """S10.5's "Why", in her words."""
    from apps.inventory.submissions.review import design_name

    if not submission.authenticate_first_required:
        return None
    if submission.authenticate_first_reason == AuthenticateFirstReason.STAFF:
        return (
            "It passed our checks. Our team would like an independent authenticator to see it "
            "before it’s listed."
        )
    return (
        f"It passed our checks. The {design_name(submission)} is among the most copied bags, "
        "so we always have it authenticated first."
    )


def body(submission: SellSubmission) -> dict[str, Any] | None:
    """Her bag's authentication, for her screens (S10.5, S12, S15); ``None`` before it is
    accepted."""
    failed = submission.first_check_status == F.FAILED
    if submission.status not in (SubmissionStatus.ACCEPTED, SubmissionStatus.LISTED) and not (
        failed
    ):
        return None
    required = submission.authenticate_first_required
    status = submission.first_check_status or None
    words = LISTED_WORDS if submission.authenticated_after_listing else FIRST_CHECK_WORDS
    return {
        "required": required,
        "why": why(submission),
        "offered": required or submission.authenticate_first_offered,
        "route": submission.authentication_route,
        "first_check": None
        if status is None
        else {
            "status": status,
            "message": words[status],  # type: ignore[index]
            "reference": submission.first_check_reference or None
            if status in (F.PASSED, F.FAILED)
            else None,
        },
        "can_authenticate_now": can_authenticate_now(submission),
    }


# ---------- her choice (S12) ----------


@transaction.atomic
def choose(submission: SellSubmission, *, route: str, by: User) -> SellSubmission:
    """She picks how it's authenticated. Authenticate first asks staff to send it to
    LegitApp; it can't be changed once it is with LegitApp."""
    found = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    if found.status != SubmissionStatus.ACCEPTED:
        raise NotReadyToListError()
    if found.first_check_status in (F.WITH_LEGITAPP, F.PASSED, F.FAILED):
        raise AuthenticationRouteLockedError()
    if route == R.BEFORE_SHIPPING and found.authenticate_first_required:
        raise AuthenticateFirstRequiredError()
    if route == R.FIRST and not (
        found.authenticate_first_required or found.authenticate_first_offered
    ):
        raise AuthenticateFirstUnavailableError()
    found.authentication_route = route
    found.first_check_status = F.REQUESTED if route == R.FIRST else F.NONE
    found.save(update_fields=["authentication_route", "first_check_status", "updated_at"])
    audit.record("authentication_route_chosen", found, by=by, changes={"route": route})
    return found


def check_can_list(found: SellSubmission) -> None:
    """Listing (inside its transaction): an authenticate-first bag needs LegitApp's pass."""
    first = found.authenticate_first_required or found.authentication_route == R.FIRST
    if first and found.first_check_status != F.PASSED:
        raise FirstCheckNotPassedError()


# ---------- authenticate now, once on sale (S15, build E64) ----------


def _live_listing(submission: SellSubmission) -> Listing | None:
    if submission.piece_id is None:
        return None
    return (
        Listing.objects.filter(piece_id=submission.piece_id, status=ListingStatus.LIVE)
        .order_by("-created_at")
        .first()
    )


def can_authenticate_now(submission: SellSubmission) -> bool:
    """S15's "Authenticate now": her live bag, listed to be authenticated before shipping,
    never sent to LegitApp, for a design that offers it."""
    return (
        submission.status == SubmissionStatus.LISTED
        and submission.authentication_route == R.BEFORE_SHIPPING
        and not submission.first_check_status
        and (submission.authenticate_first_offered or submission.authenticate_first_required)
        and _live_listing(submission) is not None
    )


@transaction.atomic
def authenticate_now(submission: SellSubmission, *, by: User) -> SellSubmission:
    """She asks for LegitApp while her bag is on sale; staff send it as for authenticate
    first. The listing stays on sale."""
    found = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    if not can_authenticate_now(found):
        raise AuthenticateNowUnavailableError()
    found.first_check_status = F.REQUESTED
    found.authenticated_after_listing = True
    found.save(update_fields=["first_check_status", "authenticated_after_listing", "updated_at"])
    audit.record("authenticate_now_asked", found, by=by)
    return found


def _listed_verdict(found: SellSubmission, *, passed: bool, by: User) -> list[str]:
    """A bag already on sale: a pass shows on her listing, a fail takes it off sale."""
    from apps.inventory.pieces.enums import VerificationStatus
    from apps.inventory.pieces.models import Piece
    from apps.inventory.pieces.services import set_verification
    from apps.inventory.submissions.state import SUBMISSION
    from apps.shop.listings.services import withdraw_listing

    listing = _live_listing(found)
    if passed:
        if found.piece_id is None:  # never: a listed bag has its piece
            raise FirstCheckStepError("This bag has no piece yet.")
        piece = Piece.objects.get(pk=found.piece_id)
        Piece.objects.filter(pk=piece.pk).update(
            checked_with="LegitApp", check_reference=found.first_check_reference
        )
        piece.refresh_from_db()
        set_verification(piece, to=VerificationStatus.VERIFIED, by=by)
        return []
    if listing is None:
        raise FirstCheckStepError(
            "It is no longer on sale (sold or taken down): handle it as its check before "
            "shipping, not here."
        )
    withdraw_listing(listing, by=by)  # 409 listing_held while a buyer is paying: try again
    SUBMISSION.check(found.status, SubmissionStatus.DECLINED)
    found.status = SubmissionStatus.DECLINED
    return ["status"]


# ---------- our team ----------


@transaction.atomic
def mark(submission: SellSubmission, *, required: bool, note: str, by: User) -> SellSubmission:
    """Staff: this bag must (or needn't) be authenticated first, whatever its design."""
    found = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    if found.status not in (
        SubmissionStatus.CHECKING,
        SubmissionStatus.IN_REVIEW,
        SubmissionStatus.ACCEPTED,
    ):
        raise FirstCheckStepError("Only a bag being checked or accepted, not yet listed.")
    found.authenticate_first_required = required
    found.authenticate_first_reason = (
        AuthenticateFirstReason.STAFF if required else AuthenticateFirstReason.NONE
    )
    found.authenticate_first_note = note
    if required and found.authentication_route == R.BEFORE_SHIPPING:
        found.authentication_route = R.NOT_CHOSEN
    found.save(
        update_fields=[
            "authenticate_first_required",
            "authenticate_first_reason",
            "authenticate_first_note",
            "authentication_route",
            "updated_at",
        ]
    )
    audit.record(
        "authenticate_first_marked", found, by=by, changes={"required": required, "note": note}
    )
    return found


@transaction.atomic
def sent(submission: SellSubmission, *, reference: str, by: User) -> SellSubmission:
    """Staff sent it to LegitApp (its case ID)."""
    found = _for_step(submission, (F.REQUESTED, F.WITH_LEGITAPP), reference)
    found.first_check_status = F.WITH_LEGITAPP
    found.first_check_reference = reference
    found.save(update_fields=["first_check_status", "first_check_reference", "updated_at"])
    audit.record("first_check_sent", found, by=by, changes={"reference": reference})
    return found


@transaction.atomic
def verdict(
    submission: SellSubmission, *, passed: bool, reference: str, by: User
) -> SellSubmission:
    """Staff record LegitApp's verdict. A fail declines the bag: never listed."""
    found = _for_step(submission, (F.WITH_LEGITAPP,), reference)
    found.first_check_status = F.PASSED if passed else F.FAILED
    found.first_check_reference = reference
    found.first_check_decided_at = timezone.now()
    found.first_check_decided_by = by
    fields = [
        "first_check_status",
        "first_check_reference",
        "first_check_decided_at",
        "first_check_decided_by",
        "updated_at",
    ]
    if found.status == SubmissionStatus.LISTED:
        fields += _listed_verdict(found, passed=passed, by=by)
    elif not passed:
        from apps.inventory.submissions.state import SUBMISSION

        SUBMISSION.check(found.status, SubmissionStatus.DECLINED)
        found.status = SubmissionStatus.DECLINED
        fields.append("status")
    found.save(update_fields=fields)
    audit.record(
        "first_check_decided", found, by=by, changes={"passed": passed, "reference": reference}
    )
    from apps.intelligence.ml import outcomes
    from apps.inventory.submissions import emails

    outcomes.first_check_verdict(found, authentic=passed, reference=reference)
    emails.queue(found, "first_check_passed" if passed else "first_check_failed", reference)
    return found


def _for_step(
    submission: SellSubmission, allowed: tuple[str, ...], reference: str
) -> SellSubmission:
    found = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    on_sale = found.status == SubmissionStatus.LISTED and found.authenticated_after_listing
    if (
        found.status != SubmissionStatus.ACCEPTED and not on_sale
    ) or found.first_check_status not in allowed:
        raise FirstCheckStepError(
            "Not at that step: she must choose to authenticate it first, then it is sent to "
            "LegitApp, then its verdict comes."
        )
    if not reference.strip():
        raise FirstCheckStepError("Add LegitApp’s case ID.")
    return found

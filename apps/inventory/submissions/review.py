"""The originality check and its outcome for the seller (ML handoff step 4; build E41).

1. Once she has confirmed her bag's design (or, after "more photos", asks again),
   an ``originality`` job goes to the photo service with every current photo.
2. Its result becomes the model's assessment (``ml.originality``). Outside shadow
   mode the bag then moves on its own: accepted, declined, more photos, or staff
   review. In shadow mode (at launch) it always waits for staff, and so does a
   bag whose originality run failed (such as "step not available" before the
   model exists).
3. Staff decide in the admin: accept, decline, or ask for photos of named slots.
   A staff decision is a new assessment pointing at the model's, so the model is
   graded against staff even in shadow mode.

The seller reads a short story built from reason codes, never a score or the
detail that failed.
"""

from typing import Any

from django.db import transaction

from apps.intelligence.ml import services as ml
from apps.intelligence.ml.enums import RunStatus, RunStep
from apps.intelligence.ml.models import (
    AssessmentDecision,
    DecidedBy,
    MlRun,
    OriginalityAssessment,
)
from apps.intelligence.ml.originality import record_model_assessment
from apps.inventory.catalog.enums import ConditionGrade
from apps.inventory.catalog.models import ProductModel
from apps.inventory.submissions.enums import SubmissionStatus as S
from apps.inventory.submissions.exceptions import (
    ReviewDesignNeededError,
    ReviewNotOpenError,
    ReviewSlotsError,
)
from apps.inventory.submissions.models import SellSubmission, SubmissionPhoto
from apps.inventory.submissions.selectors import slots
from apps.inventory.submissions.state import SUBMISSION
from apps.platform.audit import services as audit
from apps.users.accounts.models import User

# How fast staff answer a bag in review (ML handoff STAFF_REVIEW_SLA); the queue
# flags anything older and the seller is told this.
STAFF_REVIEW_MINUTES = 60

# Statuses staff can decide from: still being checked (the model may not have
# answered, or may never: shadow mode) or waiting in review.
DECIDABLE = (S.CHECKING, S.IN_REVIEW)

_AFTER_MODEL = {
    AssessmentDecision.ACCEPT: S.ACCEPTED,
    AssessmentDecision.DECLINE: S.DECLINED,
    AssessmentDecision.UNSURE: S.MORE_PHOTOS_NEEDED,
    AssessmentDecision.REVIEW: S.IN_REVIEW,
}

_STAFF_REASONS = {
    AssessmentDecision.ACCEPT: ["photos_complete", "matches_reference_model", "details_consistent"],
    AssessmentDecision.DECLINE: ["details_inconsistent"],
    AssessmentDecision.UNSURE: ["needs_more_evidence"],
}


def _images(submission: SellSubmission) -> list[dict[str, Any]]:
    from apps.inventory.submissions.services import _image, usable

    return [
        _image(slot.photo)
        for slot in slots(submission)
        if slot.photo is not None and usable(slot.photo)
    ]


def start_originality(submission: SellSubmission) -> MlRun:
    """Send every current photo for the originality check, against her confirmed design."""
    from apps.inventory.submissions.services import _context

    context = _context(submission)
    if submission.declared_repairs.strip():
        # Build E77: the repairs she declared, so the service can check them against the
        # photos too (the ML engineer, 27 Dec 2026). Her own words about the bag only.
        context["listing_description"] = submission.declared_repairs.strip()[:2000]
    return ml.start_run(
        submission, RunStep.ORIGINALITY, images=_images(submission), context=context
    )


def latest_assessment(submission: SellSubmission) -> OriginalityAssessment | None:
    return (
        OriginalityAssessment.objects.filter(submission=submission).order_by("-created_at").first()
    )


def latest_model_assessment(submission: SellSubmission) -> OriginalityAssessment | None:
    return (
        OriginalityAssessment.objects.filter(submission=submission, decided_by=DecidedBy.MODEL)
        .select_related("ml_run", "threshold_set")
        .order_by("-created_at")
        .first()
    )


def _move(submission: SellSubmission, target: str) -> None:
    if submission.status == target:
        return
    SUBMISSION.check(submission.status, target)
    submission.status = target
    submission.save(update_fields=["status", "updated_at"])
    if target == S.ACCEPTED:
        from apps.shop.pricing.models import RecommendationStatus
        from apps.shop.pricing.services import recommend

        # The price range (build E42). Build E53: while the price job works it out,
        # the "passed" email waits, so it can carry her range (``tell_accepted``).
        if recommend(submission).status == RecommendationStatus.PENDING:
            return
    _email(submission, target)


def tell_accepted(submission: SellSubmission) -> None:
    """Her range is settled (build E53): send the "passed our check" email, once."""
    if submission.status == S.ACCEPTED:
        _email(submission, S.ACCEPTED)


# Which email each move sends (build E45).
_EMAILS: dict[str, str] = {
    S.ACCEPTED: "accepted",
    S.MORE_PHOTOS_NEEDED: "more_photos",
    S.DECLINED: "declined",
    S.IN_REVIEW: "review_waiting",
}


def _email(submission: SellSubmission, target: str) -> None:
    kind = _EMAILS.get(target)
    if kind is None:
        return
    from apps.inventory.submissions import emails

    latest = latest_assessment(submission)
    if kind == "review_waiting":
        key = f"{latest.pk if latest else 'none'}:{submission.updated_at.isoformat()}"
    else:
        key = str(latest.pk) if latest else submission.updated_at.isoformat()
    emails.queue(submission, kind, key)


def take_originality(run: MlRun) -> None:
    """A finished originality run (inside the webhook's transaction)."""
    submission = SellSubmission.objects.select_for_update().get(pk=run.submission_id)
    newest = (
        MlRun.objects.filter(submission=submission, step=RunStep.ORIGINALITY)
        .order_by("-queued_at")
        .values_list("pk", flat=True)
        .first()
    )
    if newest != run.pk:
        return  # an older run: recorded on the run only
    if submission.status == S.IN_REVIEW and submission.typed_model_name:
        # Build E71: her typed model is with a specialist already; the reading is kept
        # for them (and for the outcome later), and the bag stays where it is.
        if run.status == RunStatus.DONE and submission.confirmed_product_model_id is None:
            record_model_assessment(run)
        return
    if submission.status != S.CHECKING:
        return  # staff decided meanwhile: recorded on the run only
    if run.status != RunStatus.DONE:
        _move(submission, S.IN_REVIEW)  # the model couldn't answer: staff decide
        return
    assessment = record_model_assessment(run)
    target = S.IN_REVIEW if assessment.is_shadow else _AFTER_MODEL[assessment.decision]  # type: ignore[index]
    _move(submission, target)


@transaction.atomic
def send_to_staff(submission: SellSubmission) -> None:
    """Build E62: a bag whose model she typed goes straight to a specialist."""
    _move(submission, S.IN_REVIEW)


def staff_decide(
    submission: SellSubmission,
    *,
    decision: str,
    by: User,
    note: str = "",
    slots_wanted: list[str] | None = None,
    grade: str = "",
    design: ProductModel | None = None,
) -> OriginalityAssessment:
    """Accept, decline, or ask for photos of named slots (``unsure``). On accept,
    staff may confirm the bag's grade, which the price range uses (build E42), and must
    choose the design when she typed a model that isn't in our list (build E62)."""
    submission = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    if submission.status not in DECIDABLE:
        raise ReviewNotOpenError()
    if decision == AssessmentDecision.ACCEPT and submission.confirmed_product_model is None:
        if design is None or not design.is_active or design.category_id != submission.category_id:
            raise ReviewDesignNeededError()
        submission.confirmed_brand = design.brand
        submission.confirmed_product_model = design
        submission.save(update_fields=["confirmed_brand", "confirmed_product_model", "updated_at"])
    wanted: list[str] = []
    if decision == AssessmentDecision.UNSURE:
        known = {slot.shot.code for slot in slots(submission)}
        wanted = [code for code in dict.fromkeys(slots_wanted or []) if code in known]
        if not wanted or len(wanted) != len(set(slots_wanted or [])):
            raise ReviewSlotsError()
    elif decision not in (AssessmentDecision.ACCEPT, AssessmentDecision.DECLINE):
        raise ValueError(f"Staff can't decide {decision!r}.")
    model = latest_model_assessment(submission)
    assessment = OriginalityAssessment.objects.create(
        submission=submission,
        decided_by=DecidedBy.STAFF,
        staff_user=by,
        overrides=model,
        staff_note=note.strip()[:2000],
        decision=decision,
        missing_slots=wanted,
        seller_reasons=_STAFF_REASONS[decision],  # type: ignore[index]
        confidence_label=(
            model.confidence_label
            if model is not None and decision == AssessmentDecision.ACCEPT
            else ""
        ),
        suggested_grade=(
            grade
            if decision == AssessmentDecision.ACCEPT and grade in ConditionGrade.values
            else (model.suggested_grade if model is not None else "")
        ),
        threshold_set=model.threshold_set if model is not None else None,
    )
    _move(submission, _AFTER_MODEL[decision])  # type: ignore[index]
    if decision in (AssessmentDecision.ACCEPT, AssessmentDecision.DECLINE):
        # Build E51: a staff decision is the truth for the originality run.
        from apps.intelligence.ml import outcomes

        outcomes.staff_decided(submission, accepted=decision == AssessmentDecision.ACCEPT)
    audit.record(
        "staff_decided",
        submission,
        by=by,
        changes={
            "decision": decision,
            "slots": wanted,
            "model_said": model.decision if model else None,
        },
    )
    return assessment


def requested_slots(submission: SellSubmission) -> tuple[list[str], OriginalityAssessment | None]:
    """The slots asked for again, while she is asked for more photos."""
    if submission.status != S.MORE_PHOTOS_NEEDED:
        return [], None
    latest = latest_assessment(submission)
    if latest is None or latest.decision != AssessmentDecision.UNSURE:
        return [], None
    return [str(code) for code in latest.missing_slots], latest


def retaken_since(photo: SubmissionPhoto | None, asked: OriginalityAssessment) -> bool:
    return photo is not None and photo.created_at > asked.created_at


# ---------- what the seller reads ----------

SENTENCES = {
    "photos_complete": "All required photos were clear",
    "matches_reference_model": "It matches our reference photos of the {model}",
    # Never "authentic": that verdict is LegitApp's or Entrupy's (the ML guide, rule 9).
    "details_consistent": "The details we check match what we expect for this model",
    "serial_format_consistent": "The date code is in the format we expect for the {model}{year}",
    "details_inconsistent": "Some details don't match what we expect from this model",
    "needs_more_evidence": "Some photos didn't show enough detail",
}


def _design_name(submission: SellSubmission) -> str:
    design = submission.confirmed_product_model or submission.claimed_product_model
    if design is None:
        return "bag"
    return f"{design.brand.name} {design.name}"


design_name = _design_name


def outcome(submission: SellSubmission) -> dict[str, Any] | None:
    """The check's result for her screen (S10), or ``None`` while it runs."""
    name = _design_name(submission)
    status = submission.status
    if status == S.IN_REVIEW:
        return {
            "decision": "in_review",
            "message": "Our team is taking a closer look. We'll tell you within "
            f"{STAFF_REVIEW_MINUTES} minutes.",
            "reasons": [],
            "confidence_label": None,
            "requested_slots": [],
            "answer_within_minutes": STAFF_REVIEW_MINUTES,
        }
    latest = latest_assessment(submission)
    if latest is None or status not in (S.ACCEPTED, S.DECLINED, S.MORE_PHOTOS_NEEDED):
        return None
    year = f" and {submission.production_year}" if submission.production_year else ""
    reasons = [
        {"code": code, "sentence": SENTENCES[code].format(model=name, year=year) + "."}
        for code in latest.seller_reasons
        if code in SENTENCES
    ]
    body: dict[str, Any] = {
        "reasons": reasons,
        "confidence_label": None,
        "requested_slots": [],
        "answer_within_minutes": None,
    }
    if status == S.ACCEPTED:
        return {
            **body,
            "decision": "accepted",
            "message": f"Your {name} passed our pre-check. A third-party authenticator "
            "confirms it when a buyer pays.",
            "confidence_label": latest.confidence_label or None,
        }
    if status == S.DECLINED and submission.first_check_status == "failed":
        # Build E55: LegitApp's verdict on a bag authenticated first, not our check's.
        return {
            **body,
            "decision": "declined",
            # Build E64: a bag sent to LegitApp while on sale was taken off sale.
            "message": f"Your {name} didn’t pass LegitApp’s authentication, so we’ve taken it "
            "off sale. If you think this is wrong, contact us."
            if submission.authenticated_after_listing
            else f"Your {name} didn’t pass LegitApp’s authentication, so we can’t list it. "
            "If you think this is wrong, contact us.",
        }
    if status == S.DECLINED:
        return {
            **body,
            "decision": "declined",
            "message": "We can't accept this bag. Some details in your photos don't match "
            "what we expect from this model. If you think this is wrong, contact us.",
        }
    wanted, _ = requested_slots(submission)
    names = {slot.shot.code: slot.shot.name for slot in slots(submission)}
    from apps.inventory.submissions.wording import name_list

    listed = name_list([names.get(code, code) for code in wanted])
    return {
        **body,
        "decision": "more_photos_needed",
        "message": "We couldn't see enough detail to finish the check. Please retake the "
        f"{listed} in daylight.",
        "requested_slots": wanted,
    }

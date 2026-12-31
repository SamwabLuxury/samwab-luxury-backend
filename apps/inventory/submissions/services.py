"""The seller's side of the sell flow, up to the check (ML handoff steps 1 and 2; build E38).

1. She starts a draft for a category: it takes the capture protocol in force
   (the design's own if she named one, else the category's), which fixes her slots.
2. She uploads one photo per slot. Each is checked and cleaned like a shop photo
   (``pieces.photos.prepare``: HEIC accepted, location data removed), refused if
   its long side is under the slot's ``min_long_edge``, saved, and sent to the
   photo service for its quality check.
3. The service's answer marks each photo ``ok`` or ``retake`` with a reason.
   Django adds one check of its own: the same photo already used (same file, or a
   look-alike within 6 bits of its ``phash``) by her elsewhere or by another seller.
4. When every required slot is ``ok`` she asks for the check: the submission
   moves to ``checking`` and the service is asked to identify the bag. The
   originality check (and its outcomes) comes with build E41.
"""

import math
from typing import Any

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone

from apps.intelligence.ml import client as ml_client
from apps.intelligence.ml import services as ml
from apps.intelligence.ml.enums import RunStatus, RunStep
from apps.intelligence.ml.models import MlRun
from apps.inventory.catalog import ml_slugs
from apps.inventory.catalog.models import Brand, CaptureShot, Category, ProductModel
from apps.inventory.catalog.selectors import active_protocol_for
from apps.inventory.pieces.photos import PreparedPhoto
from apps.inventory.submissions import review
from apps.inventory.submissions.enums import (
    OPEN_FOR_PHOTOS,
    QualityReason,
    QualityStatus,
    SubmissionStatus,
)
from apps.inventory.submissions.exceptions import (
    CategoryNotOfferedError,
    DesignNotInCategoryError,
    EmailNotVerifiedError,
    LivePhotosNeededError,
    PhotosStillCheckingError,
    PhotoTooSmallError,
    RequiredShotsMissingError,
    SubmissionLockedError,
    UnknownSlotError,
)
from apps.inventory.submissions.models import SellSubmission, SubmissionPhoto
from apps.inventory.submissions.selectors import slot_for, slots
from apps.inventory.submissions.state import SUBMISSION
from apps.inventory.submissions.wording import missing_photos, more_detail, name_list, photo_fix
from apps.platform.audit import services as audit
from apps.platform.core.ids import new_uuid
from apps.users.accounts.models import User
from apps.users.accounts.selectors import has_verified_email
from apps.users.legal.enums import ConsentKind
from apps.users.legal.selectors import active_consents

# Two photos whose perceptual hashes differ in this many bits or fewer are the same
# picture (the ML contract, Part A5).
LOOK_ALIKE_BITS = 6
DETAIL_FIELDS = (
    "claimed_brand",
    "claimed_product_model",
    "size_label",
    "colour",
    "material",
    "production_year",
    "serial_code",
    "serial_not_found",
    "declared_condition",
    "declared_repairs",
    "completeness",
)


# ---------- the draft ----------


def _check_design(
    category: Category, brand: Brand | None, design: ProductModel | None
) -> Brand | None:
    """A named design must be in the category (and by the house, if she named one)."""
    if design is None:
        return brand
    if design.category_id != category.pk or (brand is not None and design.brand_id != brand.pk):
        raise DesignNotInCategoryError()
    return brand or design.brand


@transaction.atomic
def start_submission(
    seller: User,
    *,
    category: Category,
    claimed_brand: Brand | None = None,
    claimed_product_model: ProductModel | None = None,
) -> SellSubmission:
    if not has_verified_email(seller):
        raise EmailNotVerifiedError()
    brand = _check_design(category, claimed_brand, claimed_product_model)
    protocol = (
        active_protocol_for(category=category, product_model=claimed_product_model)
        if category.is_active
        else None
    )
    if protocol is None or not any(shot.kind == "photo" for shot in protocol.shots.all()):
        raise CategoryNotOfferedError()
    submission = SellSubmission.objects.create(
        seller=seller,
        category=category,
        capture_protocol=protocol,
        claimed_brand=brand,
        claimed_product_model=claimed_product_model,
        training_consent=_training_consent(seller),
    )
    audit.record_saved(submission, before=None, by=seller, exclude=("serial_code",))
    # Build E51: the photo service sleeps when idle; wake it so it's up by her first photo.
    transaction.on_commit(ml_client.wake)
    return submission


def _training_consent(seller: User) -> bool:
    return active_consents(seller).get(ConsentKind.TRAINING_IMAGES) is not None


def _require_open(submission: SellSubmission) -> None:
    if submission.status not in OPEN_FOR_PHOTOS:
        raise SubmissionLockedError()


@transaction.atomic
def update_details(submission: SellSubmission, *, by: User, **changes: Any) -> SellSubmission:
    """Change her details (S7) while she can still change photos."""
    submission = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    _require_open(submission)
    before = audit.snapshot(submission, exclude=("serial_code",))
    for field, value in changes.items():
        if field not in DETAIL_FIELDS:
            raise ValueError(f"{field} can't be changed here.")
        setattr(submission, field, value)
    submission.claimed_brand = _check_design(
        submission.category, submission.claimed_brand, submission.claimed_product_model
    )
    if submission.serial_code:
        submission.serial_not_found = False
    submission.save()
    audit.record_saved(submission, before=before, by=by, exclude=("serial_code",))
    return submission


# ---------- photos ----------


def add_photo(
    submission: SellSubmission,
    *,
    slot: str,
    photo: PreparedPhoto,
    by: User,
    live: dict[str, Any] | None = None,
) -> SubmissionPhoto:
    """Keep a checked photo (from ``photos.prepare``) for one slot and send it for its
    quality check. An earlier photo in the slot stays, marked not current.

    ``live``: from the live camera (build E54): ``capture_session``, ``taken_at`` and
    ``stamp`` for the photo row."""
    shot = slot_for(submission, slot)
    if shot is None:
        raise UnknownSlotError()
    long_edge = max(photo.width, photo.height)
    if long_edge < shot.min_long_edge:
        raise PhotoTooSmallError(
            f"This photo is too small: its long side is {long_edge:,} pixels and this shot "
            f"needs at least {shot.min_long_edge:,}. Use your phone's full camera, not a "
            "screenshot or a cropped photo."
        )
    name = default_storage.save(
        f"submissions/{submission.pk}/{new_uuid()}.{photo.extension}", ContentFile(photo.content)
    )
    try:
        with transaction.atomic():
            locked = SellSubmission.objects.select_for_update().get(pk=submission.pk)
            _require_open(locked)
            SubmissionPhoto.objects.filter(
                submission=locked, capture_shot=shot, is_current=True
            ).update(is_current=False, updated_at=timezone.now())
            row = SubmissionPhoto.objects.create(
                submission=locked,
                capture_shot=shot,
                file=name,
                sha256=photo.sha256,
                width=photo.width,
                height=photo.height,
                original_format=(photo.source_format or photo.extension).upper()[:10],
                **(live or {}),
            )
            locked.training_consent = _training_consent(locked.seller)
            locked.save(update_fields=["training_consent", "updated_at"])
            _refresh_status(locked)
            audit.record("photo_added", locked, by=by, changes={"slot": slot})
            _send_for_quality(locked, [row])
    except BaseException:
        default_storage.delete(name)
        raise
    return row


def _image(photo: SubmissionPhoto) -> dict[str, Any]:
    return {
        "photo_id": str(photo.pk),
        "slot": photo.capture_shot.code,
        "url": default_storage.url(photo.stored_name),
        "min_long_edge": photo.capture_shot.min_long_edge,
    }


def usable(photo: SubmissionPhoto | None) -> bool:
    """A photo the check may use: never one that failed its quality check (build E54c: an
    optional photo she left as a retake goes nowhere, neither to the service nor to staff)."""
    return photo is not None and photo.quality_status != QualityStatus.RETAKE


def _is_code_photo(photo: SubmissionPhoto) -> bool:
    """The first photo of its camera session: the one with the code on paper (build E54c).

    Asked when the quality job is sent, which is before the session records its code photo.
    """
    session = photo.capture_session
    if session is None:
        return False
    if session.code_photo_id is not None:
        return session.code_photo_id == photo.pk
    return not (
        SubmissionPhoto.objects.filter(capture_session=session, created_at__lt=photo.created_at)
        .exclude(pk=photo.pk)
        .exists()
    )


def _context(submission: SellSubmission) -> dict[str, Any]:
    """What a job knows about the bag and the seller (the ML team's guide, section 4).

    ``training_consent`` is true on every job (the lead, 14 Dec 2026: the terms of use
    cover it). Nothing that identifies her: no name, email or address.
    """
    brand = submission.confirmed_brand or submission.claimed_brand
    design = submission.confirmed_product_model or submission.claimed_product_model
    if submission.typed_model_name and submission.confirmed_product_model is None:
        # E71: she said her model isn't in our list, so the brand alone is sent.
        design = None
    seller = submission.seller
    return {
        "category": submission.category.slug,
        "claimed_brand": ml_slugs.theirs(brand),  # E71: the service's slug (dior)
        "claimed_model": design.slug if design else None,
        "department": design.department if design and design.department else None,
        "production_year": submission.production_year,
        "condition_grade": submission.declared_condition or None,
        "size_label": submission.size_label or None,
        "material": submission.material or None,
        "accessories": list(submission.completeness or []),
        "serial_code": submission.serial_code or None,
        "seller_account_age_days": (timezone.now() - seller.created_at).days,
        "seller_past_rejections": SellSubmission.objects.filter(
            seller=seller, status=SubmissionStatus.DECLINED
        )
        .exclude(pk=submission.pk)
        .count(),
        "training_consent": True,
    }


def _send_for_quality(submission: SellSubmission, photos: list[SubmissionPhoto]) -> MlRun:
    context = _context(submission)
    session = photos[0].capture_session if photos else None
    if session is not None:
        # Build E54: the code she wrote on paper for her first live photo, so the service
        # can check it is there (its retake reason: the code can't be read).
        context["session_code"] = session.code
        context["live_capture"] = True
    images = []
    for photo in photos:
        image = _image(photo)
        if _is_code_photo(photo):
            # The ML team checks the code is readable on this photo only (our request, 18 Dec).
            image["is_code_photo"] = True
        images.append(image)
    return ml.start_run(submission, RunStep.QUALITY, images=images, context=context)


def _refresh_status(submission: SellSubmission) -> None:
    """Draft or "retake needed", from her current photos. Later states are left alone."""
    if submission.status not in (SubmissionStatus.DRAFT, SubmissionStatus.RETAKE_NEEDED):
        return
    # Only a needed photo makes it "retake needed" (build E54c: not an optional one).
    retake = any(
        needs_photo(submission, photo.capture_shot)
        for photo in SubmissionPhoto.objects.select_related("capture_shot").filter(
            submission=submission, is_current=True, quality_status=QualityStatus.RETAKE
        )
    )
    target = SubmissionStatus.RETAKE_NEEDED if retake else SubmissionStatus.DRAFT
    if target != submission.status:
        SUBMISSION.check(submission.status, target)
        submission.status = target
        submission.save(update_fields=["status", "updated_at"])


# ---------- which photos are needed ----------

# The slot of the bag's date code (catalog.0008). Not every bag has one: the Figma's photo guide
# says "or tell us there isn't one" (S3), so once she says so, this photo is no longer needed.
SERIAL_SLOT = "date_code"


def needs_photo(submission: SellSubmission, shot: CaptureShot) -> bool:
    """Whether this slot must have a photo before the check (build E50)."""
    if shot.code == SERIAL_SLOT and submission.serial_not_found:
        return False
    return shot.is_required


# ---------- asking for the check ----------


@transaction.atomic
def ask_for_check(submission: SellSubmission, *, by: User) -> SellSubmission:
    """Start the check once every required slot has a photo that passed.

    Refused (422 ``required_shots_missing``) naming the slots still missing or to
    retake, or (409 ``photos_still_checking``) while a photo is being checked.
    Asking again while it is being checked changes nothing.
    """
    submission = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    if submission.status == SubmissionStatus.CHECKING:
        return submission
    _require_open(submission)
    found = slots(submission)
    missing = [s.shot for s in found if needs_photo(submission, s.shot) and s.photo is None]
    # Build E41: photos staff asked for again must be new since they asked.
    wanted, asked = review.requested_slots(submission)
    retake = [
        s.shot
        for s in found
        if (
            s.photo is not None
            and s.photo.quality_status == QualityStatus.RETAKE
            and needs_photo(submission, s.shot)  # build E54c: optional ones are left out
        )
        or (
            asked is not None
            and s.shot.code in wanted
            and s.photo is not None
            and not review.retaken_since(s.photo, asked)
        )
    ]
    if missing or retake:
        errors = [
            {
                "field": shot.code,
                "code": "missing",
                "message": f"Add your {shot.name.lower()} photo.",
            }
            for shot in missing
        ] + [
            {
                "field": s.shot.code,
                "code": s.photo.quality_reason,
                "message": photo_fix(s.photo.quality_reason, s.shot.name),
            }
            for s in found
            if s.shot in retake and s.photo is not None
        ]
        for error in errors:
            if error["code"] == "":  # asked again by staff, not a photo-quality retake
                error["code"] = "needs_more_evidence"
                error["message"] = more_detail(_slot_name(found, error["field"]))
        message = (
            missing_photos([shot.name for shot in missing])
            if missing
            else f"Retake your {name_list([shot.name for shot in retake])} "
            f"{'photo' if len(retake) == 1 else 'photos'} before we can check your bag."
        )
        raise RequiredShotsMissingError(message, errors=errors)
    if any(s.photo is not None and s.photo.quality_status == QualityStatus.PENDING for s in found):
        raise PhotosStillCheckingError()
    if settings.SELL_LIVE_CAMERA_ONLY:
        from apps.inventory.submissions.camera import live_gaps

        gaps = live_gaps(submission)  # build E54
        if gaps:
            raise LivePhotosNeededError(
                "Finish your photos with the Samwab camera before we check your bag.",
                errors=gaps,
            )

    SUBMISSION.check(submission.status, SubmissionStatus.CHECKING)
    submission.status = SubmissionStatus.CHECKING
    submission.submitted_at = timezone.now()
    submission.save(update_fields=["status", "submitted_at", "updated_at"])
    audit.record("check_asked", submission, by=by)
    if submission.confirmed_product_model_id is not None:
        # Asked again after more photos: the design is settled, so straight to originality.
        review.start_originality(submission)
    else:
        ml.start_run(
            submission,
            RunStep.IDENTIFY,
            images=[_image(s.photo) for s in found if s.photo is not None and usable(s.photo)],
            context=_context(submission),
        )
    return submission


def _slot_name(found: list[Any], code: str) -> str:
    return next((s.shot.name for s in found if s.shot.code == code), code)


# ---------- results from the photo service ----------


def on_run_finished(run: MlRun) -> None:
    """Called by the ML app inside its transaction, once per finished run."""
    if run.step == RunStep.QUALITY:
        _take_quality(run)
    elif run.step == RunStep.IDENTIFY and run.status == RunStatus.DONE:
        _keep_embeddings(run)
    elif run.step == RunStep.ORIGINALITY:
        review.take_originality(run)
    elif run.step == RunStep.PRICE:
        from apps.shop.pricing import price_job

        price_job.take(run)  # build E53
    # The suggested designs stay on the run; the status answer reads the latest one.


def _keep_embeddings(run: MlRun) -> int:
    """Store the fingerprints of her photos that came back (ML contract Part A6).

    Only vectors of the real embedder's length are kept, with the model that made
    them; fake mode's short vectors and anything malformed are skipped.
    """
    from apps.intelligence.ml.models import ImageEmbedding

    expected = settings.ML_EMBEDDING_DIMENSIONS
    photos = set(_run_photo_ids(run))
    kept = 0
    for row in (run.response or {}).get("embeddings", []):
        if not isinstance(row, dict) or str(row.get("photo_id")) not in photos:
            continue
        vector, model = row.get("vector"), str(row.get("model") or "")[:80]
        if not model or not _is_vector(vector, expected):
            continue
        ImageEmbedding.objects.update_or_create(
            submission_photo_id=row["photo_id"],
            model=model,
            region=str(row.get("region") or "whole")[:20],
            defaults={"vector": vector, "dimensions": expected, "ml_run": run},
        )
        kept += 1
    return kept


def _is_vector(value: Any, length: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == length
        and all(
            isinstance(number, int | float)
            and not isinstance(number, bool)
            and math.isfinite(number)
            for number in value
        )
    )


# ---------- confirming the design (S8) ----------


@transaction.atomic
def confirm_design(submission: SellSubmission, *, design: ProductModel, by: User) -> SellSubmission:
    """She confirms the suggested design, or picks the right one herself.

    Only while her bag is being checked (409 ``submission_locked`` otherwise). The
    originality check (build E41) compares her photos with the design she confirms.
    """
    submission = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    if submission.status != SubmissionStatus.CHECKING:
        raise SubmissionLockedError(
            "You can confirm your bag's design once its check has started, and before it's decided."
        )
    if design.category_id != submission.category_id or not design.is_active:
        raise DesignNotInCategoryError()
    before = audit.snapshot(submission, exclude=("serial_code",))
    submission.confirmed_brand = design.brand
    submission.confirmed_product_model = design
    submission.save(update_fields=["confirmed_brand", "confirmed_product_model", "updated_at"])
    audit.record_saved(submission, before=before, by=by, exclude=("serial_code",))
    # Build E55: the design's authenticate-first rule as it stands now.
    from apps.inventory.submissions import authenticate_first

    authenticate_first.copy_rule(submission)
    # Build E41: the originality check runs against the design she confirmed. A
    # second confirmation sends a new run; only the newest run's answer counts.
    review.start_originality(submission)
    # Build E51: her confirmation is the truth for the identify run.
    from apps.intelligence.ml import outcomes

    outcomes.seller_confirmed(submission, design)
    return submission


@transaction.atomic
def name_design(
    submission: SellSubmission, *, brand: Brand, typed: str, by: User
) -> SellSubmission:
    """Build E62 (S8): her model isn't in our list, so she types its name. A specialist
    reviews the bag and chooses the design (the review page asks for it before accepting).
    Only while her bag is being checked (409 ``submission_locked`` otherwise).

    Build E71 (the ML team): the originality check still runs, against her brand alone,
    so the specialist sees its reading too; and her brand is the identify run's truth."""
    submission = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    if submission.status != SubmissionStatus.CHECKING:
        raise SubmissionLockedError(
            "You can name your bag's model once its check has started, and before it's decided."
        )
    before = audit.snapshot(submission, exclude=("serial_code",))
    submission.confirmed_brand = brand
    submission.confirmed_product_model = None
    submission.typed_model_name = " ".join(typed.split())[:120]
    submission.save(
        update_fields=[
            "confirmed_brand",
            "confirmed_product_model",
            "typed_model_name",
            "updated_at",
        ]
    )
    audit.record_saved(submission, before=before, by=by, exclude=("serial_code",))
    review.send_to_staff(submission)
    review.start_originality(submission)
    from apps.intelligence.ml import outcomes

    outcomes.seller_named(submission)
    return submission


def _run_photo_ids(run: MlRun) -> list[str]:
    return [str(image.get("photo_id")) for image in (run.request or {}).get("images", [])]


def _take_quality(run: MlRun) -> None:
    submission = SellSubmission.objects.select_for_update().get(pk=run.submission_id)
    photos = {
        str(photo.pk): photo
        for photo in SubmissionPhoto.objects.select_related("capture_shot").filter(
            pk__in=_run_photo_ids(run)
        )
    }
    answered: dict[str, dict[str, Any]] = {}
    if run.status == RunStatus.DONE:
        for row in (run.response or {}).get("photos", []):
            if isinstance(row, dict) and str(row.get("photo_id")) in photos:
                answered[str(row["photo_id"])] = row

    for photo_id, photo in photos.items():
        if photo.quality_status != QualityStatus.PENDING:
            continue
        row = answered.get(photo_id)
        if row is None:
            # The service failed, or left this photo out: ask for it again.
            _mark(photo, QualityStatus.RETAKE, QualityReason.CHECK_FAILED, {})
            continue
        found = row.get("metrics")
        metrics: dict[str, Any] = found if isinstance(found, dict) else {}
        photo.warehouse_uri = str(row.get("warehouse_uri") or "")[:500]
        photo.phash = str(metrics.get("phash") or "")[:16].lower()
        status = row.get("quality_status")
        reason = str(row.get("quality_reason") or "")
        if status == QualityStatus.OK:
            if _used_before(photo):
                _mark(photo, QualityStatus.RETAKE, QualityReason.REUSED_PHOTO, metrics)
            else:
                _mark(photo, QualityStatus.OK, "", metrics)
        else:
            known = reason if reason in QualityReason.values else QualityReason.CHECK_FAILED
            _mark(photo, QualityStatus.RETAKE, known, metrics)
    _refresh_status(submission)


def _mark(photo: SubmissionPhoto, status: str, reason: str, metrics: dict[str, Any]) -> None:
    photo.quality_status = status
    photo.quality_reason = reason
    photo.quality_metrics = metrics
    photo.save(
        update_fields=[
            "quality_status",
            "quality_reason",
            "quality_metrics",
            "warehouse_uri",
            "phash",
            "updated_at",
        ]
    )


def _bits_apart(first: str, second: str) -> int | None:
    try:
        return (int(first, 16) ^ int(second, 16)).bit_count()
    except ValueError:
        return None


def _used_before(photo: SubmissionPhoto) -> bool:
    """The same picture in another slot of hers, or in anyone else's submission.

    Her own earlier photos in the same slot don't count: re-uploading a photo
    after a retake request is not reuse.
    """
    others = SubmissionPhoto.objects.exclude(pk=photo.pk).exclude(
        submission_id=photo.submission_id, capture_shot_id=photo.capture_shot_id
    )
    if others.filter(sha256=photo.sha256).exists():
        return True
    if not photo.phash:
        return False
    for phash in others.exclude(phash="").values_list("phash", flat=True).iterator():
        apart = _bits_apart(photo.phash, phash)
        if apart is not None and apart <= LOOK_ALIKE_BITS:
            return True
    return False

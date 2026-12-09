from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ValidationError
from django.db.models import QuerySet

from apps.inventory.catalog.enums import ShotKind
from apps.inventory.catalog.models import CaptureShot
from apps.inventory.submissions.models import SellSubmission, SubmissionPhoto
from apps.users.accounts.models import User


def submissions_of(seller: User) -> QuerySet[SellSubmission]:
    """Her own submissions, newest first (S19 "My items")."""
    return SellSubmission.objects.filter(seller=seller).select_related(
        "category",
        "claimed_brand",
        "claimed_product_model",
        "confirmed_brand",
        "confirmed_product_model__brand",
    )


def submission_for(seller: User, submission_id: Any) -> SellSubmission | None:
    """Hers, or ``None``: another seller's draft does not exist for her."""
    try:
        return submissions_of(seller).get(pk=submission_id)
    except (SellSubmission.DoesNotExist, ValueError, ValidationError):
        return None


@dataclass(frozen=True)
class Slot:
    shot: CaptureShot
    photo: SubmissionPhoto | None  # the current one, if any


def slots(submission: SellSubmission) -> list[Slot]:
    """The photo slots of her capture protocol, in order, each with its current photo.

    Readings (scales, metal testers) are staff work at the vault, not seller slots.
    """
    shots = CaptureShot.objects.filter(
        protocol_id=submission.capture_protocol_id, kind=ShotKind.PHOTO
    ).order_by("sort_order", "code")
    current = {
        photo.capture_shot_id: photo
        for photo in SubmissionPhoto.objects.filter(submission=submission, is_current=True)
    }
    return [Slot(shot, current.get(shot.pk)) for shot in shots]


def slot_for(submission: SellSubmission, code: str) -> CaptureShot | None:
    return CaptureShot.objects.filter(
        protocol_id=submission.capture_protocol_id, kind=ShotKind.PHOTO, code=code
    ).first()

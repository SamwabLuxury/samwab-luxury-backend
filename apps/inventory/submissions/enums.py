from django.db import models


class SubmissionStatus(models.TextChoices):
    """Where a bag a seller wants to sell stands, from her draft to the listing (ML handoff)."""

    DRAFT = "draft", "Draft"
    CHECKING = "checking", "Checking"
    RETAKE_NEEDED = "retake_needed", "Retake needed"
    MORE_PHOTOS_NEEDED = "more_photos_needed", "More photos needed"
    IN_REVIEW = "in_review", "In review"
    ACCEPTED = "accepted", "Accepted"
    DECLINED = "declined", "Declined"
    LISTED = "listed", "Listed"
    WITHDRAWN = "withdrawn", "Withdrawn"


# The seller can still add photos and change her details in these.
OPEN_FOR_PHOTOS = (
    SubmissionStatus.DRAFT,
    SubmissionStatus.RETAKE_NEEDED,
    SubmissionStatus.MORE_PHOTOS_NEEDED,
)


class QualityStatus(models.TextChoices):
    PENDING = "pending", "Checking"
    OK = "ok", "Looks good"
    RETAKE = "retake", "Retake"


class QualityReason(models.TextChoices):
    """Why a photo needs another try. The photo service's codes, in its order of checks,
    plus ``check_failed`` (the service could not finish) from Django."""

    UNREADABLE = "unreadable", "Couldn't open it"
    TOO_SMALL = "too_small", "Too small"
    TOO_DARK = "too_dark", "Too dark"
    TOO_BRIGHT = "too_bright", "Too bright"
    TOO_BLURRY = "too_blurry", "Too blurry"
    GLARE = "glare", "Glare"
    REUSED_PHOTO = "reused_photo", "Used before"
    NOT_A_BAG = "not_a_bag", "Not a bag"
    WRONG_ANGLE = "wrong_angle", "Wrong angle"
    CHECK_FAILED = "check_failed", "Couldn't be checked"


class Completeness(models.TextChoices):
    """What comes with the bag."""

    DUST_BAG = "dust_bag", "Dust bag"
    BOX = "box", "Box"
    RECEIPT = "receipt", "Receipt"
    AUTHENTICITY_CARD = "authenticity_card", "Authenticity card"
    PADLOCK_KEYS = "padlock_keys", "Padlock and keys"


class PoseCheckStatus(models.TextChoices):
    """A random check in a live camera session (build E54; the Figma's S4.3)."""

    WAITING = "waiting", "Not asked yet"
    ASKED = "asked", "Asked on her phone"
    DONE = "done", "Taken in time"
    MISSED = "missed", "Missed (asked again)"

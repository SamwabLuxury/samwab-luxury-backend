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
    # Build E54c: the session code on paper in her first live photo (the ML team's check).
    CODE_NOT_VISIBLE = "code_not_visible", "Session code not visible"
    CODE_WRONG = "code_wrong", "Another session's code"
    CHECK_FAILED = "check_failed", "Couldn't be checked"


class Completeness(models.TextChoices):
    """What comes with the bag."""

    DUST_BAG = "dust_bag", "Dust bag"
    BOX = "box", "Box"
    RECEIPT = "receipt", "Receipt"
    AUTHENTICITY_CARD = "authenticity_card", "Authenticity card"
    PADLOCK_KEYS = "padlock_keys", "Padlock and keys"
    EXTRA_STRAP = "extra_strap", "Extra strap"  # build E62 (the Figma's S7)


class PoseCheckStatus(models.TextChoices):
    """A random check in a live camera session (build E54; the Figma's S4.3)."""

    WAITING = "waiting", "Not asked yet"
    ASKED = "asked", "Asked on her phone"
    DONE = "done", "Taken in time"
    MISSED = "missed", "Missed (asked again)"


# ---------- authenticate first (build E55; the Figma's S10.5, S12, S15) ----------


class AuthenticateFirstMode(models.TextChoices):
    """A design's rule: always authenticated before listing, or the seller may choose to."""

    REQUIRED = "required", "Always authenticated first"
    OFFERED = "offered", "Seller may choose it"


class AuthenticationRoute(models.TextChoices):
    """How her bag is authenticated (S12)."""

    NOT_CHOSEN = "", "Not chosen yet"
    FIRST = "authenticate_first", "Authenticate first (before it goes live)"
    BEFORE_SHIPPING = "before_shipping", "Authenticated before it ships"


class AuthenticateFirstReason(models.TextChoices):
    NONE = "", "Not required"
    MODEL_LIST = "model_list", "Its design is on the authenticate-first list"
    STAFF = "staff", "Marked by our team"


class FirstCheckStatus(models.TextChoices):
    """LegitApp's check of a bag authenticated first. Staff send it and record the verdict."""

    NONE = "", "Not asked"
    REQUESTED = "requested", "Asked for: staff to send to LegitApp"
    WITH_LEGITAPP = "with_legitapp", "With LegitApp"
    PASSED = "passed", "Passed"
    FAILED = "failed", "Didn't pass"

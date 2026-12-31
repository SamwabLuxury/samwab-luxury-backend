"""A bag a seller wants to sell, and its photos (ML handoff: ``sell_submissions``,
``submission_photos``; build E38).

The seller photographs her bag slot by slot. A slot is a shot of the capture
protocol in force when her draft began (``capture_shots``), so the slot list
never changes under her. A retake adds a new photo row and marks the old one
``is_current = False``: every photo is kept, because retakes teach the photo
check too.
"""

from django.db import models
from django.db.models.functions import Length

from apps.inventory.catalog.enums import ConditionGrade
from apps.inventory.catalog.models import (
    Brand,
    CaptureProtocol,
    CaptureShot,
    Category,
    ProductModel,
)
from apps.inventory.submissions.enums import (
    AuthenticateFirstMode,
    AuthenticateFirstReason,
    AuthenticationRoute,
    FirstCheckStatus,
    PoseCheckStatus,
    QualityReason,
    QualityStatus,
    SubmissionStatus,
)
from apps.platform.core.fields import EncryptedTextField
from apps.platform.core.models import BaseModel
from apps.users.accounts.models import User


class SellSubmission(BaseModel):
    seller = models.ForeignKey(User, on_delete=models.PROTECT, related_name="sell_submissions")
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="+")
    capture_protocol = models.ForeignKey(
        CaptureProtocol,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The slot list in force when the draft began.",
    )
    status = models.CharField(
        max_length=20, choices=SubmissionStatus.choices, default=SubmissionStatus.DRAFT
    )
    # What the seller typed or picked, then what she confirmed (after the suggestion, E40).
    claimed_brand = models.ForeignKey(
        Brand, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    claimed_product_model = models.ForeignKey(
        ProductModel, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    confirmed_brand = models.ForeignKey(
        Brand, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    confirmed_product_model = models.ForeignKey(
        ProductModel, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    typed_model_name = models.CharField(
        max_length=120,
        blank=True,
        help_text="Build E62 (S8): the model she typed when it isn't in our list. Staff "
        "choose the design when they review the bag.",
    )
    # Her details (S7).
    size_label = models.CharField(max_length=40, blank=True)
    colour = models.CharField(max_length=60, blank=True)
    material = models.CharField(max_length=80, blank=True)
    production_year = models.PositiveSmallIntegerField(null=True, blank=True)
    serial_code = EncryptedTextField(
        db_column="serial_code_enc",
        max_length=60,
        null=True,
        blank=True,
        help_text="The date code or serial. Staff only; never shown publicly.",
    )
    serial_not_found = models.BooleanField(default=False)
    declared_condition = models.CharField(max_length=20, choices=ConditionGrade.choices, blank=True)
    declared_repairs = models.TextField(blank=True)
    completeness = models.JSONField(default=list, blank=True, help_text="What comes with it.")
    training_consent = models.BooleanField(
        default=False,
        help_text="Her consent to photos training our model, copied at each upload.",
    )
    # Made when she lists (E43).
    piece = models.ForeignKey(
        "pieces.Piece", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    listing = models.ForeignKey(
        "listings.Listing", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    listed_at = models.DateTimeField(null=True, blank=True)

    # ---------- authenticate first (build E55) ----------
    authenticate_first_required = models.BooleanField(
        default=False,
        help_text="It must pass LegitApp before it is listed. Copied from its design's rule "
        "when she confirms the design (later rule changes don't touch it), or set by staff.",
    )
    authenticate_first_reason = models.CharField(
        max_length=12, choices=AuthenticateFirstReason.choices, default="", blank=True
    )
    authenticate_first_offered = models.BooleanField(
        default=False, help_text="She may choose authenticate-first (S12): its design has a rule."
    )
    authenticate_first_note = models.TextField(
        blank=True, help_text="Staff only: why our team marked it."
    )
    authentication_route = models.CharField(
        max_length=20, choices=AuthenticationRoute.choices, default="", blank=True
    )
    first_check_status = models.CharField(
        max_length=14, choices=FirstCheckStatus.choices, default="", blank=True
    )
    first_check_reference = models.CharField(
        max_length=80, blank=True, help_text="LegitApp's case ID."
    )
    first_check_decided_at = models.DateTimeField(null=True, blank=True)
    first_check_decided_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    authenticated_after_listing = models.BooleanField(
        default=False,
        help_text="Build E64: she asked for LegitApp with “Authenticate now” while it was on sale.",
    )

    # ---------- a very low price waits for staff (build E77) ----------
    price_held_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Her price was under 60% of the low end of our range, so the listing "
        "waits for staff before buyers see it.",
    )
    price_hold_low_minor = models.PositiveBigIntegerField(
        null=True, blank=True, help_text="The low end of the range when it was held, in cents."
    )
    price_released_at = models.DateTimeField(null=True, blank=True)
    price_released_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    class Meta:
        db_table = "sell_submissions"
        ordering = ("-created_at",)
        verbose_name = "sell submission"
        permissions = (("review_sellsubmission", "Can decide on bags sellers send (E41)"),)
        constraints = (
            models.CheckConstraint(
                condition=models.Q(status__in=SubmissionStatus.values),
                name="sell_submissions_status_known",
            ),
            models.CheckConstraint(
                condition=models.Q(production_year__isnull=True)
                | models.Q(production_year__gte=1837, production_year__lte=2100),
                name="sell_submissions_year_plausible",
            ),
        )
        indexes = (
            models.Index(fields=("seller", "-created_at"), name="sell_submissions_seller_idx"),
            models.Index(fields=("status", "created_at"), name="sell_submissions_status_idx"),
        )

    def __str__(self) -> str:
        what = self.confirmed_product_model or self.claimed_product_model or self.category
        return f"{what} from {self.seller}"


class SubmissionPhoto(BaseModel):
    submission = models.ForeignKey(SellSubmission, on_delete=models.CASCADE, related_name="photos")
    capture_shot = models.ForeignKey(CaptureShot, on_delete=models.PROTECT, related_name="+")
    # As Media: the file's name in the storage (Cloudinary on the live site).
    file = models.FileField(db_column="storage_key", max_length=500)
    warehouse_uri = models.CharField(
        max_length=500, blank=True, help_text="Where the photo service copied the original."
    )
    sha256 = models.CharField(max_length=64)
    phash = models.CharField(
        max_length=16, blank=True, help_text="The photo service's look-alike fingerprint."
    )
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    original_format = models.CharField(max_length=10, help_text="Such as HEIF or JPEG.")
    quality_status = models.CharField(
        max_length=10, choices=QualityStatus.choices, default=QualityStatus.PENDING
    )
    quality_reason = models.CharField(max_length=20, choices=QualityReason.choices, blank=True)
    quality_metrics = models.JSONField(default=dict, blank=True)
    is_current = models.BooleanField(default=True)
    # ---------- live camera (build E54) ----------
    capture_session = models.ForeignKey(
        "CaptureSession",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="photos",
        help_text="The live camera session it was taken in; empty for an uploaded photo.",
    )
    taken_at = models.DateTimeField(
        null=True, blank=True, help_text="When our server received it from the live camera."
    )
    stamp = models.CharField(
        max_length=60,
        blank=True,
        help_text='Shown on the photo, such as "7K4Q · 12 DEC 14:07 · SAMWAB CAMERA".',
    )

    class Meta:
        db_table = "submission_photos"
        ordering = ("created_at",)
        verbose_name = "submission photo"
        constraints = (
            models.UniqueConstraint(
                fields=("submission", "capture_shot"),
                condition=models.Q(is_current=True),
                name="submission_photos_one_current_per_slot",
            ),
            models.CheckConstraint(
                condition=models.lookups.Exact(Length("sha256"), 64),
                name="submission_photos_sha256_is_64",
            ),
            models.CheckConstraint(
                condition=models.Q(quality_status__in=QualityStatus.values),
                name="submission_photos_quality_known",
            ),
            models.CheckConstraint(
                condition=models.Q(quality_status=QualityStatus.RETAKE)
                | models.Q(quality_reason=""),
                name="submission_photos_reason_only_for_retake",
            ),
        )
        indexes = (
            models.Index(fields=("sha256",), name="submission_photos_sha256_idx"),
            models.Index(fields=("phash",), name="submission_photos_phash_idx"),
        )

    @property
    def stored_name(self) -> str:
        return self.file.name or ""

    def __str__(self) -> str:
        return f"{self.capture_shot.code} for {self.submission_id}"


class BagToReview(SellSubmission):
    """The staff review queue (build E41): submissions being checked or in review."""

    class Meta:
        proxy = True
        verbose_name = "bag to review"
        verbose_name_plural = "review queue"


class SellEmailKind(models.TextChoices):
    ACCEPTED = "accepted", "Bag accepted"
    MORE_PHOTOS = "more_photos", "More photos needed"
    DECLINED = "declined", "Bag declined"
    PRICE_READY = "price_ready", "Specialist price ready"
    LISTED = "listed", "Bag is live"
    REVIEW_WAITING = "review_waiting", "Staff: a bag to review"
    FIRST_CHECK_PASSED = "first_check_passed", "LegitApp authenticated it (build E55)"
    FIRST_CHECK_FAILED = "first_check_failed", "It didn't pass LegitApp (build E55)"


class SellEmail(BaseModel):
    """One sell-flow email (build E45). The row is written in the same transaction as
    the change it tells about and sent once that commits; ``key`` (the assessment,
    price or listing it is about) keeps a repeat from sending twice. Unsent rows are
    retried by the 5-minute job, up to ``MAX_ATTEMPTS``."""

    MAX_ATTEMPTS = 5

    submission = models.ForeignKey(SellSubmission, on_delete=models.CASCADE, related_name="emails")
    kind = models.CharField(max_length=20, choices=SellEmailKind.choices)
    key = models.CharField(max_length=64)
    sent_to = models.JSONField(default=list, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = "sell_emails"
        ordering = ("-created_at",)
        verbose_name = "sell-flow email"
        constraints = (
            models.UniqueConstraint(
                fields=("submission", "kind", "key"), name="sell_emails_once_each"
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=SellEmailKind.values), name="sell_emails_kind_known"
            ),
        )
        indexes = (models.Index(fields=("sent_at", "attempts"), name="sell_emails_waiting_idx"),)

    def __str__(self) -> str:
        return f"{self.get_kind_display()} for {self.submission_id}"


class CaptureSession(BaseModel):
    """Thirty minutes of live photos for one bag, from one phone (build E54; the Figma's
    S3.1-S4.4).

    She starts it on the desktop (or on her phone). The desktop shows a QR code: the
    pairing link carries a one-time token; the phone that opens it gets its own camera
    key and can then only take this bag's photos until the session ends. Her first photo
    shows the session code written on paper next to the bag; twice, at random points, the
    phone asks for a pose chosen by the server (``CapturePoseCheck``). Only hashes of the
    token and the key are kept."""

    submission = models.ForeignKey(
        SellSubmission, on_delete=models.CASCADE, related_name="capture_sessions"
    )
    started_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=4, help_text="Written on paper for the first photo.")
    pair_token_hash = models.CharField(max_length=64, unique=True)
    camera_key_hash = models.CharField(max_length=64, blank=True)
    device_label = models.CharField(max_length=40, blank=True, help_text="Such as iPhone.")
    paired_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    photos_taken = models.PositiveSmallIntegerField(default=0)
    code_photo = models.ForeignKey(
        SubmissionPhoto,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="The first photo, with the session code on paper.",
    )

    class Meta:
        db_table = "capture_sessions"
        ordering = ("-created_at",)
        constraints = (
            models.UniqueConstraint(
                fields=("submission",),
                condition=models.Q(ended_at__isnull=True),
                name="capture_sessions_one_open_per_bag",
            ),
            models.CheckConstraint(
                condition=models.lookups.Exact(Length("code"), 4),
                name="capture_sessions_code_is_4",
            ),
            models.UniqueConstraint(
                fields=("camera_key_hash",),
                condition=~models.Q(camera_key_hash=""),
                name="capture_sessions_camera_key_unique",
            ),
        )

    def __str__(self) -> str:
        return f"Session {self.code}"


class CapturePoseCheck(BaseModel):
    """One random check: after ``after_photos`` photos, her phone asks for this pose and
    she has seconds to take it (build E54)."""

    session = models.ForeignKey(
        CaptureSession, on_delete=models.CASCADE, related_name="pose_checks"
    )
    number = models.PositiveSmallIntegerField(help_text="1 or 2.")
    pose = models.CharField(max_length=30)
    prompt = models.CharField(max_length=120)
    after_photos = models.PositiveSmallIntegerField()
    status = models.CharField(
        max_length=10, choices=PoseCheckStatus.choices, default=PoseCheckStatus.WAITING
    )
    asked_at = models.DateTimeField(null=True, blank=True)
    taken_at = models.DateTimeField(null=True, blank=True)
    missed = models.PositiveSmallIntegerField(default=0, help_text="Times she ran out of time.")
    file = models.FileField(db_column="storage_key", max_length=500, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)

    class Meta:
        db_table = "capture_pose_checks"
        ordering = ("session", "number")
        constraints = (
            models.UniqueConstraint(
                fields=("session", "number"), name="capture_pose_checks_one_per_number"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=PoseCheckStatus.values),
                name="capture_pose_checks_status_known",
            ),
            models.CheckConstraint(
                condition=~models.Q(status=PoseCheckStatus.DONE) | ~models.Q(file=""),
                name="capture_pose_checks_done_has_photo",
            ),
        )

    def __str__(self) -> str:
        return f"Check {self.number}: {self.prompt}"


class AuthenticateFirstRule(BaseModel):
    """A design that is always authenticated before listing (``required``; the ML team's
    list: the most copied models), or for which she may choose it (``offered``; S12 says
    "Not available for this model yet" otherwise). Build E55. A change applies to bags
    whose design is confirmed after it."""

    product_model = models.OneToOneField(
        "catalog.ProductModel", on_delete=models.PROTECT, related_name="authenticate_first"
    )
    mode = models.CharField(
        max_length=10, choices=AuthenticateFirstMode.choices, default=AuthenticateFirstMode.REQUIRED
    )
    is_active = models.BooleanField(default=True)
    note = models.CharField(max_length=200, blank=True, help_text="Why (staff only).")

    class Meta:
        db_table = "authenticate_first_rules"
        ordering = ("product_model__brand__name", "product_model__name")
        verbose_name = "authenticate-first design"
        constraints = (
            models.CheckConstraint(
                condition=models.Q(mode__in=AuthenticateFirstMode.values),
                name="authenticate_first_rules_mode_known",
            ),
        )

    def __str__(self) -> str:
        return f"{self.product_model}: {self.get_mode_display()}"

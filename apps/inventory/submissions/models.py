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
from apps.inventory.submissions.enums import QualityReason, QualityStatus, SubmissionStatus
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

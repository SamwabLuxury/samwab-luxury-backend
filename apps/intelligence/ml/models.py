"""Jobs sent to the photo service and the model versions that answered them
(ML handoff: ``ml_runs``, ``ml_model_versions``; build E38).

Django owns the data and the decisions; the photo service (``SamwabLuxuryAI``)
only computes. Each job is one row here, with exactly what was sent and what
came back, for audit and retraining.
"""

from django.db import models

from apps.intelligence.ml.enums import (
    Authenticity,
    OutcomeSource,
    RunStatus,
    RunStep,
    VersionStatus,
)
from apps.platform.core.models import BaseModel


class MlModelVersion(BaseModel):
    """One trained model version. Rows are added by the ML engineer in the admin, or
    automatically (as ``shadow``) the first time a job result names a new version."""

    component = models.CharField(
        max_length=40, help_text="Such as quality_gate, slot_checker, embedder, originality."
    )
    version = models.CharField(max_length=80, help_text="Such as qg-1.0.0.")
    artifact_uri = models.CharField(max_length=500, blank=True)
    dataset_version = models.CharField(max_length=80, blank=True)
    test_metrics = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=10, choices=VersionStatus.choices, default=VersionStatus.SHADOW
    )

    class Meta:
        db_table = "ml_model_versions"
        ordering = ("component", "-created_at")
        verbose_name = "model version"
        constraints = (
            models.UniqueConstraint(
                fields=("component", "version"), name="ml_model_versions_component_version"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=VersionStatus.values),
                name="ml_model_versions_status_known",
            ),
        )

    def __str__(self) -> str:
        return f"{self.component} {self.version}"


class MlRun(BaseModel):
    """One job sent to the photo service, and its answer. The id is the job's ``run_id``."""

    submission = models.ForeignKey(
        "submissions.SellSubmission", on_delete=models.CASCADE, related_name="ml_runs"
    )
    step = models.CharField(max_length=20, choices=RunStep.choices)
    status = models.CharField(max_length=10, choices=RunStatus.choices, default=RunStatus.QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0, help_text="Times it was sent.")
    error = models.CharField(max_length=300, blank=True)
    model_versions = models.JSONField(default=dict, blank=True)
    request = models.JSONField(default=dict, help_text="Exactly what was sent.")
    response = models.JSONField(null=True, blank=True, help_text="Exactly what came back.")
    queued_at = models.DateTimeField(auto_now_add=True)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "ml_runs"
        ordering = ("-queued_at",)
        verbose_name = "photo service job"
        constraints = (
            models.CheckConstraint(
                condition=models.Q(step__in=RunStep.values), name="ml_runs_step_known"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=RunStatus.values), name="ml_runs_status_known"
            ),
        )
        indexes = (
            models.Index(fields=("status", "last_sent_at"), name="ml_runs_waiting_idx"),
            models.Index(fields=("submission", "step"), name="ml_runs_submission_step_idx"),
        )

    def __str__(self) -> str:
        return f"{self.step} job {self.pk} ({self.status})"


class ImageEmbedding(BaseModel):
    """One photo's fingerprint from the photo service's embedder (ML handoff:
    ``image_embeddings``; build E40).

    A seller's photo, or a photo of a verified house piece (the reference set,
    ``is_reference``). Stored as a plain list of numbers with the model that made
    it: the photo service does the matching itself, so the database needs no
    vector search yet (pgvector can come when Django has to search). A model
    change means new numbers, so each row names its model, and only vectors of
    ``ML_EMBEDDING_DIMENSIONS`` numbers are kept (fake mode's 8 are skipped).
    """

    submission_photo = models.ForeignKey(
        "submissions.SubmissionPhoto",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="embeddings",
    )
    media = models.ForeignKey(
        "pieces.Media", on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    region = models.CharField(
        max_length=20, default="whole", help_text="whole, or a close-up: logo, serial, …"
    )
    product_model = models.ForeignKey(
        "catalog.ProductModel",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text="Known only for the reference set.",
    )
    is_reference = models.BooleanField(default=False)
    model = models.CharField(max_length=80, help_text="Such as dinov2:dinov2-small.")
    dimensions = models.PositiveSmallIntegerField()
    vector = models.JSONField()
    ml_run = models.ForeignKey(
        MlRun, on_delete=models.SET_NULL, null=True, blank=True, related_name="embeddings"
    )

    class Meta:
        db_table = "image_embeddings"
        ordering = ("-created_at",)
        verbose_name = "photo fingerprint"
        constraints = (
            models.CheckConstraint(
                condition=models.Q(submission_photo__isnull=False, media__isnull=True)
                | models.Q(submission_photo__isnull=True, media__isnull=False),
                name="image_embeddings_one_photo",
            ),
            models.CheckConstraint(
                condition=models.Q(dimensions__gt=0), name="image_embeddings_has_dimensions"
            ),
            models.UniqueConstraint(
                fields=("submission_photo", "model", "region"),
                condition=models.Q(submission_photo__isnull=False),
                name="image_embeddings_one_per_photo_model_region",
            ),
            models.UniqueConstraint(
                fields=("media", "model", "region"),
                condition=models.Q(media__isnull=False),
                name="image_embeddings_one_per_media_model_region",
            ),
        )

    def __str__(self) -> str:
        return f"{self.model} fingerprint ({self.dimensions} numbers)"


class OriginalityThresholdSet(BaseModel):
    """The accept and decline levels for the originality score, and shadow mode
    (ML handoff: ``originality_threshold_sets``; build E41).

    Never edited once in force: a change is a new version with its own start time.
    In shadow mode (at launch) every bag goes to staff and the model only advises.
    """

    version = models.PositiveIntegerField(unique=True, editable=False)
    effective_from = models.DateTimeField(help_text="In force from this moment.")
    accept_at = models.DecimalField(
        max_digits=5, decimal_places=4, help_text="At or above: the model would accept."
    )
    decline_below = models.DecimalField(
        max_digits=5, decimal_places=4, help_text="Below: the model would decline."
    )
    shadow_mode = models.BooleanField(
        default=True, help_text="Staff decide every bag; the model only advises."
    )
    confidence_bands = models.JSONField(
        default=list,
        blank=True,
        help_text='What the seller reads for a score, highest first, such as [{"from": '
        '0.9, "label": "Strong match"}]. Below every band: no label.',
    )
    note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    class Meta:
        db_table = "originality_threshold_sets"
        ordering = ("-version",)
        verbose_name = "originality threshold set"
        constraints = (
            models.CheckConstraint(
                condition=models.Q(decline_below__gte=0)
                & models.Q(accept_at__lte=1)
                & models.Q(decline_below__lte=models.F("accept_at")),
                name="originality_thresholds_in_order",
            ),
        )

    def __str__(self) -> str:
        return f"Thresholds v{self.version}"


class AssessmentDecision(models.TextChoices):
    ACCEPT = "accept", "Accept"
    REVIEW = "review", "Staff review"
    DECLINE = "decline", "Decline"
    UNSURE = "unsure", "More photos"


class DecidedBy(models.TextChoices):
    MODEL = "model", "Model"
    STAFF = "staff", "Staff"


class OriginalityAssessment(BaseModel):
    """One originality decision on a submission (ML handoff: ``originality_assessments``;
    build E41). Append-only: the newest row is the submission's decision; a staff
    decision is a new row pointing at the model row it overrides (if any).

    Score, evidence and the weakest detail are for staff only; the seller reads
    ``seller_reasons`` (codes) and ``confidence_label``.
    """

    submission = models.ForeignKey(
        "submissions.SellSubmission", on_delete=models.CASCADE, related_name="assessments"
    )
    ml_run = models.ForeignKey(
        MlRun, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    model_version = models.CharField(max_length=80, blank=True)
    threshold_set = models.ForeignKey(
        OriginalityThresholdSet, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    decided_by = models.CharField(max_length=10, choices=DecidedBy.choices)
    staff_user = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    overrides = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    staff_note = models.TextField(blank=True)
    score = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True)
    decision = models.CharField(max_length=10, choices=AssessmentDecision.choices)
    model_decision = models.CharField(
        max_length=10, blank=True, help_text="What the service itself suggested."
    )
    is_shadow = models.BooleanField(default=False)
    evidence = models.JSONField(default=list, blank=True)
    weakest_detail = models.CharField(max_length=60, blank=True)
    missing_slots = models.JSONField(default=list, blank=True)
    seller_reasons = models.JSONField(default=list, blank=True)
    suggested_grade = models.CharField(max_length=20, blank=True)
    confidence_label = models.CharField(max_length=40, blank=True)

    class Meta:
        db_table = "originality_assessments"
        ordering = ("-created_at",)
        verbose_name = "originality assessment"
        constraints = (
            models.CheckConstraint(
                condition=models.Q(decision__in=AssessmentDecision.values),
                name="originality_assessments_decision_known",
            ),
            models.CheckConstraint(
                condition=models.Q(decided_by=DecidedBy.MODEL)
                | models.Q(decided_by=DecidedBy.STAFF, staff_user__isnull=False),
                name="originality_assessments_staff_named",
            ),
            models.CheckConstraint(
                condition=models.Q(score__isnull=True)
                | (models.Q(score__gte=0) & models.Q(score__lte=1)),
                name="originality_assessments_score_0_to_1",
            ),
        )
        indexes = (
            models.Index(fields=("submission", "-created_at"), name="originality_latest_idx"),
        )

    def __str__(self) -> str:
        return f"{self.get_decision_display()} by {self.decided_by}"


class MlOutcome(BaseModel):
    """What turned out to be true about an earlier run, waiting to go to the photo
    service's ``POST /v1/outcomes`` (build E51; the guide, section 7). Sent in
    batches by the 5-minute job; a refused one keeps its error and is not resent.
    Never personal data: no names, emails or staff notes."""

    run = models.ForeignKey(MlRun, on_delete=models.CASCADE, related_name="outcomes")
    step = models.CharField(max_length=20, choices=RunStep.choices)
    source = models.CharField(max_length=20, choices=OutcomeSource.choices)
    brand = models.CharField(max_length=80, blank=True, help_text="The true brand's slug.")
    model = models.CharField(max_length=120, blank=True, help_text="The true design's slug.")
    authenticity = models.CharField(max_length=20, choices=Authenticity.choices, blank=True)
    note = models.CharField(max_length=500, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = "ml_outcomes"
        ordering = ("-created_at",)
        verbose_name = "outcome sent to the photo service"
        constraints = (
            models.CheckConstraint(
                condition=models.Q(source__in=OutcomeSource.values), name="ml_outcomes_source_known"
            ),
        )
        indexes = (models.Index(fields=("sent_at", "attempts"), name="ml_outcomes_waiting_idx"),)

    def __str__(self) -> str:
        return f"{self.source} outcome for {self.step} job {self.run_id}"

    def as_payload(self) -> dict[str, str]:
        found = {
            "run_id": str(self.run_id),
            "step": self.step,
            "source": self.source,
            "submission_id": str(self.run.submission_id),
        }
        for name in ("brand", "model", "authenticity", "note"):
            if getattr(self, name):
                found[name] = getattr(self, name)
        return found

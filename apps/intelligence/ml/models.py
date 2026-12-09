"""Jobs sent to the photo service and the model versions that answered them
(ML handoff: ``ml_runs``, ``ml_model_versions``; build E38).

Django owns the data and the decisions; the photo service (``SamwabLuxuryAI``)
only computes. Each job is one row here, with exactly what was sent and what
came back, for audit and retraining.
"""

from django.db import models

from apps.intelligence.ml.enums import RunStatus, RunStep, VersionStatus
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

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

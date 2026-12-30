"""The photo service in the admin (build E38), for superusers: every job sent and its
answer (read only), and the model versions that answered (the ML engineer may edit
their status, test results and where the weights live)."""

import json
from typing import Any

from django.contrib import admin
from django.db.models import Max
from django.http import HttpRequest
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

from apps.intelligence.ml import staff_advice
from apps.intelligence.ml.models import (
    ImageEmbedding,
    MlModelVersion,
    MlOutcome,
    MlRun,
    OriginalityAssessment,
    OriginalityThresholdSet,
)
from apps.platform.core.admin_badges import TONES, status_column
from apps.platform.core.admin_look import ModelAdmin


def _pretty(value: Any, label: str = "Show the service's full answer") -> SafeString:
    """Raw JSON folded away (build E78): kept exactly as sent, for the record and the ML
    engineer, but staff read the review page, not this."""
    if value in (None, {}, []):
        return format_html("{}", "—")
    return format_html(
        '<details><summary>{}</summary><pre style="white-space:pre-wrap;max-width:60rem">{}'
        "</pre></details>",
        label,
        json.dumps(value, indent=2, sort_keys=True),
    )


def _review_link(submission_id: Any) -> SafeString:
    """The readable page for this bag (build E78; the ML engineer's voice note, 27 Dec)."""
    if not submission_id:
        return format_html("{}", "—")
    url = reverse("admin:submissions_bagtoreview_review", args=[submission_id])
    return format_html(
        '<a class="button" href="{}">Open the review page</a> '
        '<span class="help">The bag, the photos and the service\'s advice, in words.</span>',
        url,
    )


def _lines(values: Any) -> SafeString:
    items = [str(value) for value in values or [] if value not in (None, "")]
    if not items:
        return format_html("{}", "—")
    return format_html("<ul>{}</ul>", format_html_join("", "<li>{}</li>", ((i,) for i in items)))


def _evidence_table(rows: Any) -> SafeString:
    rows = [row for row in rows or [] if isinstance(row, dict)]
    if not rows:
        return format_html("{}", "—")
    body = format_html_join(
        "",
        "<tr><td>{}</td><td>{}</td><td>{}</td></tr>",
        ((row.get("detail", ""), row.get("score", ""), row.get("status", "")) for row in rows),
    )
    return format_html(
        '<table class="samwab-evidence"><thead><tr><th>Detail</th><th>Score</th>'
        "<th>Looks</th></tr></thead><tbody>{}</tbody></table>",
        body,
    )


@admin.register(MlRun)
class MlRunAdmin(ModelAdmin):  # type: ignore[type-arg]
    list_display = ("pk", "step", "state", "attempts", "submission", "queued_at", "finished_at")
    list_filter = ("step", "status")
    list_select_related = ("submission",)
    search_fields = ("id", "submission__id", "submission__seller__email")
    ordering = ("-queued_at",)
    state = status_column("status", TONES["ml_run_status"], "Status")
    fields = (
        "review_page",
        "submission",
        "step",
        "state",
        "advice",
        "attempts",
        "error",
        "versions",
        "sent",
        "answer",
        "queued_at",
        "last_sent_at",
        "finished_at",
    )
    readonly_fields = fields

    @admin.display(description="Read it")
    def review_page(self, run: MlRun) -> SafeString:
        return _review_link(run.submission_id)

    @admin.display(description="The service's advice")
    def advice(self, run: MlRun) -> SafeString:
        found = staff_advice.read(run.response)
        if found is None:
            return format_html("{}", "—")
        words = [found["label"], found["headline"], found["points"]]
        if found["risk"]:
            words.append(f"Risk: {found['risk']}")
        return _lines(words)

    @admin.display(description="Model versions")
    def versions(self, run: MlRun) -> SafeString:
        return _pretty(run.model_versions, "Show the versions")

    @admin.display(description="Sent")
    def sent(self, run: MlRun) -> SafeString:
        return _pretty(run.request, "Show what we sent")

    @admin.display(description="Answer")
    def answer(self, run: MlRun) -> SafeString:
        return _pretty(run.response)

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(MlModelVersion)
class MlModelVersionAdmin(ModelAdmin):  # type: ignore[type-arg]
    list_display = ("component", "version", "status", "dataset_version", "created_at")
    list_filter = ("component", "status")
    search_fields = ("component", "version")
    fields = ("component", "version", "status", "artifact_uri", "dataset_version", "test_metrics")

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        return ("component", "version") if obj is not None else ()

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(ImageEmbedding)
class ImageEmbeddingAdmin(ModelAdmin):  # type: ignore[type-arg]
    """Photo fingerprints (build E40), read only. The numbers themselves are not shown."""

    list_display = ("model", "region", "dimensions", "is_reference", "created_at")
    list_filter = ("model", "is_reference", "region")
    fields = (
        "submission_photo",
        "media",
        "region",
        "product_model",
        "is_reference",
        "model",
        "dimensions",
        "ml_run",
        "created_at",
    )
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(OriginalityThresholdSet)
class OriginalityThresholdSetAdmin(ModelAdmin):  # type: ignore[type-arg]
    """A3: the accept and decline levels, and shadow mode (build E41). A set already in
    force can't be edited: add a new version with its own start time."""

    list_display = (
        "version",
        "effective_from",
        "accept_at",
        "decline_below",
        "shadow_mode",
        "in_force",
        "created_by",
    )
    ordering = ("-version",)
    fields = (
        "effective_from",
        "accept_at",
        "decline_below",
        "shadow_mode",
        "confidence_bands",
        "note",
    )

    @admin.display(description="In force", boolean=True)
    def in_force(self, thresholds: OriginalityThresholdSet) -> bool:
        from apps.intelligence.ml.originality import thresholds_in_force

        current = thresholds_in_force()
        return current is not None and current.pk == thresholds.pk

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        if obj is not None and obj.effective_from <= timezone.now():
            return False  # in force or past: never edited
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: bool) -> None:
        if not change:
            highest = OriginalityThresholdSet.objects.aggregate(top=Max("version"))["top"]
            obj.version = (highest or 0) + 1
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(OriginalityAssessment)
class OriginalityAssessmentAdmin(ModelAdmin):  # type: ignore[type-arg]
    """Every originality decision, the model's and staff's (read only; append-only)."""

    list_display = ("submission", "decided_by", "decision", "score", "is_shadow", "created_at")
    list_filter = ("decided_by", "decision", "is_shadow")
    list_select_related = ("submission",)
    ordering = ("-created_at",)
    fields = (
        "review_page",
        "submission",
        "decided_by",
        "staff_user",
        "decision",
        "model_decision",
        "score",
        "is_shadow",
        "threshold_set",
        "model_version",
        "weakest_detail",
        "evidence_table",
        "missing_photos",
        "reasons_for_her",
        "confidence_label",
        "suggested_grade",
        "overrides",
        "staff_note",
        "ml_run",
        "created_at",
    )
    readonly_fields = fields

    @admin.display(description="Read it")
    def review_page(self, assessment: OriginalityAssessment) -> SafeString:
        return _review_link(assessment.submission_id)

    @admin.display(description="Evidence")
    def evidence_table(self, assessment: OriginalityAssessment) -> SafeString:
        return _evidence_table(assessment.evidence)

    @admin.display(description="Photos missing")
    def missing_photos(self, assessment: OriginalityAssessment) -> SafeString:
        return _lines(assessment.missing_slots)

    @admin.display(description="Reasons she reads (codes)")
    def reasons_for_her(self, assessment: OriginalityAssessment) -> SafeString:
        return _lines(assessment.seller_reasons)

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(MlOutcome)
class MlOutcomeAdmin(ModelAdmin):  # type: ignore[type-arg]
    """Read only: what turned out to be true, sent back to the photo service (E51)."""

    list_display = ("created_at", "step", "source", "brand", "model", "authenticity", "sent_at")
    list_filter = ("source", "step", "authenticity")
    fields = (
        "run",
        "step",
        "source",
        "brand",
        "model",
        "authenticity",
        "note",
        "sent_at",
        "attempts",
        "error",
        "created_at",
    )
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

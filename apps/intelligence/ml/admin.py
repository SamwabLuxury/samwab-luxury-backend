"""The photo service in the admin (build E38), for superusers: every job sent and its
answer (read only), and the model versions that answered (the ML engineer may edit
their status, test results and where the weights live)."""

import json
from typing import Any

from django.contrib import admin
from django.db.models import Max
from django.http import HttpRequest
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import SafeString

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


def _pretty(value: Any) -> SafeString:
    return format_html(
        '<pre style="white-space:pre-wrap;max-width:60rem">{}</pre>',
        json.dumps(value, indent=2, sort_keys=True),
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
        "submission",
        "step",
        "state",
        "attempts",
        "error",
        "model_versions",
        "sent",
        "answer",
        "queued_at",
        "last_sent_at",
        "finished_at",
    )
    readonly_fields = fields

    @admin.display(description="Sent")
    def sent(self, run: MlRun) -> SafeString:
        return _pretty(run.request)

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
        "evidence",
        "missing_slots",
        "seller_reasons",
        "confidence_label",
        "suggested_grade",
        "overrides",
        "staff_note",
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

"""The photo service in the admin (build E38), for superusers: every job sent and its
answer (read only), and the model versions that answered (the ML engineer may edit
their status, test results and where the weights live)."""

import json
from typing import Any

from django.contrib import admin
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.intelligence.ml.models import ImageEmbedding, MlModelVersion, MlRun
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

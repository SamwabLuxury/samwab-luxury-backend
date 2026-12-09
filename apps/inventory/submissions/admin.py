"""Sell submissions in the admin (build E38): read only, oldest checks first.

Staff see every photo, its quality result and the photo service's measurements.
Decisions on a bag (accept, decline, ask for photos) come with the review queue
in build E41; until then this is where staff look. The date code is shown to
staff only.
"""

from typing import Any

from django.contrib import admin
from django.core.files.storage import default_storage
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.inventory.submissions.models import SellSubmission, SubmissionPhoto
from apps.platform.core.admin_badges import TONES, status_column, thumbnail
from apps.platform.core.admin_look import ModelAdmin, TabularInline


class ReadOnly:
    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


def _photo_url(photo: SubmissionPhoto) -> str | None:
    try:
        return default_storage.url(photo.stored_name) if photo.stored_name else None
    except Exception:  # storage away: show the empty square, not an error page
        return None


class SubmissionPhotoInline(ReadOnly, TabularInline):  # type: ignore[type-arg]
    model = SubmissionPhoto
    fields = ("picture", "slot", "quality", "quality_reason", "current", "size", "created_at")
    readonly_fields = fields
    extra = 0
    ordering = ("capture_shot__sort_order", "-created_at")
    quality = status_column("quality_status", TONES["quality_status"], "Quality")

    @admin.display(description="Photo")
    def picture(self, photo: SubmissionPhoto) -> SafeString:
        url = _photo_url(photo)
        if not url:
            return thumbnail(None, "")
        return format_html(
            '<a href="{}" target="_blank" rel="noopener">{}</a>',
            url,
            thumbnail(url, photo.capture_shot.name, 64),
        )

    @admin.display(description="Slot")
    def slot(self, photo: SubmissionPhoto) -> str:
        return photo.capture_shot.name

    @admin.display(description="Current", boolean=True)
    def current(self, photo: SubmissionPhoto) -> bool:
        return photo.is_current

    @admin.display(description="Size")
    def size(self, photo: SubmissionPhoto) -> str:
        return f"{photo.width} × {photo.height} ({photo.original_format})"


@admin.register(SellSubmission)
class SellSubmissionAdmin(ReadOnly, ModelAdmin):  # type: ignore[type-arg]
    list_display = ("what", "seller_email", "state", "photo_count", "submitted_at", "created_at")
    list_filter = ("status", "category")
    list_select_related = ("seller", "category", "claimed_brand", "claimed_product_model")
    search_fields = ("seller__email", "claimed_product_model__name", "claimed_brand__name")
    ordering = ("-created_at",)
    inlines = (SubmissionPhotoInline,)
    state = status_column("status", TONES["submission_status"], "Status")
    fieldsets = (
        (None, {"fields": ("seller", "state", "category", "capture_protocol", "jobs")}),
        (
            "What she says it is",
            {
                "fields": (
                    "claimed_brand",
                    "claimed_product_model",
                    "size_label",
                    "colour",
                    "material",
                    "production_year",
                    "serial_code",
                    "serial_not_found",
                    "declared_condition",
                    "declared_repairs",
                    "completeness",
                )
            },
        ),
        ("Dates", {"fields": ("training_consent", "created_at", "submitted_at")}),
    )
    readonly_fields = (
        "seller",
        "state",
        "category",
        "capture_protocol",
        "jobs",
        "claimed_brand",
        "claimed_product_model",
        "size_label",
        "colour",
        "material",
        "production_year",
        "serial_code",
        "serial_not_found",
        "declared_condition",
        "declared_repairs",
        "completeness",
        "training_consent",
        "created_at",
        "submitted_at",
    )

    @admin.display(description="Bag")
    def what(self, submission: SellSubmission) -> str:
        design = submission.claimed_product_model
        brand = submission.claimed_brand
        if design is not None:
            return f"{brand.name if brand else ''} {design.name}".strip()
        return brand.name if brand else str(submission.category)

    @admin.display(description="Seller", ordering="seller__email")
    def seller_email(self, submission: SellSubmission) -> str:
        return submission.seller.email

    @admin.display(description="Photos")
    def photo_count(self, submission: SellSubmission) -> int:
        return submission.photos.filter(is_current=True).count()

    @admin.display(description="Photo service jobs")
    def jobs(self, submission: SellSubmission) -> SafeString:
        link = reverse("admin:ml_mlrun_changelist") + f"?submission__id__exact={submission.pk}"
        count = submission.ml_runs.count()
        return format_html('<a class="text-link" href="{}">{} jobs</a>', link, count)

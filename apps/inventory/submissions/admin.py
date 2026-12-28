"""Sell submissions in the admin (build E38): read only, oldest checks first.

Staff see every photo, its quality result and the photo service's measurements.
Decisions on a bag (accept, decline, ask for photos) come with the review queue
in build E41; until then this is where staff look. The date code is shown to
staff only.
"""

from typing import Any

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.core.files.storage import default_storage
from django.db.models import F, Q
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.intelligence.ml import staff_advice
from apps.intelligence.ml.models import AssessmentDecision
from apps.inventory.catalog.enums import ConditionGrade
from apps.inventory.catalog.models import ProductModel
from apps.inventory.submissions import authenticate_first, price_hold, review
from apps.inventory.submissions.enums import QualityStatus
from apps.inventory.submissions.identify_view import identify_view
from apps.inventory.submissions.models import (
    AuthenticateFirstRule,
    BagToReview,
    CaptureSession,
    SellEmail,
    SellSubmission,
    SubmissionPhoto,
)
from apps.inventory.submissions.selectors import slots
from apps.platform.core.admin_badges import TONES, status_column, thumbnail
from apps.platform.core.admin_dollars import cents_as_dollars
from apps.platform.core.admin_look import ModelAdmin, TabularInline
from apps.platform.core.exceptions import AppError


class ReadOnly:
    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


def _photo_url(photo: Any) -> str | None:
    try:
        return default_storage.url(photo.stored_name) if photo.stored_name else None
    except Exception:  # storage away: show the empty square, not an error page
        return None


def bag_name(submission: SellSubmission) -> str:
    if submission.typed_model_name and submission.confirmed_product_model is None:
        brand_name = submission.confirmed_brand.name if submission.confirmed_brand else ""
        return f"{brand_name} {submission.typed_model_name} (typed)".strip()
    design = submission.claimed_product_model
    brand = submission.claimed_brand
    if design is not None:
        return f"{brand.name if brand else ''} {design.name}".strip()
    return brand.name if brand else str(submission.category)


class SubmissionPhotoInline(ReadOnly, TabularInline):  # type: ignore[type-arg]
    model = SubmissionPhoto
    fields = (
        "picture",
        "slot",
        "quality",
        "quality_reason",
        "current",
        "live",
        "session_code",
        "size",
        "created_at",
    )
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

    @admin.display(description="Live camera")
    def live(self, photo: SubmissionPhoto) -> str:
        """Build E54: the stamp of a live photo; an upload says so."""
        return photo.stamp or "Uploaded"

    @admin.display(description="Session code on paper")
    def session_code(self, photo: SubmissionPhoto) -> str:
        """Build E54c: what the photo service read on the code photo, for staff to judge.

        Build E57: on the code photo, no ``code_*`` fields once checked means her code
        reader was unavailable (the ML team, 18 Dec): staff look at the paper themselves.
        """
        from apps.inventory.submissions.services import _is_code_photo

        metrics = photo.quality_metrics or {}
        if "code_match" not in metrics:
            if not _is_code_photo(photo):
                return "–"
            if photo.quality_status == QualityStatus.PENDING:
                return "Checking…"
            return "Not checked: the code reader was unavailable. Look at the paper yourself."
        read = metrics.get("code_read") or "nothing readable"
        sure = metrics.get("code_confidence")
        how_sure = f", {round(float(sure) * 100)}% sure" if isinstance(sure, (int, float)) else ""
        verdict = "matches" if metrics.get("code_match") else "doesn't match"
        return f"Read “{read}”: {verdict}{how_sure}"


class CaptureSessionInline(ReadOnly, TabularInline):  # type: ignore[type-arg]
    """Build E54: her live camera sessions. The first photo shows the code on paper; the
    random checks' photos are here to compare with her bag photos."""

    model = CaptureSession
    fields = ("code", "phone", "started", "ended", "photos_taken", "random_checks")
    readonly_fields = fields
    extra = 0
    verbose_name = "camera session"
    verbose_name_plural = "camera sessions (live photos)"

    @admin.display(description="Phone")
    def phone(self, session: CaptureSession) -> str:
        if session.paired_at is None:
            return "Never paired"
        return f"{session.device_label or 'Phone'}, paired {_when(session.paired_at)}"

    @admin.display(description="Started")
    def started(self, session: CaptureSession) -> str:
        return _when(session.created_at)

    @admin.display(description="Ended")
    def ended(self, session: CaptureSession) -> str:
        if session.ended_at is not None:
            return _when(session.ended_at)
        return "Ran out" if timezone.now() >= session.expires_at else "Open"

    @admin.display(description="Random checks")
    def random_checks(self, session: CaptureSession) -> SafeString:
        lines = []
        for check in session.pose_checks.all():
            missed = f", missed {check.missed}×" if check.missed else ""
            if check.file:
                url = default_storage.url(check.file.name)
                lines.append(
                    format_html(
                        '<div>{}. {}{} <a href="{}" target="_blank" rel="noopener">{}</a></div>',
                        check.number,
                        check.prompt,
                        missed,
                        url,
                        thumbnail(url, check.prompt, 48),
                    )
                )
            else:
                lines.append(
                    format_html(
                        "<div>{}. {} ({}{})</div>",
                        check.number,
                        check.prompt,
                        check.get_status_display(),
                        missed,
                    )
                )
        return format_html("{}", SafeString("".join(lines))) if lines else SafeString("None")


def _when(at: Any) -> str:
    local = timezone.localtime(at)
    return f"{local.day} {local:%b %H:%M}"  # no %-d: Windows has none


@admin.register(SellSubmission)
class SellSubmissionAdmin(ReadOnly, ModelAdmin):  # type: ignore[type-arg]
    list_display = ("what", "seller_email", "state", "photo_count", "submitted_at", "created_at")
    list_filter = ("status", "first_check_status", "authenticate_first_required", "category")
    list_select_related = ("seller", "category", "claimed_brand", "claimed_product_model")
    search_fields = ("seller__email", "claimed_product_model__name", "claimed_brand__name")
    ordering = ("-created_at",)
    inlines = (SubmissionPhotoInline, CaptureSessionInline)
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
        ("Authenticate first", {"fields": ("authenticate_first",)}),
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
        "authenticate_first",
    )

    @admin.display(description="Bag")
    def what(self, submission: SellSubmission) -> str:
        return bag_name(submission)

    @admin.display(description="LegitApp before listing")
    def authenticate_first(self, submission: SellSubmission) -> SafeString:
        """Build E55: where it stands, and the page to record a step."""
        if submission.authenticate_first_required:
            said = f"Required ({submission.get_authenticate_first_reason_display()})"
        elif submission.authenticate_first_offered:
            said = "Offered"
        else:
            said = "Not offered for this design"
        step = submission.get_first_check_status_display()
        if submission.authenticated_after_listing:
            step += " (asked with Authenticate now, while on sale)"  # build E64
        url = reverse("admin:submissions_sellsubmission_authenticate_first", args=[submission.pk])
        return format_html(
            '{} · LegitApp: {}{} · <a class="text-link" href="{}">Record a step</a>',
            said,
            step,
            f" (case {submission.first_check_reference})"
            if submission.first_check_reference
            else "",
            url,
        )

    def get_urls(self) -> list[Any]:
        own = [
            path(
                "<uuid:pk>/authenticate-first/",
                self.admin_site.admin_view(self.authenticate_first_view),
                name="submissions_sellsubmission_authenticate_first",
            )
        ]
        return own + super().get_urls()

    def authenticate_first_view(self, request: HttpRequest, pk: Any) -> HttpResponse:
        """Build E55: require it, send it to LegitApp, record LegitApp's verdict."""
        if not request.user.has_perm("submissions.review_sellsubmission"):
            raise PermissionDenied
        submission = (
            SellSubmission.objects.select_related(
                "seller", "confirmed_product_model__brand", "first_check_decided_by"
            )
            .filter(pk=pk)
            .first()
        )
        if submission is None:
            raise Http404
        error, typed = "", {"step": "", "reference": "", "note": ""}
        if request.method == "POST" and request.POST.get("release_price") == "1":
            # Build E77: staff checked a very low price; the listing goes live.
            try:
                price_hold.release(submission, by=request.user)  # type: ignore[arg-type]
            except AppError as refused:
                error = refused.message
            else:
                self.message_user(request, f"{self.what(submission)} is live.")
                return redirect("admin:submissions_bagtoreview_changelist")
        elif request.method == "POST":
            typed = {name: request.POST.get(name, "").strip() for name in typed}
            by = request.user
            try:
                if typed["step"] in ("require", "not_required"):
                    authenticate_first.mark(
                        submission,
                        required=typed["step"] == "require",
                        note=typed["note"],
                        by=by,  # type: ignore[arg-type]
                    )
                elif typed["step"] == "sent":
                    authenticate_first.sent(
                        submission,
                        reference=typed["reference"],
                        by=by,  # type: ignore[arg-type]
                    )
                elif typed["step"] in ("passed", "failed"):
                    authenticate_first.verdict(
                        submission,
                        passed=typed["step"] == "passed",
                        reference=typed["reference"],
                        by=by,  # type: ignore[arg-type]
                    )
                else:
                    raise ValueError
            except AppError as refused:
                error = refused.message
            except ValueError:
                error = "Choose what happened."
            else:
                self.message_user(request, f"Saved for {self.what(submission)}.")
                return redirect("admin:submissions_sellsubmission_change", submission.pk)
        context = {
            **self.admin_site.each_context(request),
            "title": f"Authenticate first: {self.what(submission)}",
            "opts": self.model._meta,
            "submission": submission,
            "steps": AUTHENTICATE_FIRST_STEPS,
            "typed": typed,
            "error": error,
        }
        return TemplateResponse(request, "admin/submissions/authenticate_first.html", context)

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


# ---------- The review queue and "Review a bag" (build E41) ----------


def _waiting(submission: SellSubmission) -> int | None:
    since = submission.submitted_at
    return None if since is None else int((timezone.now() - since).total_seconds() // 60)


def _reference_photos(submission: SellSubmission, limit: int = 6) -> list[Any]:
    """Photos of verified house pieces of the same design, to compare with hers."""
    from apps.intelligence.ml.selectors import reference_photos

    design_id = submission.confirmed_product_model_id or submission.claimed_product_model_id
    if design_id is None:
        return []
    return list(reference_photos().filter(piece__product_model_id=design_id)[:limit])


DECISIONS = (
    (AssessmentDecision.ACCEPT, "Accept: it passes the pre-check"),
    (AssessmentDecision.UNSURE, "Ask for more photos of the slots ticked below"),
    (AssessmentDecision.DECLINE, "Decline: we can't accept this bag"),
)


@admin.register(BagToReview)
class BagToReviewAdmin(ReadOnly, ModelAdmin):  # type: ignore[type-arg]
    """Bags waiting for a staff decision, oldest first (A1). Staff see the model's score
    here, and only here; sellers never do."""

    list_display = ("what", "seller_email", "state", "model_call", "waiting", "review_link")
    list_select_related = ("seller", "category", "claimed_brand", "claimed_product_model")
    list_filter = ("status",)
    search_fields = ("seller__email", "claimed_product_model__name", "claimed_brand__name")
    state = status_column("status", TONES["submission_status"], "Status")

    @admin.display(description="Bag")
    def what(self, submission: SellSubmission) -> str:
        return bag_name(submission)

    @admin.display(description="Seller", ordering="seller__email")
    def seller_email(self, submission: SellSubmission) -> str:
        return submission.seller.email

    def get_queryset(self, request: HttpRequest) -> Any:
        return (
            super()
            .get_queryset(request)
            .filter(
                Q(status__in=review.DECIDABLE)
                # Build E77: listed at a very low price; waiting for staff to check it.
                | Q(price_held_at__isnull=False, price_released_at__isnull=True)
            )
            .order_by(F("submitted_at").asc(nulls_last=True), "created_at")
        )

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_view_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return bool(request.user.has_perm("submissions.review_sellsubmission"))

    @admin.display(description="The model's call")
    def model_call(self, submission: SellSubmission) -> str:
        if price_hold.is_held(submission):
            return "Listed: price far below our range"
        model = review.latest_model_assessment(submission)
        if model is None:
            return "Not answered yet"
        score = f" · {model.score}" if model.score is not None else ""
        return f"{model.get_decision_display()}{score}"

    @admin.display(description="Waiting")
    def waiting(self, submission: SellSubmission) -> SafeString:
        minutes = _waiting(submission)
        if minutes is None:
            return format_html("{}", "—")
        late = minutes > review.STAFF_REVIEW_MINUTES
        text = f"{minutes} min" if minutes < 120 else f"{minutes // 60} h"
        if late:
            return format_html('<strong class="samwab-late">{} (late)</strong>', text)
        return format_html("{}", text)

    @admin.display(description="")
    def review_link(self, submission: SellSubmission) -> SafeString:
        url = reverse("admin:submissions_bagtoreview_review", args=[submission.pk])
        return format_html('<a class="text-link" href="{}">Review</a>', url)

    def get_urls(self) -> list[Any]:
        own = [
            path(
                "<uuid:pk>/review/",
                self.admin_site.admin_view(self.review_view),
                name="submissions_bagtoreview_review",
            )
        ]
        return own + super().get_urls()

    def review_view(self, request: HttpRequest, pk: Any) -> HttpResponse:
        """A2: her photos beside reference photos, the model's view, and the decision."""
        if not self.has_view_permission(request):
            raise PermissionDenied
        submission = (
            SellSubmission.objects.select_related(
                "seller",
                "category",
                "claimed_brand",
                "claimed_product_model",
                "confirmed_product_model__brand",
                "listing",
            )
            .filter(pk=pk)
            .first()
        )
        if submission is None:
            raise Http404
        model = review.latest_model_assessment(submission)
        # Build E77: the service's advice for staff, and the photos it says are missing
        # pre-ticked under "Photos to take again" (the ML engineer, 27 Dec 2026).
        advice = staff_advice.read(model.ml_run.response if model and model.ml_run else None)
        shot_codes = {slot.shot.code for slot in slots(submission)}
        default_grade = (model.suggested_grade if model else "") or submission.declared_condition
        error, typed = (
            "",
            {
                "decision": "",
                "note": "",
                "slots": [
                    code for code in (model.missing_slots if model else []) if code in shot_codes
                ],
                "grade": default_grade,
                "design": "",
            },
        )
        # Build E62: she typed a model that isn't in our list; staff choose the design.
        designs = (
            ProductModel.objects.filter(category=submission.category, is_active=True)
            .select_related("brand")
            .order_by("brand__name", "name")
            if submission.confirmed_product_model is None
            else ProductModel.objects.none()
        )
        if request.method == "POST" and request.POST.get("release_price") == "1":
            # Build E77: staff checked a very low price; the listing goes live.
            try:
                price_hold.release(submission, by=request.user)  # type: ignore[arg-type]
            except AppError as refused:
                error = refused.message
            else:
                self.message_user(request, f"{self.what(submission)} is live.")
                return redirect("admin:submissions_bagtoreview_changelist")
        elif request.method == "POST":
            typed = {
                "decision": request.POST.get("decision", ""),
                "note": request.POST.get("note", ""),
                "slots": request.POST.getlist("slots"),
                "grade": request.POST.get("grade", ""),
                "design": request.POST.get("design", ""),
            }
            design_pk = request.POST.get("design", "")
            chosen = designs.filter(pk=design_pk).first() if design_pk else None
            try:
                review.staff_decide(
                    submission,
                    decision=typed["decision"],  # type: ignore[arg-type]
                    by=request.user,  # type: ignore[arg-type]
                    note=typed["note"],  # type: ignore[arg-type]
                    slots_wanted=typed["slots"],  # type: ignore[arg-type]
                    grade=typed["grade"],  # type: ignore[arg-type]
                    design=chosen,
                )
            except AppError as refused:
                error = refused.message
            except ValueError:
                error = "Choose accept, more photos or decline."
            else:
                self.message_user(request, f"Decision saved for {self.what(submission)}.")
                return redirect("admin:submissions_bagtoreview_changelist")
        found = slots(submission)
        context = {
            **self.admin_site.each_context(request),
            "title": f"Review {self.what(submission)}",
            "opts": self.model._meta,
            "submission": submission,
            "decidable": submission.status in review.DECIDABLE,
            "price_held": price_hold.is_held(submission),
            "held_ask": (
                f"${cents_as_dollars(submission.listing.ask_minor)}" if submission.listing else ""
            ),
            "held_low": (
                f"${cents_as_dollars(submission.price_hold_low_minor)}"
                if submission.price_hold_low_minor
                else ""
            ),
            "model": model,
            "advice": advice,
            # Build E72: which bag the photos point to, and how the service decided.
            "identify": identify_view(submission),
            "history": submission.assessments.order_by("-created_at")[:10],
            "slots": [
                {
                    "shot": slot.shot,
                    "photo": slot.photo,
                    "url": _photo_url(slot.photo) if slot.photo else None,
                }
                for slot in found
            ],
            "references": [
                {"photo": media, "url": _photo_url(media)}
                for media in _reference_photos(submission)
            ],
            "decisions": DECISIONS,
            "grades": ConditionGrade.choices,
            "designs": designs,
            "typed": typed,
            "error": error,
            "waiting": _waiting(submission),
            "late_after": review.STAFF_REVIEW_MINUTES,
        }
        return TemplateResponse(request, "admin/submissions/review.html", context)


# The steps staff record on "Authenticate first" (build E55).
AUTHENTICATE_FIRST_STEPS = (
    ("require", "Require it: this bag must pass LegitApp before it is listed"),
    ("not_required", "Don't require it (our team's mark only)"),
    ("sent", "Sent to LegitApp (add the case ID)"),
    ("passed", "LegitApp passed it"),
    ("failed", "It didn't pass LegitApp (declines the bag)"),
)


@admin.register(AuthenticateFirstRule)
class AuthenticateFirstRuleAdmin(ModelAdmin):  # type: ignore[type-arg]
    """Designs authenticated before listing (build E55; the ML team's list). A change
    applies to bags whose design is confirmed afterwards."""

    list_display = ("product_model", "mode", "is_active", "note", "updated_at")
    list_filter = ("mode", "is_active")
    search_fields = ("product_model__name", "product_model__brand__name")
    autocomplete_fields = ("product_model",)
    fields = ("product_model", "mode", "is_active", "note")
    ordering = ("product_model__brand__name", "product_model__name")


@admin.register(SellEmail)
class SellEmailAdmin(ModelAdmin):  # type: ignore[type-arg]
    """Sell-flow emails (build E45), read only: who was told what, and when."""

    list_display = ("kind", "submission", "sent_at", "attempts", "last_error", "created_at")
    list_filter = ("kind",)
    ordering = ("-created_at",)
    readonly_fields = (
        "submission",
        "kind",
        "key",
        "sent_to",
        "sent_at",
        "attempts",
        "last_error",
        "created_at",
    )
    fields = readonly_fields

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

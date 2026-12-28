"""Seller prices in the admin (build E42).

"Seller prices" (Intake): every range worked out for an accepted bag. When there
were too few past sales, or the range looks wrong, a reviewer sets low, typical and
high in dollars; the computed range stays beside it. "Price rules" (Technical):
versioned like the originality thresholds, never edited once in force.
"""

from decimal import Decimal
from typing import Any

from django import forms
from django.contrib import admin, messages
from django.db import models
from django.db.models import Max, QuerySet
from django.http import HttpRequest
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

from apps.inventory.catalog.models import ComparableSale
from apps.platform.core.admin_badges import GOOD, WAITING, status_column
from apps.platform.core.admin_look import DecimalInput, ModelAdmin
from apps.platform.core.money import Money
from apps.shop.pricing import candidates, services
from apps.shop.pricing.exceptions import CandidateNotApprovableError
from apps.shop.pricing.models import (
    CandidateStatus,
    ComparableCandidate,
    PriceAdjustmentRules,
    PriceMethod,
    PriceRecommendation,
    RecommendationStatus,
)

# Why our past sales set the range instead of the price service (build E53).
_FLAG_WORDS = {
    "price_job_failed": "the price service failed, so past sales were used",
    "price_job_unreadable": "the price service's answer couldn't be read, so past sales were used",
    "price_job_late": "the price service didn't answer in time, so past sales were used",
    "price_job_no_range": "the price service had too little data, so past sales were used",
    "ebay_far_from_model": "eBay far from the service's model",
    # Build E77 (the ML engineer's wording, 27 Dec 2026).
    "ebay_condition_order": (
        "eBay prices adjusted so a worse condition never costs more than a better one"
    ),
}


def _day_time(at: Any) -> str:
    """ "17 Dec 2026, 14:07" in local time (no %-d: Windows has none)."""
    local = timezone.localtime(at)
    return f"{local.day} {local:%b %Y, %H:%M}"


def _about(market: dict[str, Any]) -> str:
    """ "(34 listings, fetched 2026-12-17)": how many eBay listings and when (build E53a)."""
    parts = []
    if "count" in market:
        parts.append(f"{market['count']} listings")
    if "fetched_at" in market:
        parts.append(f"fetched {market['fetched_at'][:10]}")
    return f" ({', '.join(parts)})" if parts else ""


def _dollars(minor: int | None) -> str:
    return "" if minor is None else str(Money(minor, "USD"))


class DollarField(forms.DecimalField):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(
            max_digits=9,
            decimal_places=2,
            min_value=Decimal("1"),
            required=False,
            widget=DecimalInput,
            **kwargs,
        )


class StaffPriceForm(forms.ModelForm):  # type: ignore[type-arg]
    low = DollarField(label="Low ($)")
    typical = DollarField(label="Typical ($)")
    high = DollarField(label="High ($)")

    class Meta:
        model = PriceRecommendation
        fields = ("staff_note",)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        found = self.instance
        current = found.range_minor() if found.pk else None
        if current:
            for name, minor in zip(("low", "typical", "high"), current, strict=True):
                self.fields[name].initial = Decimal(minor) / 100

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        values = [data.get(name) for name in ("low", "typical", "high")]
        if any(value is None for value in values):
            raise forms.ValidationError("Enter low, typical and high.")
        if not values[0] <= values[1] <= values[2]:  # type: ignore[operator]
            raise forms.ValidationError("Low must not be above typical, nor typical above high.")
        data["minor"] = [int((Decimal(str(value)) * 100).to_integral_value()) for value in values]
        return data


@admin.register(PriceRecommendation)
class PriceRecommendationAdmin(ModelAdmin):  # type: ignore[type-arg]
    form = StaffPriceForm
    list_display = ("bag", "state", "in_force", "set_by", "created_at")
    list_filter = ("status",)
    search_fields = ("submission__seller__email",)
    ordering = ("-created_at",)
    fields = (
        "bag",
        "state",
        "grade_shown",
        "source",
        "computed",
        "service_ranges",
        "adjustments_shown",
        "past_sales",
        "low",
        "typical",
        "high",
        "staff_note",
        "staff_by",
    )
    readonly_fields = (
        "bag",
        "state",
        "grade_shown",
        "source",
        "computed",
        "service_ranges",
        "adjustments_shown",
        "past_sales",
        "staff_by",
    )
    state = status_column(
        "status",
        {
            RecommendationStatus.OK: GOOD,
            RecommendationStatus.INSUFFICIENT_DATA: WAITING,
            RecommendationStatus.PRICES_DISAGREE: WAITING,
            RecommendationStatus.PENDING: WAITING,
        },
        "Range",
    )

    def get_queryset(self, request: HttpRequest) -> QuerySet[PriceRecommendation]:
        return (
            super()
            .get_queryset(request)
            .select_related(
                "submission__seller",
                "submission__confirmed_product_model__brand",
                "staff_user",
                "adjustment_rules",
            )
        )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    @admin.display(description="Bag")
    def bag(self, found: PriceRecommendation) -> str:
        from apps.inventory.submissions.review import design_name

        return f"{design_name(found.submission)} · {found.submission.seller.email}"

    @admin.display(description="Grade")
    def grade_shown(self, found: PriceRecommendation) -> str:
        from apps.inventory.catalog.enums import ConditionGrade

        return dict(ConditionGrade.choices).get(found.grade, "Not set")

    @admin.display(description="Range in force")
    def in_force(self, found: PriceRecommendation) -> str:
        current = found.range_minor()
        if current is None:
            return "Needs a price"
        return " – ".join(_dollars(minor) for minor in (current[0], current[2])) + (
            f" (typical {_dollars(current[1])})"
        )

    @admin.display(description="Set by")
    def set_by(self, found: PriceRecommendation) -> str:
        if found.staff_set:
            return "Staff"
        if found.status != RecommendationStatus.OK:
            return "—"
        return dict(PriceMethod.choices).get(found.method, f"Price service ({found.method})")

    @admin.display(description="Where the range came from")
    def source(self, found: PriceRecommendation) -> str:
        """Build E53: the price job, or our past sales (and why, if the job didn't answer)."""
        method = dict(PriceMethod.choices).get(found.method, found.method or "—")
        if found.status == RecommendationStatus.PENDING:
            return "Waiting for the price service (past sales take over after 3 minutes)."
        if found.status == RecommendationStatus.PRICES_DISAGREE:
            return "Price service: eBay and its model disagree by more than 35%. Set it below."
        flags = ", ".join(_FLAG_WORDS.get(flag, flag) for flag in found.flags)
        return f"{method}{f' · {flags}' if flags else ''}"

    @admin.display(description="Price service ranges (staff only)")
    def service_ranges(self, found: PriceRecommendation) -> str:
        lines = []
        market = found.market_asking or {}
        if market:
            lines.append(
                f"{market['label']}: {_dollars(market['low_minor'])} – "
                f"{_dollars(market['high_minor'])}" + _about(market)
            )
        model = found.model_range or {}
        if model:
            lines.append(
                f"Its model: {_dollars(model['low_minor'])} – {_dollars(model['high_minor'])}, "
                f"typical {_dollars(model['typical_minor'])}"
            )
        return " · ".join(lines) or "None"

    @admin.display(description="Worked out")
    def computed(self, found: PriceRecommendation) -> str:
        if found.status == RecommendationStatus.OK and found.method != PriceMethod.COMPARABLES:
            return (
                f"{_dollars(found.low_minor)} – {_dollars(found.high_minor)}, typical "
                f"{_dollars(found.typical_minor)} (price service)"
            )
        if found.status in (RecommendationStatus.PENDING, RecommendationStatus.PRICES_DISAGREE):
            return "—"
        if found.status != RecommendationStatus.OK:
            return f"Too few past sales ({len(found.comparable_sales)} found): set it below."
        how = "same grade" if found.same_grade_only else "all grades, adjusted to this grade"
        return (
            f"{_dollars(found.low_minor)} – {_dollars(found.high_minor)}, typical "
            f"{_dollars(found.typical_minor)} ({len(found.comparable_sales)} sales, {how}; "
            f"{found.adjustment_rules or 'no rules'})"
        )

    @admin.display(description="Adjustments")
    def adjustments_shown(self, found: PriceRecommendation) -> str:
        lines = [
            f"{line['label']} {'+' if line['direction'] == 'up' else '−'}"
            f"{_dollars(line['amount_minor'])}"
            for line in found.adjustments
        ]
        return ", ".join(lines) or "None"

    @admin.display(description="Past sales used (staff only)")
    def past_sales(self, found: PriceRecommendation) -> SafeString:
        sales = ComparableSale.objects.filter(pk__in=found.comparable_sales).order_by("-sold_on")
        rows = [
            format_html(
                "<li>{} · {} · {}</li>",
                sale.sold_on.isoformat(),
                sale.get_condition_grade_display() or "no grade",
                str(sale.price),
            )
            for sale in sales[:20]
        ]
        if not rows:
            return format_html("<p>{}</p>", "None")
        return format_html("<ul>{}</ul>", format_html_join("", "{}", ((row,) for row in rows)))

    @admin.display(description="Set by staff")
    def staff_by(self, found: PriceRecommendation) -> str:
        if not found.staff_set or found.staff_user is None:
            return "Not yet"
        when = _day_time(found.staff_set_at) if found.staff_set_at else ""
        return f"{found.staff_user.email} {when}".strip()

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: bool) -> None:
        low, typical, high = form.cleaned_data["minor"]
        services.staff_set(
            obj,
            low_minor=low,
            typical_minor=typical,
            high_minor=high,
            by=request.user,  # type: ignore[arg-type]
            note=form.cleaned_data.get("staff_note", ""),
        )


@admin.register(PriceAdjustmentRules)
class PriceAdjustmentRulesAdmin(ModelAdmin):  # type: ignore[type-arg]
    """How condition and what comes with the bag move the range. A version already in
    force can't be edited: add a new one with its own start time."""

    list_display = (
        "version",
        "effective_from",
        "window_days",
        "min_sales",
        "in_force",
        "created_by",
    )
    ordering = ("-version",)
    fields = (
        "effective_from",
        "grade_bps",
        "completeness_bps",
        "window_days",
        "min_sales",
        "round_to_minor",
        "note",
    )

    @admin.display(description="In force", boolean=True)
    def in_force(self, rules: PriceAdjustmentRules) -> bool:
        current = services.rules_in_force()
        return current is not None and current.pk == rules.pk

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        if obj is not None and obj.effective_from <= timezone.now():
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: bool) -> None:
        if not change:
            highest = PriceAdjustmentRules.objects.aggregate(top=Max("version"))["top"]
            obj.version = (highest or 0) + 1
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


# ---------- Build E52: the price job's candidates ----------


@admin.register(ComparableCandidate)
class ComparableCandidateAdmin(ModelAdmin):  # type: ignore[type-arg]
    """Money, "Price candidates (to approve)": sales the ML team's weekly price job
    found elsewhere. Approve one to make it a past sale (source: marketplace); reject
    the rest. Asking prices are shown for reference and never become past sales.
    Staff may place a candidate whose brand or design we didn't recognise."""

    list_display = (
        "found",
        "kind_shown",
        "grade_shown",
        "price_shown",
        "sold_on",
        "confidence",
        "status_shown",
        "source_link",
    )
    list_filter = ("status", "kind", "brand")
    search_fields = ("raw_title", "brand_slug", "product_model_slug", "source_listing_id")
    list_select_related = ("brand", "product_model")
    date_hierarchy = "sold_on"
    actions = ("approve_selected", "reject_selected")
    autocomplete_fields = ("brand", "product_model", "category")
    fields = (
        "kind",
        "status",
        "raw_title",
        "brand",
        "product_model",
        "category",
        "brand_slug",
        "product_model_slug",
        "category_slug",
        "condition_grade",
        "price_shown",
        "sold_on",
        "accessories",
        "match_confidence",
        "source",
        "source_url",
        "source_listing_id",
        "agent_version",
        "times_seen",
        "last_seen_at",
        "decided_by",
        "decided_at",
        "comparable_sale",
    )
    readonly_fields = tuple(
        name for name in fields if name not in ("brand", "product_model", "category")
    )

    def get_queryset(self, request: HttpRequest) -> QuerySet[ComparableCandidate]:
        return (
            super()
            .get_queryset(request)
            .order_by(
                # The queue first: what is still to decide, newest first.
                models.Case(
                    models.When(status=CandidateStatus.PENDING, then=0),
                    default=1,
                    output_field=models.IntegerField(),
                ),
                "-created_at",
            )
        )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> tuple[str, ...]:
        # Only a pending candidate can be placed (brand, design, category).
        if obj is not None and obj.status != CandidateStatus.PENDING:
            return self.fields
        return self.readonly_fields

    @admin.display(description="Sale")
    def found(self, obj: ComparableCandidate) -> str:
        if obj.product_model:
            return f"{obj.product_model.brand.name} {obj.product_model.name}"
        slugs = " / ".join(part for part in (obj.brand_slug, obj.product_model_slug) if part)
        return f"Not placed ({slugs or 'no design'}): {obj.raw_title}"[:120]

    @admin.display(description="Kind", ordering="kind")
    def kind_shown(self, obj: ComparableCandidate) -> str:
        return obj.get_kind_display()

    @admin.display(description="Grade", ordering="condition_grade")
    def grade_shown(self, obj: ComparableCandidate) -> str:
        return obj.condition_grade.replace("_", " ").capitalize() or "—"

    @admin.display(description="Price", ordering="price_minor")
    def price_shown(self, obj: ComparableCandidate) -> str:
        return _dollars(obj.price_minor)

    @admin.display(description="Match", ordering="match_confidence")
    def confidence(self, obj: ComparableCandidate) -> str:
        return "—" if obj.match_confidence is None else f"{obj.match_confidence:.0%}"

    status_shown = status_column(
        "status",
        {CandidateStatus.PENDING: WAITING, CandidateStatus.APPROVED: GOOD},
        "Status",
    )

    @admin.display(description="Listing")
    def source_link(self, obj: ComparableCandidate) -> SafeString | str:
        if not obj.source_url:
            return "—"
        return format_html(
            '<a href="{}" target="_blank" rel="noopener noreferrer">Open</a>', obj.source_url
        )

    def _decide(
        self, request: HttpRequest, queryset: QuerySet[ComparableCandidate], how: str
    ) -> None:
        done, refused = 0, []
        for found in queryset:
            try:
                if how == "approve":
                    candidates.approve(found, by=request.user)  # type: ignore[arg-type]
                else:
                    candidates.reject(found, by=request.user)  # type: ignore[arg-type]
                done += 1
            except CandidateNotApprovableError as error:
                refused.append(f"{found}: {error.message}")
        word = "approved as a past sale" if how == "approve" else "rejected"
        if done:
            self.message_user(request, f"{done} {word}.", messages.SUCCESS)
        if refused:
            self.message_user(
                request,
                f"{len(refused)} not {'approved' if how == 'approve' else 'rejected'}: "
                + "; ".join(refused),
                messages.WARNING,
            )

    @admin.action(description="Approve: make past sales", permissions=("change",))
    def approve_selected(
        self, request: HttpRequest, queryset: QuerySet[ComparableCandidate]
    ) -> None:
        self._decide(request, queryset, "approve")

    @admin.action(description="Reject", permissions=("change",))
    def reject_selected(
        self, request: HttpRequest, queryset: QuerySet[ComparableCandidate]
    ) -> None:
        self._decide(request, queryset, "reject")

"""Seller prices in the admin (build E42).

"Seller prices" (Intake): every range worked out for an accepted bag. When there
were too few past sales, or the range looks wrong, a reviewer sets low, typical and
high in dollars; the computed range stays beside it. "Price rules" (Technical):
versioned like the originality thresholds, never edited once in force.
"""

from decimal import Decimal
from typing import Any

from django import forms
from django.contrib import admin
from django.db.models import Max, QuerySet
from django.http import HttpRequest
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

from apps.inventory.catalog.models import ComparableSale
from apps.platform.core.admin_badges import GOOD, WAITING, status_column
from apps.platform.core.admin_look import DecimalInput, ModelAdmin
from apps.platform.core.money import Money
from apps.shop.pricing import services
from apps.shop.pricing.models import (
    PriceAdjustmentRules,
    PriceRecommendation,
    RecommendationStatus,
)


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
        "computed",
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
        "computed",
        "adjustments_shown",
        "past_sales",
        "staff_by",
    )
    state = status_column(
        "status",
        {RecommendationStatus.OK: GOOD, RecommendationStatus.INSUFFICIENT_DATA: WAITING},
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
        return "Past sales" if found.status == RecommendationStatus.OK else "—"

    @admin.display(description="Worked out from past sales")
    def computed(self, found: PriceRecommendation) -> str:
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
        when = (
            timezone.localtime(found.staff_set_at).strftime("%-d %b %Y, %H:%M")
            if found.staff_set_at
            else ""
        )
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

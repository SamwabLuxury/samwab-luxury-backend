"""Price ranges for accepted bags (ML handoff: ``price_recommendations`` and
``price_adjustment_rules``; build E42).

At launch the range comes from past sales of the same design (``comparables_v1``)
plus a versioned table of adjustments for condition and what comes with the bag.
A learned price model can be a later ``method``. Staff can always set the range
themselves; that is kept beside the computed one, never over it.
"""

from django.core.exceptions import ValidationError
from django.db import models

from apps.platform.core.models import BaseModel
from apps.platform.core.money import DEFAULT_CURRENCY, Money


class PriceAdjustmentRules(BaseModel):
    """One version of the adjustment table. Never edited once in force: a change is a
    new version with its own start time (like the originality thresholds)."""

    version = models.PositiveIntegerField(unique=True, editable=False)
    effective_from = models.DateTimeField(help_text="In force from this moment.")
    grade_bps = models.JSONField(
        help_text='Basis points per grade against Excellent (0), such as {"new": 1500, '
        '"excellent": 0, "good": -1200}. 100 basis points = 1%. Used to compare sales '
        "of another grade."
    )
    completeness_bps = models.JSONField(
        default=dict,
        blank=True,
        help_text="Basis points added for each thing that comes with the bag, "
        'such as {"box": 300}.',
    )
    window_days = models.PositiveIntegerField(
        default=365, help_text="Use past sales from this many days back."
    )
    min_sales = models.PositiveIntegerField(
        default=3, help_text="Fewer past sales than this: a specialist sets the price."
    )
    round_to_minor = models.PositiveIntegerField(
        default=5000, help_text="Round the range to this many cents (5000 = $50)."
    )
    note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    class Meta:
        db_table = "price_adjustment_rules"
        ordering = ("-version",)
        verbose_name = "price adjustment rules"
        verbose_name_plural = "price adjustment rules"
        constraints = (
            models.CheckConstraint(
                condition=models.Q(min_sales__gte=1)
                & models.Q(window_days__gte=1)
                & models.Q(round_to_minor__gte=1),
                name="price_adjustment_rules_sensible",
            ),
        )

    def __str__(self) -> str:
        return f"Price rules v{self.version}"

    def clean(self) -> None:
        from apps.inventory.catalog.enums import ConditionGrade
        from apps.inventory.submissions.enums import Completeness

        errors: dict[str, str] = {}
        grades = self.grade_bps if isinstance(self.grade_bps, dict) else None
        if grades is None or set(grades) != set(ConditionGrade.values):
            errors["grade_bps"] = "Give a number for each grade: " + ", ".join(
                ConditionGrade.values
            )
        elif not all(isinstance(v, int) and -9000 <= v <= 9000 for v in grades.values()):
            errors["grade_bps"] = "Each grade needs a whole number from -9000 to 9000."
        items = self.completeness_bps if isinstance(self.completeness_bps, dict) else None
        if items is None or not set(items) <= set(Completeness.values):
            errors["completeness_bps"] = "Only these items: " + ", ".join(Completeness.values)
        elif not all(isinstance(v, int) and -5000 <= v <= 5000 for v in items.values()):
            errors["completeness_bps"] = "Each item needs a whole number from -5000 to 5000."
        if errors:
            raise ValidationError(errors)


class RecommendationStatus(models.TextChoices):
    OK = "ok", "Range ready"
    INSUFFICIENT_DATA = "insufficient_data", "Too few sales: specialist"
    # Build E53: waiting for the price job's answer (a few minutes at most).
    PENDING = "pending", "Waiting for the price service"
    # Build E53: eBay asking prices and the service's model disagree by more than 35%.
    PRICES_DISAGREE = "prices_disagree", "Prices disagree: specialist"


class PriceMethod(models.TextChoices):
    """Where a range came from. The service may name others; they are kept as sent."""

    COMPARABLES = "comparables_v1", "Our past sales"
    EBAY_ASKING = "ebay_asking_v1", "eBay asking prices now"


class PriceRecommendation(BaseModel):
    """The range for one accepted bag. A new check makes a new row; the newest counts."""

    submission = models.ForeignKey(
        "submissions.SellSubmission", on_delete=models.CASCADE, related_name="price_recommendations"
    )
    method = models.CharField(max_length=40, default="comparables_v1")
    model_version = models.CharField(max_length=80, blank=True)
    adjustment_rules = models.ForeignKey(
        PriceAdjustmentRules, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=20, choices=RecommendationStatus.choices)
    grade = models.CharField(max_length=20, blank=True)
    same_grade_only = models.BooleanField(
        default=True, help_text="Off: sales of other grades were adjusted to this grade."
    )
    low_minor = models.PositiveBigIntegerField(null=True, blank=True)
    typical_minor = models.PositiveBigIntegerField(null=True, blank=True)
    high_minor = models.PositiveBigIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=3, default=DEFAULT_CURRENCY, editable=False)
    comparable_sales = models.JSONField(default=list, blank=True, help_text="Past sale ids used.")
    adjustments = models.JSONField(
        default=list, blank=True, help_text="{code, label, direction, amount_minor} lines."
    )
    staff_low_minor = models.PositiveBigIntegerField(null=True, blank=True)
    staff_typical_minor = models.PositiveBigIntegerField(null=True, blank=True)
    staff_high_minor = models.PositiveBigIntegerField(null=True, blank=True)
    staff_user = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    staff_note = models.TextField(blank=True)
    staff_set_at = models.DateTimeField(null=True, blank=True)
    # ---------- the price job (build E53) ----------
    ml_run = models.ForeignKey(
        "ml.MlRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="price_recommendations",
        help_text="The price job asked for this range, if any.",
    )
    market_asking = models.JSONField(
        default=dict,
        blank=True,
        help_text="eBay's asking-price range as the service sent it: {low_minor, high_minor, "
        "label}. Asking prices, never sales: never a past sale.",
    )
    model_range = models.JSONField(
        default=dict,
        blank=True,
        help_text="The service's own model range, for comparison: {low_minor, typical_minor, "
        "high_minor}.",
    )
    flags = models.JSONField(
        default=list,
        blank=True,
        help_text='Notes such as "ebay_far_from_model", or why we used past sales instead.',
    )

    class Meta:
        db_table = "price_recommendations"
        ordering = ("-created_at",)
        verbose_name = "seller price"
        constraints = (
            models.CheckConstraint(
                condition=models.Q(status__in=RecommendationStatus.values),
                name="price_recommendations_status_is_known",
            ),
            models.CheckConstraint(
                condition=models.Q(currency=DEFAULT_CURRENCY), name="price_recommendations_in_usd"
            ),
            models.CheckConstraint(
                condition=~models.Q(status=RecommendationStatus.OK)
                | (
                    models.Q(low_minor__gt=0)
                    & models.Q(typical_minor__gte=models.F("low_minor"))
                    & models.Q(high_minor__gte=models.F("typical_minor"))
                ),
                name="price_recommendations_range_in_order",
            ),
            models.CheckConstraint(
                condition=models.Q(staff_typical_minor__isnull=True)
                | (
                    models.Q(staff_low_minor__gt=0)
                    & models.Q(staff_typical_minor__gte=models.F("staff_low_minor"))
                    & models.Q(staff_high_minor__gte=models.F("staff_typical_minor"))
                    & models.Q(staff_user__isnull=False)
                ),
                name="price_recommendations_staff_range_in_order",
            ),
        )

    def __str__(self) -> str:
        return f"Price for {self.submission}"

    @property
    def staff_set(self) -> bool:
        return self.staff_typical_minor is not None

    def range_minor(self) -> tuple[int, int, int] | None:
        """The range in force: staff's if set, else the computed one, else none."""
        if self.staff_set:
            return (self.staff_low_minor, self.staff_typical_minor, self.staff_high_minor)  # type: ignore[return-value]
        if self.status == RecommendationStatus.OK:
            return (self.low_minor, self.typical_minor, self.high_minor)  # type: ignore[return-value]
        return None

    def money(self, minor: int) -> Money:
        return Money(minor, self.currency)


class CandidateKind(models.TextChoices):
    """What a candidate's price is (the ML guide, section 10)."""

    SOLD = "sold", "Sold price"
    ASKING = "asking", "Asking price"


class CandidateStatus(models.TextChoices):
    PENDING = "pending", "To decide"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"


class ComparableCandidate(BaseModel):
    """A sale the ML team's weekly price job found elsewhere (build E52), waiting for
    staff before it becomes a past sale (``ComparableSale``). Asking prices are kept
    apart and never become past sales. One row per ``source_listing_id``: the same
    sale seen again later updates a pending row and leaves a decided one alone.

    The brand, design and category are matched from the job's slugs; a slug we don't
    know leaves them empty for staff to choose, and the slugs stay as they came.
    """

    kind = models.CharField(max_length=10, choices=CandidateKind.choices)
    status = models.CharField(
        max_length=10, choices=CandidateStatus.choices, default=CandidateStatus.PENDING
    )
    source_listing_id = models.CharField(max_length=200, unique=True)
    brand_slug = models.CharField(max_length=80, blank=True)
    product_model_slug = models.CharField(max_length=120, blank=True)
    category_slug = models.CharField(max_length=80, blank=True)
    brand = models.ForeignKey(
        "catalog.Brand", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    product_model = models.ForeignKey(
        "catalog.ProductModel",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="design",
    )
    category = models.ForeignKey(
        "catalog.Category", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    condition_grade = models.CharField(max_length=20, blank=True)
    price_minor = models.PositiveBigIntegerField(help_text="US cents.")
    currency = models.CharField(max_length=3, default=DEFAULT_CURRENCY, editable=False)
    sold_on = models.DateField(help_text="For an asking price: the day it was seen.")
    source = models.CharField(max_length=40, default="marketplace")
    source_url = models.URLField(max_length=2000, blank=True)
    accessories = models.JSONField(default=list, blank=True)
    match_confidence = models.FloatField(null=True, blank=True)
    raw_title = models.CharField(max_length=500, blank=True)
    agent_version = models.CharField(max_length=80, blank=True)
    times_seen = models.PositiveIntegerField(default=1)
    last_seen_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    comparable_sale = models.OneToOneField(
        "catalog.ComparableSale",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="candidate",
    )

    class Meta:
        db_table = "comparable_candidates"
        ordering = ("-created_at",)
        verbose_name = "price candidate"
        indexes = (models.Index(fields=("status", "-created_at"), name="candidates_queue_idx"),)
        constraints = (
            models.CheckConstraint(
                condition=models.Q(kind__in=CandidateKind.values), name="candidates_kind_known"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=CandidateStatus.values),
                name="candidates_status_known",
            ),
            models.CheckConstraint(
                condition=models.Q(price_minor__gt=0), name="candidates_price_above_0"
            ),
            # An asking price is never a past sale.
            models.CheckConstraint(
                condition=~models.Q(kind=CandidateKind.ASKING, status=CandidateStatus.APPROVED),
                name="candidates_asking_never_approved",
            ),
        )

    def __str__(self) -> str:
        what = " ".join(part for part in (self.brand_slug, self.product_model_slug) if part)
        return f"{what or 'Unplaced'} at {Money(self.price_minor, self.currency)}"

    @property
    def price(self) -> Money:
        return Money(self.price_minor, self.currency)

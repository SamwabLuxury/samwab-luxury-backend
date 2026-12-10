"""Working out a bag's price range (ML handoff step 5; build E42).

``comparables_v1``, run when a bag is accepted (by staff, or by the model outside
shadow mode):

1. The grade: what staff confirmed when accepting, else the model's suggestion,
   else what the seller declared.
2. Past sales of the confirmed design from the last ``window_days`` days. If at
   least ``min_sales`` were at the same grade, only those count. Otherwise sales
   of every grade count, each moved to her grade with ``grade_bps``. Still fewer
   than ``min_sales``: no range, a specialist sets it (``insufficient_data``).
3. Low, typical and high are the lower quartile, the median and the upper
   quartile of those prices.
4. Each thing that comes with the bag moves all three by its ``completeness_bps``.
5. Rounded to ``round_to_minor`` (low down, high up, typical to nearest).

Where a past sale was found (its link) is staff research and never shown.
"""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.inventory.catalog.enums import ConditionGrade
from apps.inventory.catalog.models import ComparableSale
from apps.inventory.submissions.enums import Completeness
from apps.inventory.submissions.models import SellSubmission
from apps.platform.audit import services as audit
from apps.platform.core.money import DEFAULT_CURRENCY, Money
from apps.shop.pricing.models import (
    PriceAdjustmentRules,
    PriceRecommendation,
    RecommendationStatus,
)
from apps.users.accounts.models import User

METHOD = "comparables_v1"
BPS = Decimal(10_000)


def rules_in_force() -> PriceAdjustmentRules | None:
    return (
        PriceAdjustmentRules.objects.filter(effective_from__lte=timezone.now())
        .order_by("-version")
        .first()
    )


def grade_for(submission: SellSubmission) -> str:
    from apps.inventory.submissions.review import latest_assessment

    latest = latest_assessment(submission)
    for grade in ((latest.suggested_grade if latest else ""), submission.declared_condition):
        if grade in ConditionGrade.values:
            return grade
    return ""


def quantile(prices: list[Decimal], share: Decimal) -> Decimal:
    """Linear interpolation between the two nearest prices (sorted ascending)."""
    position = share * (len(prices) - 1)
    below = int(position)
    above = min(below + 1, len(prices) - 1)
    return prices[below] + (prices[above] - prices[below]) * (position - below)


def _round(value: Decimal, step: int, how: str) -> int:
    units = value / step
    if how == "down":
        whole = units.to_integral_value(rounding="ROUND_FLOOR")
    elif how == "up":
        whole = units.to_integral_value(rounding="ROUND_CEILING")
    else:
        whole = units.to_integral_value(rounding=ROUND_HALF_UP)
    return max(int(whole) * step, step)


def _sales(submission: SellSubmission, rules: PriceAdjustmentRules) -> list[ComparableSale]:
    since = timezone.localdate() - timedelta(days=rules.window_days)
    return list(
        ComparableSale.objects.filter(
            product_model_id=submission.confirmed_product_model_id, sold_on__gte=since
        )
        .exclude(condition_grade="")
        .order_by("-sold_on", "-id")
    )


def compute(submission: SellSubmission, rules: PriceAdjustmentRules | None) -> dict[str, Any]:
    """The fields of a new recommendation, without saving it."""
    grade = grade_for(submission)
    body: dict[str, Any] = {
        "method": METHOD,
        "adjustment_rules": rules,
        "status": RecommendationStatus.INSUFFICIENT_DATA,
        "grade": grade,
        "same_grade_only": True,
        "comparable_sales": [],
        "adjustments": [],
    }
    if rules is None or not grade or submission.confirmed_product_model_id is None:
        return body
    sales = _sales(submission, rules)
    same = [sale for sale in sales if sale.condition_grade == grade]
    grade_bps = {key: Decimal(value) for key, value in rules.grade_bps.items()}
    if len(same) >= rules.min_sales:
        used, prices = same, [Decimal(sale.price_minor) for sale in same]
    else:
        used = [sale for sale in sales if sale.condition_grade in grade_bps]
        prices = [
            Decimal(sale.price_minor)
            * (BPS + grade_bps[grade])
            / (BPS + grade_bps[sale.condition_grade])
            for sale in used
        ]
        body["same_grade_only"] = False
    body["comparable_sales"] = [str(sale.pk) for sale in used]
    if len(used) < rules.min_sales:
        return body
    prices.sort()
    low, typical, high = (quantile(prices, Decimal(s)) for s in ("0.25", "0.5", "0.75"))
    lines = []
    total_bps = Decimal(0)
    labels = dict(Completeness.choices)
    for item in submission.completeness:
        bps = rules.completeness_bps.get(item, 0)
        if not bps:
            continue
        total_bps += bps
        lines.append(
            {
                "code": item,
                "label": f"{labels.get(item, item)} included",
                "direction": "up" if bps > 0 else "down",
                "amount_minor": int((typical * Decimal(abs(bps)) / BPS).to_integral_value()),
            }
        )
    factor = (BPS + total_bps) / BPS
    step = rules.round_to_minor
    low_minor = _round(low * factor, step, "down")
    typical_minor = max(_round(typical * factor, step, "nearest"), low_minor)
    high_minor = max(_round(high * factor, step, "up"), typical_minor)
    body.update(
        status=RecommendationStatus.OK,
        low_minor=low_minor,
        typical_minor=typical_minor,
        high_minor=high_minor,
        adjustments=lines,
    )
    return body


def recommend(submission: SellSubmission) -> PriceRecommendation:
    """A new range for an accepted bag (inside the caller's transaction)."""
    found = PriceRecommendation.objects.create(
        submission=submission, **compute(submission, rules_in_force())
    )
    audit.record(
        "price_recommended",
        found,
        by=None,
        changes={"status": found.status, "typical_minor": found.typical_minor},
    )
    return found


def latest(submission: SellSubmission) -> PriceRecommendation | None:
    return submission.price_recommendations.order_by("-created_at").first()


@transaction.atomic
def staff_set(
    recommendation: PriceRecommendation,
    *,
    low_minor: int,
    typical_minor: int,
    high_minor: int,
    by: User,
    note: str = "",
) -> PriceRecommendation:
    if not 0 < low_minor <= typical_minor <= high_minor:
        raise ValueError("The range must be low ≤ typical ≤ high, above zero.")
    found = PriceRecommendation.objects.select_for_update().get(pk=recommendation.pk)
    before = found.range_minor()
    found.staff_low_minor, found.staff_typical_minor, found.staff_high_minor = (
        low_minor,
        typical_minor,
        high_minor,
    )
    found.staff_user = by
    found.staff_note = note.strip()[:2000]
    found.staff_set_at = timezone.now()
    found.save()
    if before is None:  # she was waiting for a specialist: tell her (build E45)
        from apps.inventory.submissions import emails

        emails.queue(found.submission, "price_ready", str(found.pk))
    audit.record(
        "price_set_by_staff",
        found,
        by=by,
        changes={
            "before": list(before) if before else None,
            "after": [low_minor, typical_minor, high_minor],
        },
    )
    return found


def _money(minor: int) -> Money:
    return Money(minor, DEFAULT_CURRENCY)


def seller_price(submission: SellSubmission) -> dict[str, Any] | None:
    """The price screen's data (S11), or ``None`` before the bag is accepted.

    Never the past sales themselves or the adjustment amounts: the range, a short
    story and which things moved it up or down."""
    from apps.inventory.submissions.enums import SubmissionStatus

    if submission.status not in (SubmissionStatus.ACCEPTED, SubmissionStatus.LISTED):
        return None
    found = latest(submission)
    if found is None:
        return None
    in_force = found.range_minor()
    if in_force is None:
        return {
            "status": "specialist",
            "set_by": None,
            "low": None,
            "typical": None,
            "high": None,
            "message": "There aren't enough recent sales of this bag for us to suggest a "
            "price. A pricing specialist will set your range; we'll show it here.",
            "reasons": [],
        }
    low, typical, high = in_force
    from apps.inventory.submissions.review import design_name

    name = design_name(submission)
    grade = dict(ConditionGrade.choices).get(found.grade, found.grade)
    if found.staff_set:
        message = f"Our pricing specialist set this range for your {name}."
        reasons: list[dict[str, str]] = []
    else:
        count = len(found.comparable_sales)
        days = found.adjustment_rules.window_days if found.adjustment_rules else 365
        months = round(days / 30.4)
        sales = f"{count} sale{'s' if count != 1 else ''}"
        if found.same_grade_only:
            message = (
                f"Based on {sales} of the {name} in {grade} condition over the last "
                f"{months} months."
            )
        else:
            message = (
                f"Based on {sales} of the {name} over the last {months} months, "
                f"adjusted to {grade} condition."
            )
        reasons = [
            {"code": line["code"], "label": line["label"], "direction": line["direction"]}
            for line in found.adjustments
        ]
    return {
        "status": "ready",
        "set_by": "specialist" if found.staff_set else "recent_sales",
        "low": _money(low),
        "typical": _money(typical),
        "high": _money(high),
        "message": message,
        "reasons": reasons,
    }


def payout_preview(price_minor: int) -> dict[str, Any]:
    """Samwab's fee and what the seller receives at that asking price (S11, S14)."""
    fee_bps: int = settings.CONSIGNMENT_FEE_BPS
    fee = (Decimal(price_minor) * fee_bps / BPS).to_integral_value(rounding=ROUND_HALF_UP)
    return {
        "price": _money(price_minor),
        "fee_bps": fee_bps,
        "fee": _money(int(fee)),
        "you_receive": _money(price_minor - int(fee)),
    }

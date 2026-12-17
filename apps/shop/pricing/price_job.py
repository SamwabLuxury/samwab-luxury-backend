"""An accepted bag's price range from the photo service's price job (build E53).

The ML team (17 Dec 2026): the job's low / typical / high come from what sellers on
eBay are asking now for the same model, grade and material (``ebay_asking_v1``), or
from her own model when eBay has too few listings. When eBay and her model disagree
by more than 35% she sets ``specialist_check`` and a pricing specialist sets the range,
as with too few sales. eBay's range comes with its own label and is shown with it:
asking prices, never "sold for", and never stored as a past sale.

How it runs:

1. When staff (or the model) accept a bag, ``ask`` saves a ``pending`` range and
   sends the job. The seller sees "working out your price" and no email yet.
2. ``take`` reads the answer (the webhook) into that same row: the ``price`` object of
   the result, used only when its ``status`` is ``ok`` (the ML team, 17 Dec, with a
   real sample; build E53a).
3. If the job failed, it had no range (``insufficient_data``), its answer can't be
   read, or nothing came within ``PRICE_WAIT``, the range is worked out from our past
   sales as before (``comparables_v1``), with a flag saying why.
4. Either way, once the range is settled the seller gets the "passed our check" email,
   with her range when there is one. A staff-set range still wins over all of this.
"""

from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.intelligence.ml import client
from apps.intelligence.ml import services as ml
from apps.intelligence.ml.enums import RunStatus, RunStep
from apps.intelligence.ml.models import MlRun
from apps.inventory.submissions.models import SellSubmission
from apps.platform.audit import services as audit
from apps.platform.core.jobs import Counts
from apps.platform.core.money import DEFAULT_CURRENCY
from apps.shop.pricing.models import PriceRecommendation, RecommendationStatus

# The service may be asleep (about a minute to wake), then works for seconds.
PRICE_WAIT = timedelta(minutes=3)
# The largest price we take from the job: $1,000,000 (as the seller's own price).
MAX_MINOR = 100_000_000

# Flags for why our past sales set the range instead (shown to staff only).
JOB_FAILED = "price_job_failed"
JOB_UNREADABLE = "price_job_unreadable"
JOB_NO_RANGE = "price_job_no_range"
JOB_LATE = "price_job_late"


def wanted(submission: SellSubmission, grade: str) -> bool:
    """Whether to ask the service: switched on, linked, and the bag's design and grade known."""
    return bool(
        settings.ML_PRICE_JOBS
        and client.is_configured()
        and submission.confirmed_product_model_id
        and grade
    )


def _images(submission: SellSubmission) -> list[dict[str, Any]]:
    """Her current public photos only (never the serial code, receipt or card slots)."""
    from apps.inventory.submissions.selectors import slots
    from apps.inventory.submissions.services import _image

    return [
        _image(slot.photo)
        for slot in slots(submission)
        if slot.photo is not None and slot.shot.is_public
    ]


def _context(submission: SellSubmission, grade: str) -> dict[str, Any]:
    from apps.inventory.submissions.services import _context as job_context

    context = job_context(submission)
    context.pop("serial_code", None)  # pricing never needs it
    context["condition_grade"] = grade
    # Build E53a (the ML team): she reads the material from the title when it is empty.
    context["listing_title"] = _listing_title(submission)
    return context


def _listing_title(submission: SellSubmission) -> str:
    from apps.inventory.submissions.going_live import listing_title

    design = submission.confirmed_product_model
    brand = design.brand.name if design is not None else ""
    title = listing_title(submission)
    return f"{brand} {title}".strip() if brand and not title.startswith(brand) else title


def ask(submission: SellSubmission, grade: str) -> PriceRecommendation:
    """Save a pending range and send the price job (inside the caller's transaction)."""
    run = ml.start_run(
        submission,
        RunStep.PRICE,
        images=_images(submission),
        context=_context(submission, grade),
    )
    return PriceRecommendation.objects.create(
        submission=submission,
        method="",
        status=RecommendationStatus.PENDING,
        grade=grade,
        ml_run=run,
    )


def take(run: MlRun) -> None:
    """The price job answered (inside the ML app's transaction). Late answers change nothing."""
    found = (
        PriceRecommendation.objects.select_for_update()
        .filter(ml_run=run, status=RecommendationStatus.PENDING)
        .first()
    )
    if found is None:
        return
    if run.status != RunStatus.DONE:
        _from_past_sales(found, JOB_FAILED)
        return
    answer = read(run.response or {})
    if isinstance(answer, str):
        _from_past_sales(found, answer)
        return
    for field, value in answer.items():
        setattr(found, field, value)
    found.model_version = _version(run)
    found.save()
    _settled(found)


def settle_late(until: float) -> Counts:
    """The 5-minute job: past-sales ranges for bags the price job left waiting."""
    import time

    counts: Counts = {"settled": 0, "left": 0}
    late = list(
        PriceRecommendation.objects.filter(
            status=RecommendationStatus.PENDING, created_at__lte=timezone.now() - PRICE_WAIT
        )
        .order_by("created_at")
        .values_list("pk", flat=True)[:200]
    )
    for index, pk in enumerate(late):
        if time.monotonic() >= until:
            counts["left"] = len(late) - index
            break
        with transaction.atomic():
            found = (
                PriceRecommendation.objects.select_for_update()
                .filter(pk=pk, status=RecommendationStatus.PENDING)
                .first()
            )
            if found is not None:
                _from_past_sales(found, JOB_LATE)
                counts["settled"] += 1
    return counts


def read(result: dict[str, Any]) -> dict[str, Any] | str:
    """The fields of a range from the job's answer, or why our past sales should set it.

    The ML team's shape (17 Dec 2026, build E53a): everything under ``"price"``; a range
    only when ``price.status`` is ``"ok"``; ``"insufficient_data"`` has no range
    (``JOB_NO_RANGE``: our past sales then); with ``specialist_check`` the range is her
    model's and eBay is only in ``market_asking``. Fields may be missing when empty.
    Prices are whole US cents. Returns a flag instead of fields when past sales should
    set the range. Never raises.
    """
    body = result.get("price")
    if not isinstance(body, dict):
        return JOB_UNREADABLE
    if str(body.get("currency") or DEFAULT_CURRENCY).upper() != DEFAULT_CURRENCY:
        return JOB_UNREADABLE
    fields: dict[str, Any] = {
        "method": str(body.get("method") or "")[:40],
        "market_asking": _market(body.get("market_asking")),
        "model_range": _range_or_empty(body.get("model_range")),
        "flags": [str(flag)[:60] for flag in body.get("flags") or [] if isinstance(flag, str)][:10],
        "comparable_sales": [],
        "adjustments": [],
        "same_grade_only": True,
        "adjustment_rules": None,
    }
    if body.get("specialist_check") is True:
        if not fields["model_range"]:  # her low / typical / high are her model's here
            fields["model_range"] = _range_or_empty(body)
        return {
            **fields,
            "status": RecommendationStatus.PRICES_DISAGREE,
            "low_minor": None,
            "typical_minor": None,
            "high_minor": None,
        }
    if body.get("status") == "insufficient_data":
        return JOB_NO_RANGE
    found = _range(body)
    if body.get("status") != "ok" or found is None or not fields["method"]:
        return JOB_UNREADABLE
    low, typical, high = found
    return {
        **fields,
        "status": RecommendationStatus.OK,
        "low_minor": low,
        "typical_minor": typical,
        "high_minor": high,
    }


def _cents(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 < value <= MAX_MINOR else None


def _range(body: Any) -> tuple[int, int, int] | None:
    if not isinstance(body, dict):
        return None
    low, typical, high = (_cents(body.get(f"{name}_minor")) for name in ("low", "typical", "high"))
    if low is None or typical is None or high is None or not low <= typical <= high:
        return None
    return low, typical, high


def _range_or_empty(body: Any) -> dict[str, int]:
    found = _range(body)
    if found is None:
        return {}
    return dict(zip(("low_minor", "typical_minor", "high_minor"), found, strict=True))


def _market(body: Any) -> dict[str, Any]:
    """eBay's asking range with the service's label; empty if either is missing.

    Keeps ``count`` (listings matched), ``typical_minor``, ``condition``, ``source`` and
    ``fetched_at`` when sent (build E53a)."""
    if not isinstance(body, dict):
        return {}
    low, high = _cents(body.get("low_minor")), _cents(body.get("high_minor"))
    label = str(body.get("label") or "").strip()[:120]
    if low is None or high is None or low > high or not label:
        return {}
    market: dict[str, Any] = {"low_minor": low, "high_minor": high, "label": label}
    count = body.get("count")
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
        market["count"] = count
    typical = _cents(body.get("typical_minor"))
    if typical is not None and low <= typical <= high:
        market["typical_minor"] = typical
    for name in ("condition", "source", "fetched_at"):
        if isinstance(body.get(name), str) and body[name].strip():
            market[name] = body[name].strip()[:40]
    return market


def _version(run: MlRun) -> str:
    versions = run.model_versions if isinstance(run.model_versions, dict) else {}
    named = versions.get("price") or next(iter(versions.values()), "")
    return str(named)[:80] if isinstance(named, str) else ""


def _from_past_sales(found: PriceRecommendation, why: str) -> None:
    from apps.shop.pricing.services import compute, rules_in_force

    body = compute(found.submission, rules_in_force())
    body.pop("grade", None)  # keep the grade the job was asked about
    for field, value in body.items():
        setattr(found, field, value)
    found.flags = [*found.flags, why]
    found.save()
    _settled(found)


def _settled(found: PriceRecommendation) -> None:
    audit.record(
        "price_recommended",
        found,
        by=None,
        changes={
            "status": found.status,
            "method": found.method,
            "typical_minor": found.typical_minor,
        },
    )
    from apps.inventory.submissions import review

    review.tell_accepted(found.submission)

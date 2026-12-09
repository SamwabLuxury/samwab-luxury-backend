"""Turning an originality result into a recorded assessment (build E41).

Django decides, not the photo service: the score is placed against the
threshold set in force (accept at or above ``accept_at``, decline below
``decline_below``, staff review between). The service's own "unsure" (not
enough evidence) asks the seller for photos. In shadow mode the result is
recorded but staff decide every bag.
"""

from decimal import Decimal, InvalidOperation
from typing import Any

from django.utils import timezone

from apps.intelligence.ml.models import (
    AssessmentDecision,
    DecidedBy,
    MlRun,
    OriginalityAssessment,
    OriginalityThresholdSet,
)

KNOWN_REASONS = (
    "photos_complete",
    "matches_reference_model",
    "details_consistent",
    "serial_format_consistent",
    "details_inconsistent",
    "needs_more_evidence",
)


def thresholds_in_force() -> OriginalityThresholdSet | None:
    return (
        OriginalityThresholdSet.objects.filter(effective_from__lte=timezone.now())
        .order_by("-version")
        .first()
    )


def _score(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        score = Decimal(str(value)).quantize(Decimal("0.0001"))
    except InvalidOperation:
        return None
    return score if Decimal(0) <= score <= Decimal(1) else None


def decide(
    score: Decimal | None, service_says: str, thresholds: OriginalityThresholdSet | None
) -> str:
    if service_says == AssessmentDecision.UNSURE:
        return AssessmentDecision.UNSURE
    if score is None or thresholds is None:
        return AssessmentDecision.REVIEW
    if score >= thresholds.accept_at:
        return AssessmentDecision.ACCEPT
    if score < thresholds.decline_below:
        return AssessmentDecision.DECLINE
    return AssessmentDecision.REVIEW


def confidence_label(score: Decimal | None, thresholds: OriginalityThresholdSet | None) -> str:
    if score is None or thresholds is None:
        return ""
    for band in thresholds.confidence_bands or []:
        try:
            if score >= Decimal(str(band["from"])):
                return str(band["label"])[:40]
        except (KeyError, TypeError, InvalidOperation):
            continue
    return ""


def _strings(value: Any, limit: int = 30) -> list[str]:
    return (
        [str(item)[:60] for item in value if isinstance(item, str)][:limit]
        if isinstance(value, list)
        else []
    )


def record_model_assessment(run: MlRun) -> OriginalityAssessment:
    """The model's assessment from a finished originality run, under today's thresholds."""
    result = run.response or {}
    thresholds = thresholds_in_force()
    score = _score(result.get("score"))
    service_says = str(result.get("decision") or "")
    evidence = result.get("evidence")
    return OriginalityAssessment.objects.create(
        submission_id=run.submission_id,
        ml_run=run,
        model_version=str((run.model_versions or {}).get("originality") or "")[:80],
        threshold_set=thresholds,
        decided_by=DecidedBy.MODEL,
        score=score,
        decision=decide(score, service_says, thresholds),
        model_decision=service_says[:10],
        is_shadow=thresholds.shadow_mode if thresholds else True,
        evidence=evidence if isinstance(evidence, list) else [],
        weakest_detail=str(result.get("weakest_detail") or "")[:60],
        missing_slots=_strings(result.get("missing_slots")),
        seller_reasons=[r for r in _strings(result.get("seller_reasons")) if r in KNOWN_REASONS],
        suggested_grade=str(result.get("suggested_grade") or "")[:20],
        confidence_label=confidence_label(score, thresholds),
    )

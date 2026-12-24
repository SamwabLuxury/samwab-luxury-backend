"""What the photo service said about which bag it is, for staff only (build E72).

The ML team (24 Dec 2026): how it decided (``source`` per candidate, ``brand_suggestion``
with ``decided_by`` and ``second_opinion``, ``model_versions``) is internal: never shown to
sellers or buyers, but staff may see it. The review page shows it so a specialist can judge
a bag the catalog didn't match, or one she named herself.
"""

import json
from typing import Any

from apps.intelligence.ml.enums import RunStatus, RunStep
from apps.intelligence.ml.models import MlRun
from apps.inventory.catalog import ml_slugs
from apps.inventory.catalog.models import ProductModel
from apps.inventory.submissions.models import SellSubmission


def _compact(value: Any) -> str:
    """A short readable form of a JSON value (second opinions, versions)."""
    if value in (None, "", {}, []):
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)[:600]


def identify_view(submission: SellSubmission) -> dict[str, Any] | None:
    """The newest identify run, as staff need it; None if it never ran."""
    run = (
        MlRun.objects.filter(submission=submission, step=RunStep.IDENTIFY)
        .order_by("-queued_at")
        .first()
    )
    if run is None:
        return None
    if run.status != RunStatus.DONE or not isinstance(run.response, dict):
        return {"run": run, "answered": False}
    answer = run.response
    rows = []
    for candidate in answer.get("candidates") or []:
        if not isinstance(candidate, dict):
            continue
        brand, model = str(candidate.get("brand") or ""), str(candidate.get("product_model") or "")
        design = (
            ProductModel.objects.select_related("brand")
            .filter(brand__slug=ml_slugs.ours(brand), slug=model)
            .first()
        )
        similarity = candidate.get("similarity")
        rows.append(
            {
                "sent": f"{brand} / {model}",
                "design": design,
                "in_catalog": design is not None and design.is_active,
                "similarity": (
                    round(float(similarity) * 100) if isinstance(similarity, int | float) else None
                ),
                "source": str(candidate.get("source") or ""),
            }
        )
    suggestion = answer.get("brand_suggestion")
    suggestion = suggestion if isinstance(suggestion, dict) else {}
    decided = suggestion.get("decided_brand")
    if isinstance(decided, dict):
        decided = decided.get("slug")
    decided_brand = ml_slugs.brand_for(decided) if isinstance(decided, str) else None
    return {
        "run": run,
        "answered": True,
        "candidates": rows,
        "claimed_rank": answer.get("claimed_rank"),
        "decided": decided if isinstance(decided, str) else "",
        "decided_brand": decided_brand,
        "decided_by": str(suggestion.get("decided_by") or ""),
        "second_opinion": _compact(
            suggestion.get("second_opinion") or answer.get("second_opinion")
        ),
        "model_versions": _compact(answer.get("model_versions") or run.model_versions),
    }

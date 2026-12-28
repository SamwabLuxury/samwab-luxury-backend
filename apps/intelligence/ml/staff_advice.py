"""The photo service's advice for staff, read from an originality answer (build E77; the
ML engineer's message of 27 Dec 2026).

The service now answers, beside its score, ``staff_advice`` (label, headline, points
passed out of points judged, what looks wrong, what looks right, the photos still
needed, a note), ``risk.level`` and ``grade_advice.reason``. They are saved as they
come in ``ml_runs.response``; this module only reads them for the review page. Older
answers have none of them: every field is optional and anything empty is left out.

Staff only: never in a seller's or buyer's answer. "Passed pre-check" is the service's
filter, not authentication: only LegitApp or Entrupy make a bag "Authenticated".
"""

from typing import Any

# The service's labels, in the words staff read; an unknown label is shown as it came.
LABELS = {
    "passed_pre_check": "Passed pre-check",
    "needs_more_photos": "Needs more photos",
    "needs_closer_look": "Needs a closer look",
    "needs_a_closer_look": "Needs a closer look",
    "high_risk": "High risk",
}
# How each label looks on the page: calm, waiting, attention.
TONES = {
    "Passed pre-check": "calm",
    "Needs more photos": "waiting",
    "Needs a closer look": "attention",
    "High risk": "danger",
}


def _text(value: Any, limit: int = 300) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, (str, int, float)) else ""


def _line(item: Any) -> str:
    """One line from a string, or from a dict's own words ("what" first: her request for
    ``still_needed``)."""
    if isinstance(item, dict):
        for key in ("what", "text", "message", "detail", "reason", "label"):
            if item.get(key):
                return _text(item[key])
        return ""
    return _text(item)


def _lines(value: Any, limit: int = 20) -> list[str]:
    if not isinstance(value, list):
        return []
    return [line for line in (_line(item) for item in value[:limit]) if line]


def _count(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _label(value: Any) -> str:
    raw = _text(value, 60)
    if not raw:
        return ""
    return LABELS.get(raw.lower().replace(" ", "_").replace("-", "_"), raw)


def _part(response: dict[str, Any], key: str) -> dict[str, Any]:
    found = response.get(key)
    return found if isinstance(found, dict) else {}


def read(response: Any) -> dict[str, Any] | None:
    """The advice to show, or None when the answer has none (older bags)."""
    if not isinstance(response, dict):
        return None
    staff = _part(response, "staff_advice")
    risk = _part(response, "risk")
    grade = _part(response, "grade_advice")
    passed_count = _count(staff.get("points_passed"))
    judged = _count(staff.get("points_judged"))
    label = _label(staff.get("label"))
    found = {
        "label": label,
        "tone": TONES.get(label, "waiting"),
        "headline": _text(staff.get("headline")),
        "points": (
            f"{passed_count} of {judged} points look right"
            if judged and passed_count is not None
            else ""
        ),
        "warnings": _lines(staff.get("warnings")),
        "passed": _lines(staff.get("passed")),
        "still_needed": _lines(staff.get("still_needed")),
        "note": _text(staff.get("note"), 600),
        "risk": _text(risk.get("level"), 20).lower(),
        "grade_reason": _text(grade.get("reason")),
    }
    shown = {key: value for key, value in found.items() if key != "tone"}
    return found if any(shown.values()) else None
